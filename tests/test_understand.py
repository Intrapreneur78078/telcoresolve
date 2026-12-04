import json

import httpx

from app.agent.understand import Understanding, load_prompt, understand
from app.llm.groq import GroqClient
from app.policy import ISSUE_TYPES


def test_prompt_lists_every_policy_issue_type_and_has_version():
    text, version = load_prompt()
    assert version.startswith("understand-v")
    for issue in ISSUE_TYPES:
        assert f"- {issue}:" in text, issue


def test_complaint_is_masked_and_wrapped_before_sending():
    sent = {}

    def handler(req):
        sent.update(json.loads(req.content))
        reply = {"issue_type": "unauthorized_charge", "summary": "s", "search_query": "q",
                 "disputed_amount": 12.0, "mentions_legal_action": False, "sentiment": "angry"}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}],
                                         "usage": {"total_tokens": 10}})

    llm = GroqClient(api_key="t", http=httpx.Client(transport=httpx.MockTransport(handler)))
    result, version, counts = understand(llm, "call 555-123-4567, why $12 for Tech Expert??")
    user_msg = sent["messages"][1]["content"]
    assert "555-123-4567" not in user_msg and "[PHONE]" in user_msg and "$12" in user_msg
    assert user_msg.startswith("<complaint>")
    assert isinstance(result, Understanding) and counts == {"[PHONE]": 1}
