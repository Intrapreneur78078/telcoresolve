from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import get_settings

from app.api.main import create_app
from tests.test_graph import LATE, OUTAGE, good, make, u


@pytest.fixture(autouse=True)
def no_api_key(monkeypatch):
    """Tests must not depend on whether YOUR .env sets API_KEY."""
    monkeypatch.setattr(get_settings(), "api_key", SecretStr(""))


def client_for(understanding, drafts) -> TestClient:
    graph, engine = make(understanding, drafts)

    class D:  # minimal deps object: the API only needs .engine
        pass
    deps = D()
    deps.engine = engine

    @contextmanager
    def fake_cm():
        yield graph, deps

    return TestClient(create_app(fake_cm))


def test_health_and_samples():
    with client_for(u("outage_credit"), []) as c:
        assert c.get("/health").json()["db"] is True
        samples = c.get("/v1/samples").json()
        assert len(samples) == 25 and {"complaint_id", "company", "text"} <= samples[0].keys()


def test_auto_run_completes():
    with client_for(u("outage_credit"), [good("2.67", "POL-4")]) as c:
        r = c.post("/v1/runs", json={"complaint_id": OUTAGE}).json()
        assert r["status"] == "completed" and not r["waiting_for_review"]
        detail = c.get(f"/v1/runs/{r['run_id']}").json()
        assert detail["decision"]["credit"] == "2.67" and detail["audit"][0]["step"] == "understand"


def test_review_queue_and_approval_flow():
    with client_for(u("late_fee", 15.0), [good("15.00", "POL-5")]) as c:
        run = c.post("/v1/runs", json={"complaint_id": LATE}).json()
        assert run["waiting_for_review"]
        queue = c.get("/v1/runs", params={"status": "pending_review"}).json()
        assert [q["run_id"] for q in queue] == [run["run_id"]]
        done = c.post(f"/v1/runs/{run['run_id']}/decision",
                      json={"decision": "approve", "reviewer": "ameer"}).json()
        assert done["status"] == "completed"
        # deciding again is refused: the run is no longer waiting
        again = c.post(f"/v1/runs/{run['run_id']}/decision",
                       json={"decision": "approve", "reviewer": "ameer"})
        assert again.status_code == 409


def test_bad_requests():
    with client_for(u("outage_credit"), []) as c:
        assert c.post("/v1/runs", json={}).status_code == 422
        assert c.post("/v1/runs", json={"complaint_id": "nope"}).status_code == 404
        assert c.get("/v1/runs/run-missing").status_code == 404


def test_api_key_is_enforced_when_configured(monkeypatch):
    monkeypatch.setattr(get_settings(), "api_key", SecretStr("s3cret"))
    with client_for(u("outage_credit"), [good("2.67", "POL-4")]) as c:
        assert c.post("/v1/runs", json={"complaint_id": OUTAGE}).status_code == 401
        ok = c.post("/v1/runs", json={"complaint_id": OUTAGE}, headers={"X-API-Key": "s3cret"})
        assert ok.status_code == 200


def test_reset_demo_makes_complaints_fresh_again():
    with client_for(u("late_fee", 15.0), [good("15.00", "POL-5"), good("15.00", "POL-5")]) as c:
        first = c.post("/v1/runs", json={"complaint_id": LATE}).json()
        assert c.post("/v1/runs", json={"complaint_id": LATE}).json()["status"] == "duplicate"
        out = c.post("/v1/admin/reset-demo").json()
        assert out["runs"] == 1 and c.get("/v1/runs").json() == []
        again = c.post("/v1/runs", json={"complaint_id": LATE}).json()
        assert again["run_id"] != first["run_id"] and again["waiting_for_review"]


def test_reset_is_refused_outside_demo_mode(monkeypatch):
    monkeypatch.setattr(get_settings(), "demo_mode", False)
    with client_for(u("outage_credit"), []) as c:
        assert c.post("/v1/admin/reset-demo").status_code == 403
