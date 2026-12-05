"""TelcoResolve console: simple screens for two jobs.

  1. Resolve a complaint  -> see what the AI decided, in plain words.
  2. Approvals            -> approve or reject the cases that need a person.

Details (evidence, policy reasons, sources, audit trail) are one click away, never in the way.
The console talks only to the API.  Run: uv run streamlit run console/app.py
"""

import os

import httpx
import streamlit as st

API_URL = os.environ.get("API_URL", "http://localhost:8000").strip().rstrip("/")
HEADERS = {"X-API-Key": os.environ.get("API_KEY", "")}

ACTION_WORDS = {
    "credit": "Give a credit of ${credit}",
    "explain": "Explain the bill (no credit)",
    "ticket": "Send to the billing team",
    "escalate": "Send to a supervisor",
    "ask_account": "Ask the customer for account details",
    "no_action": "No action needed (not a billing issue)",
}
STATUS_WORDS = {
    "completed": ("✅", "Done"),
    "pending_review": ("⏳", "Waiting for your approval"),
    "rejected": ("🚫", "Rejected – a person handles it"),
    "failed": ("⚠️", "AI unavailable – handle manually"),
    "running": ("🔄", "Working"),
}

st.set_page_config(page_title="TelcoResolve", page_icon="📞", layout="centered")


@st.cache_resource
def http_client() -> httpx.Client:
    """One client reused across reruns: keeps connections open instead of reconnecting."""
    # follow_redirects: e.g. http:// -> https:// on Render returns a redirect with an EMPTY body
    return httpx.Client(base_url=API_URL, headers=HEADERS, timeout=180, follow_redirects=True)


@st.cache_data(ttl=3600, show_spinner=False)
def load_samples() -> list[dict]:
    """The 25 samples never change while the app runs: fetch them once, not on every click."""
    return http_client().get("/v1/samples").json()


def api(method: str, path: str, **kw):
    try:
        r = http_client().request(method, path, **kw)
    except httpx.HTTPError as exc:
        st.error("Can't reach the TelcoResolve service. Is the API running?")
        st.caption(f"Tried: {API_URL}{path} · {type(exc).__name__}: {exc}")  # for debugging
        st.stop()
    try:
        body = r.json()
    except ValueError:  # not JSON: wrong URL (e.g. a web page), proxy error page, empty reply
        st.error("The service answered, but not with data. Check that API_URL points to the API.")
        st.caption(f"{r.request.method} {r.request.url} -> HTTP {r.status_code}, "
                   f"content-type {r.headers.get('content-type')}: {r.text[:150]!r}")
        st.stop()
    if r.status_code >= 400:
        detail = body.get("detail", "") if isinstance(body, dict) else ""
        st.error(f"Something went wrong ({r.status_code}). {detail}")
        st.stop()
    return body


def outcome_text(decision: dict) -> str:
    return ACTION_WORDS.get(decision.get("action"), "-").format(credit=decision.get("credit"))


def case_card(run_id: str, show_buttons: bool):
    """One complaint as a simple card: complaint, decision, reply. Details folded away."""
    d = api("GET", f"/v1/runs/{run_id}")
    dec, draft = d.get("decision") or {}, d.get("draft") or {}
    icon, words = STATUS_WORDS.get(d["status"], ("•", d["status"]))

    with st.container(border=True):
        st.markdown(f"**{icon} {words}**")
        st.markdown("**Customer said**")
        st.write(f"> {d.get('complaint', '')}")
        st.markdown("**Decision**")
        st.markdown(f"### {outcome_text(dec)}")
        if dec.get("reasons"):
            st.caption("Why: " + "; ".join(dec["reasons"]))
        st.markdown("**Reply to the customer**")
        if show_buttons:
            reply = st.text_area("Reply", draft.get("customer_reply", ""), label_visibility="collapsed",
                                 key=f"reply-{run_id}", height=110)
            if d.get("problems"):
                st.warning("The AI's reply did not pass the safety checks. Please edit it.")
            reason = st.text_input("Reason if you reject (optional)", key=f"why-{run_id}",
                                   placeholder="e.g. customer already called us")
            col1, col2 = st.columns(2)
            reviewer = st.session_state.get("reviewer", "").strip()
            if col1.button("✅ Approve and send", key=f"ok-{run_id}", type="primary",
                           use_container_width=True, disabled=not reviewer):
                edited = reply if reply != draft.get("customer_reply") else None
                res = api("POST", f"/v1/runs/{run_id}/decision",
                          json={"decision": "approve", "reviewer": reviewer, "reply": edited})
                if res.get("waiting_for_review"):
                    st.error("Your edit was blocked: " + " | ".join(res["problems"]))
                else:
                    st.success("Approved. Credit/ticket applied and reply sent.")
                    st.rerun()
            if col2.button("🚫 Reject – I'll handle it", key=f"no-{run_id}",
                           use_container_width=True, disabled=not reviewer):
                api("POST", f"/v1/runs/{run_id}/decision",
                    json={"decision": "reject", "reviewer": reviewer, "reason": reason or None})
                st.rerun()
        else:
            st.info(draft.get("customer_reply", ""))
            if d["status"] == "pending_review":
                st.warning("This one needs a person: open **Approvals** to approve or reject.")

        with st.expander("Show details"):
            st.markdown("**Account records the AI checked**")
            st.code(d.get("evidence") or "No account found", language=None)
            st.markdown("**Sources cited**")
            st.write(", ".join(draft.get("citations", [])) or "-")
            st.markdown("**Steps taken**")
            st.write(" → ".join(e["step"] for e in d.get("audit", [])))
            st.caption(f"Run {run_id} · {d.get('tokens_used')} AI tokens")


def wait_for_api(max_wait_s: int = 120) -> bool:
    """Free Render services sleep when idle; the first request wakes them (~1 minute).
    Instead of showing an error, poll /health until the API answers with real JSON."""
    import time
    deadline = time.time() + max_wait_s
    while time.time() < deadline:
        try:
            r = http_client().get("/health", timeout=15)
            if r.status_code == 200 and r.json().get("status") == "ok":
                return True
        except (httpx.HTTPError, ValueError):  # not up yet, or a "waking up" HTML page
            pass
        time.sleep(3)
    return False


if not st.session_state.get("api_awake"):
    with st.spinner("Waking up the AI service… free hosting sleeps when idle, this takes about "
                    "a minute the first time."):
        st.session_state["api_awake"] = wait_for_api()
    if not st.session_state["api_awake"]:
        st.error("The AI service did not wake up. Please refresh the page in a minute.")
        st.stop()

st.title("📞 TelcoResolve")
st.caption("AI resolves billing complaints. Money above $10 always waits for a person.")

pending = api("GET", "/v1/runs", params={"status": "pending_review"})
# Only the chosen page is drawn. (With st.tabs, Streamlit draws EVERY tab on every click,
# which meant fetching all approval cards and the history even when you only changed a
# dropdown. That was the "buffering".)
page = st.segmented_control(
    "Page", ["Resolve a complaint", "Approvals", "History"],
    # The count is only in the DISPLAYED label; the value stays "Approvals", so the page does
    # not jump back to the first one when the count changes after an approval.
    format_func=lambda o: f"Approvals ({len(pending)})" if o == "Approvals" else o,
    default="Resolve a complaint", key="page", label_visibility="collapsed") or "Resolve a complaint"

@st.fragment
def resolve_page():
    """A fragment: changing the dropdown reruns ONLY this part of the page, not the whole app
    (no re-fetching of the approvals list). That makes browsing complaints instant."""
    samples = load_samples()
    ids = [x["complaint_id"] for x in samples]
    # Streamlit forgets a widget's value when its page is not shown. So the user's choices are
    # kept in our OWN session keys ("keep_*") and copied back into the widgets when this page
    # is shown again; otherwise coming back from Approvals would reset the dropdown.
    keep = st.session_state.setdefault("keep", {"own": False, "cid": ids[0],
                                                "text": "You charged me twice for internet "
                                                        "this month!", "acc": ""})

    use_own = st.toggle("Write my own complaint", value=keep["own"])
    keep["own"] = use_own
    if use_own:
        keep["text"] = st.text_area("Complaint", keep["text"])
        keep["acc"] = st.text_input("Customer account (optional)", keep["acc"],
                                    placeholder="e.g. ACC-0001")
        body = {"text": keep["text"], "account_id": keep["acc"].strip() or None}
    else:
        pick = st.selectbox("Pick a real customer complaint", samples,
                            index=ids.index(keep["cid"]) if keep["cid"] in ids else 0,
                            format_func=lambda s: s["text"][:90] + "…")
        keep["cid"] = pick["complaint_id"]
        body = {"complaint_id": pick["complaint_id"]}

    if st.button("Resolve", type="primary", use_container_width=True):
        with st.spinner("Reading the complaint, checking the account, applying the policy, "
                        "writing a reply… (usually 10–20 seconds)"):
            res = api("POST", "/v1/runs", json=body)
        st.session_state["last"] = {"run_id": res["run_id"], "for": body,
                                    "duplicate": res["status"] == "duplicate"}
        st.rerun(scope="app")  # whole page, so the Approvals count includes the new run

    last = st.session_state.get("last")
    if last and last["for"] == body:   # only show the result of THIS complaint
        if last["duplicate"]:
            st.info("This complaint was already handled. Showing that result.")
        case_card(last["run_id"], show_buttons=False)
    else:
        st.caption("Not resolved yet. Click **Resolve** to let the agent handle this complaint.")


if page == "Resolve a complaint":
    resolve_page()

elif page == "Approvals":
    st.text_input("Your name (recorded with every approval)", key="reviewer",
                  placeholder="e.g. Ameer Ali")
    if pending and not st.session_state.get("reviewer", "").strip():
        st.info("Enter your name to approve or reject.")
    if not pending:
        st.success("Nothing waiting. 🎉")
    for row in pending:
        case_card(row["run_id"], show_buttons=True)

else:
    with st.expander("🧪 Demo tools"):
        st.write("Start the demo again: forget every run, credit, ticket and approval so all real "
                 "complaints can be resolved fresh. Customer accounts are not changed.")
        sure = st.checkbox("Yes, clear all demo results")
        if st.button("Reset demo", disabled=not sure):
            out = api("POST", "/v1/admin/reset-demo")
            st.session_state.pop("last", None)
            st.success(f"Demo reset: {out['runs']} runs and {out['credits']} credits cleared.")
            st.rerun()
    runs = api("GET", "/v1/runs", params={"limit": 100})
    st.dataframe(
        [{"When": r["updated_at"][:16].replace("T", " "),
          "Status": " ".join(STATUS_WORDS.get(r["status"], ("", r["status"]))),
          "Decision": outcome_text({"action": r["action"], "credit": r["credit"]}),
          "Approved by": r["reviewer"] or "-"} for r in runs],
        use_container_width=True, hide_index=True)
