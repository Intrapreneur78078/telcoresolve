"""TelcoResolve HTTP API.

  GET  /health                       is the service up and the database reachable?
  GET  /v1/samples                   the 25 real complaints used for demos/evals
  POST /v1/runs                      run the agent on a sample complaint (or custom text)
  GET  /v1/runs?status=...           list runs (e.g. pending_review = the reviewer's queue)
  GET  /v1/runs/{run_id}             one run: outcome, what the reviewer must see, audit trail
  POST /v1/runs/{run_id}/decision    approve / reject a paused run
"""

import hmac
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, text

from app.agent.graph import resume_run, start_run
from app.config import get_settings
from app.db import session_scope
from app.models import Account, AppliedCredit, AuditEvent, ComplaintLink, Resolution, Ticket
from app.seed import TODAY, load_scenarios

log = logging.getLogger("telcoresolve.api")
SAMPLES_FILE = Path("data/complaints_sample.jsonl")


class RunRequest(BaseModel):
    complaint_id: str | None = Field(None, description="id of a sample complaint")
    text: str | None = Field(None, max_length=2000, description="custom complaint text")
    account_id: str | None = Field(None, description="link a custom complaint to an account")


class DecisionRequest(BaseModel):
    decision: Literal["approve", "reject"]
    reviewer: str = Field(min_length=1, max_length=80)
    reply: str | None = Field(None, max_length=2000, description="edited reply (optional)")
    reason: str | None = Field(None, max_length=300, description="why rejected (optional)")


def require_key(x_api_key: str = Header(default="")) -> None:
    expected = get_settings().api_key.get_secret_value()
    if expected and not hmac.compare_digest(x_api_key, expected):  # constant-time compare
        raise HTTPException(401, "missing or wrong X-API-Key")


def create_app(open_graph_cm=None) -> FastAPI:
    """open_graph_cm: a context manager yielding (graph, deps). Tests pass a fake one."""
    if open_graph_cm is None:
        from app.agent.runtime import open_graph_pooled
        open_graph_cm = open_graph_pooled

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        with open_graph_cm() as (graph, deps):
            app.state.graph, app.state.deps = graph, deps
            yield

    app = FastAPI(title="TelcoResolve", version="0.1.0", lifespan=lifespan)
    samples = {r["id"]: r for r in map(json.loads, SAMPLES_FILE.open(encoding="utf-8"))}
    scenario_ids = [sc["complaint_id"] for sc in load_scenarios()]

    @app.middleware("http")
    async def request_log(request: Request, call_next):
        started = time.time()
        response = await call_next(request)
        log.info("%s %s -> %s in %.0f ms", request.method, request.url.path,
                 response.status_code, (time.time() - started) * 1000)
        return response

    @app.get("/health")
    def health():
        try:
            with session_scope(app.state.deps.engine) as s:
                s.execute(text("SELECT 1"))
            db = True
        except Exception:
            db = False
        return {"status": "ok" if db else "degraded", "db": db, "version": app.version}

    @app.get("/v1/samples")
    def list_samples():
        return [{"complaint_id": cid, "company": samples[cid]["company"],
                 "text": samples[cid]["complaint"]} for cid in scenario_ids]

    @app.post("/v1/runs", dependencies=[Depends(require_key)])
    def create_run(req: RunRequest):
        engine = app.state.deps.engine
        if req.complaint_id:
            if req.complaint_id not in samples:
                raise HTTPException(404, "unknown sample complaint_id")
            cid, complaint = req.complaint_id, samples[req.complaint_id]["complaint"]
        elif req.text and req.text.strip():
            cid, complaint = f"custom-{uuid.uuid4().hex[:12]}", req.text.strip()
            if req.account_id:
                with session_scope(engine) as s:
                    if s.get(Account, req.account_id) is None:
                        raise HTTPException(404, "unknown account_id")
                    s.add(ComplaintLink(complaint_id=cid, account_id=req.account_id))
        else:
            raise HTTPException(422, "give complaint_id or text")
        run_id, state = start_run(app.state.graph, engine, cid, complaint, today=str(TODAY))
        return _run_view(run_id, state)

    @app.get("/v1/runs")
    def list_runs(status: str | None = None, limit: int = 50):
        with session_scope(app.state.deps.engine) as s:
            q = select(Resolution).order_by(Resolution.updated_at.desc()).limit(min(limit, 200))
            if status:
                q = q.where(Resolution.status == status)
            return [_resolution_dict(r) for r in s.scalars(q)]

    @app.get("/v1/runs/{run_id}")
    def get_run(run_id: str):
        with session_scope(app.state.deps.engine) as s:
            res = s.get(Resolution, run_id)
            if res is None:
                raise HTTPException(404, "run not found")
            events = [{"at": e.at.isoformat(), "step": e.step, "detail": json.loads(e.detail)}
                      for e in s.scalars(select(AuditEvent).where(AuditEvent.run_id == run_id)
                                         .order_by(AuditEvent.id))]
            out = _resolution_dict(res)
        snap = app.state.graph.get_state({"configurable": {"thread_id": run_id}})
        values = snap.values or {}
        out.update({
            "complaint": values.get("complaint"),
            "understanding": values.get("understanding"),
            "decision": values.get("decision"),
            "evidence": values.get("evidence"),
            "draft": values.get("draft"),
            "problems": values.get("problems", []),
            "knowledge": [{"label": h["label"], "title": h["doc_title"], "url": h["url"]}
                          for h in values.get("knowledge", [])],
            "waiting_for_review": bool(snap.next and "human_review" in snap.next),
            "tokens_used": values.get("tokens_used"),
            "audit": events,
        })
        return out

    @app.post("/v1/runs/{run_id}/decision", dependencies=[Depends(require_key)])
    def decide_run(run_id: str, req: DecisionRequest):
        snap = app.state.graph.get_state({"configurable": {"thread_id": run_id}})
        if not snap.next or "human_review" not in snap.next:
            raise HTTPException(409, "this run is not waiting for a review")
        state = resume_run(app.state.graph, run_id, req.model_dump())
        return _run_view(run_id, state)

    @app.post("/v1/admin/reset-demo", dependencies=[Depends(require_key)])
    def reset_demo():
        """DEMO ONLY: forget every run so the 25 real complaints can be resolved again.
        Clears runs, credits, tickets, audit events, custom complaints and saved checkpoints.
        Billing accounts and the knowledge index are kept. Disabled when DEMO_MODE=false."""
        if not get_settings().demo_mode:
            raise HTTPException(403, "reset is disabled (DEMO_MODE=false)")
        engine = app.state.deps.engine
        with session_scope(engine) as s:
            run_ids = list(s.scalars(select(Resolution.run_id)))
        for run_id in run_ids:                       # paused/finished agent state
            app.state.graph.checkpointer.delete_thread(run_id)
        with session_scope(engine) as s:
            counts = {name: s.execute(delete(model)).rowcount for name, model in [
                ("credits", AppliedCredit), ("tickets", Ticket), ("audit_events", AuditEvent),
                ("runs", Resolution)]}
            counts["custom_complaints"] = s.execute(
                delete(ComplaintLink).where(ComplaintLink.complaint_id.like("custom-%"))).rowcount
        log.warning("DEMO RESET: %s", counts)
        return {"reset": True, **counts}

    def _run_view(run_id: str, state: dict) -> dict:
        return {"run_id": run_id, "status": state.get("status"),
                "waiting_for_review": "__interrupt__" in state,
                "decision": state.get("decision"), "draft": state.get("draft"),
                "problems": state.get("problems", []), "error": state.get("error"),
                "existing_status": state.get("existing_status")}

    return app


def _resolution_dict(r: Resolution) -> dict:
    return {"run_id": r.run_id, "complaint_id": r.complaint_id, "status": r.status,
            "issue_type": r.issue_type, "action": r.action, "credit": str(r.credit),
            "approval": r.approval, "policy": r.policy, "reply": r.reply,
            "reviewer": r.reviewer, "created_at": r.created_at.isoformat(),
            "updated_at": r.updated_at.isoformat()}


def app_factory() -> FastAPI:  # used by: uvicorn app.api.main:app_factory --factory
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    return create_app()
