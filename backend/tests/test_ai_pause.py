"""A team lead can pause the AI: new chats go straight to a person with no model call (P21)."""

from dataclasses import replace

from app.agent import templates
from tests.test_api_agent import SID, _app, _call, _chat, desk
from tests.test_takeover import SilentLLM

LEAD, AGENT = desk("lead", "Priya"), desk("agent", "Alex")


async def test_only_a_lead_or_admin_can_pause_the_ai():
    app, _ = _app()
    assert (await _call(app, "POST", "/api/agent/settings", headers=AGENT, json={"ai_paused": True})).status_code == 403
    assert (await _call(app, "POST", "/api/agent/settings", headers=LEAD, json={"ai_paused": True})).json() == {"ai_paused": True}
    assert (await _call(app, "GET", "/api/agent/settings", headers=AGENT)).json() == {"ai_paused": True}


async def test_while_paused_chats_go_to_a_person_without_the_model():
    app, deps = _app()
    await _call(app, "POST", "/api/agent/settings", headers=LEAD, json={"ai_paused": True})
    app.state.deps = replace(app.state.deps, llm=SilentLLM([]))   # fails the test if the model is called
    first = await _chat(app, "Where is my invoice?")
    esc = next(data for name, data in first if name == "escalation")
    assert esc["reason"] == "ai_paused"
    text = "".join(d["text"] for n, d in first if n == "token")
    assert text.startswith(templates.ESCALATION_LEAD["ai_paused"])
    again = await _chat(app, "Hello?")
    assert "".join(d["text"] for n, d in again if n == "token") == templates.awaiting_human(esc["ticket_id"])


async def test_resuming_hands_new_chats_back_to_the_ai():
    app, _ = _app()
    await _call(app, "POST", "/api/agent/settings", headers=LEAD, json={"ai_paused": True})
    await _call(app, "POST", "/api/agent/settings", headers=LEAD, json={"ai_paused": False})
    audit = (await _call(app, "GET", "/api/agent/audit", headers=LEAD)).json()["events"]
    assert [e["detail"] for e in audit[:2]] == ["resumed", "paused"]
