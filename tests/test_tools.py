import asyncio
import inspect

import pytest

from refund_agent import tools
from refund_agent.helpers import read_lines
from refund_agent.registry import REGISTRY, run_tool, tool_schemas


def run(name, args, approved=False):
    return asyncio.run(run_tool(name, args, approved))


def test_registry_tools_have_schema_and_risk_level():
    names = ["get_order", "get_customer", "check_policy", "draft_email", "issue_refund", "send_email"]
    assert list(REGISTRY) == names
    for tool in REGISTRY.values():
        assert callable(tool["fn"])
        assert tool["schema"]
    risks = {name: tool["risk"] for name, tool in REGISTRY.items()}
    assert risks == {
        "get_order": "READ",
        "get_customer": "READ",
        "check_policy": "READ",
        "draft_email": "WRITE",
        "issue_refund": "DELETE/SEND",
        "send_email": "DELETE/SEND",
    }
    assert REGISTRY["issue_refund"]["schema"] == {"order_id": int, "amount": float}


def test_tool_schemas_for_the_ai_come_from_the_registry():
    schemas = tool_schemas()
    assert [schema["function"]["name"] for schema in schemas] == list(REGISTRY)
    refund = schemas[4]["function"]
    assert refund["description"].endswith("(risk: DELETE/SEND)")
    assert refund["parameters"] == {
        "type": "object",
        "properties": {"order_id": {"type": "integer"}, "amount": {"type": "number"}},
        "required": ["order_id", "amount"],
    }


def test_get_order_and_get_customer():
    assert run("get_order", {"order_id": 1042})["order"]["customer_id"] == 5
    assert run("get_order", {"order_id": 1})["status"] == "not found"
    assert run("get_customer", {"customer_id": 5})["customer"]["name"] == "Priya Raman"
    assert run("get_customer", {"customer_id": 99})["status"] == "not found"


def test_policy_says_order_1042_is_eligible():
    assert run("check_policy", {"order_id": 1042}) == {
        "status": "eligible",
        "reason": "delivered 6 days ago, within 30 days",
        "max_refund": 89.99,
    }


@pytest.mark.parametrize("order_id, reason", [
    (1043, "delivered 45 days ago, the limit is 30 days"),
    (1044, "gift card items cannot be refunded"),
    (1045, "the order was already refunded"),
    (1046, "the order is in transit, not delivered yet"),
    (9999, "order 9999 does not exist"),
])
def test_policy_says_not_eligible(order_id, reason):
    assert run("check_policy", {"order_id": order_id}) == {"status": "not eligible", "reason": reason}


def test_bad_tool_calls_return_an_error():
    assert run("delete_orders", {}) == {"status": "error", "message": "unknown tool delete_orders"}
    assert run("get_order", {})["message"] == "missing argument order_id"
    assert run("get_order", {"order_id": "abc"})["message"] == "order_id must be int"
    assert run("get_order", "1042")["message"] == "action_input must be a JSON object"


def test_numbers_sent_as_text_still_work():
    assert run("get_order", {"order_id": "1042"})["status"] == "found"


def test_refund_waits_for_approval():
    result = run("issue_refund", {"order_id": 1042, "amount": 89.99})
    assert result == {"status": "PENDING APPROVAL", "message": "issue_refund waits for a human to approve it"}
    assert read_lines(tools.REFUNDS_FILE) == []


def test_refund_runs_after_approval_only_once():
    args = {"order_id": 1042, "amount": 89.99}
    assert run("issue_refund", args, approved=True) == {"status": "refunded", "order_id": 1042, "amount": 89.99}
    second = run("issue_refund", args, approved=True)
    assert second == {"status": "error", "message": "the order was already refunded"}
    assert len(read_lines(tools.REFUNDS_FILE)) == 1
    assert run("check_policy", {"order_id": 1042})["status"] == "not eligible"


@pytest.mark.parametrize("amount", [0, -5, 500])
def test_refund_amount_must_fit_the_order(amount):
    result = run("issue_refund", {"order_id": 1042, "amount": amount}, approved=True)
    assert result == {"status": "error", "message": "amount must be more than 0 and at most 89.99"}


def test_refund_is_refused_when_the_policy_says_no():
    result = run("issue_refund", {"order_id": 1043, "amount": 10}, approved=True)
    assert result == {"status": "error", "message": "delivered 45 days ago, the limit is 30 days"}
    assert read_lines(tools.REFUNDS_FILE) == []


def test_draft_email_is_saved_not_sent():
    result = run("draft_email", {"customer_id": 5, "text": "Your refund is on the way."})
    assert result == {"status": "draft saved", "draft_id": 1, "to": "priya.raman@example.com"}
    assert read_lines(tools.DRAFTS_FILE)[0]["text"] == "Your refund is on the way."
    assert run("draft_email", {"customer_id": 99, "text": "Hi"})["status"] == "error"


def test_a_crashing_tool_returns_an_error(monkeypatch):
    async def broken_tool(order_id):
        raise KeyError("total")

    monkeypatch.setitem(REGISTRY["get_order"], "fn", broken_tool)
    assert run("get_order", {"order_id": 1042}) == {"status": "error", "message": "'total'"}


def test_the_lookup_tools_are_async():
    for name in ["get_order", "get_customer", "check_policy"]:
        assert inspect.iscoroutinefunction(REGISTRY[name]["fn"])


def test_check_policy_can_fail_with_a_timeout(monkeypatch):
    monkeypatch.setattr(tools, "FAIL_RATE", 1)
    assert run("check_policy", {"order_id": 1042}) == {"status": "error", "message": "timeout"}


def test_send_email_waits_for_approval_and_sends_only_once():
    run("draft_email", {"customer_id": 5, "text": "Your refund is on the way."})
    assert run("send_email", {"draft_id": 1})["status"] == "PENDING APPROVAL"
    assert read_lines(tools.OUTBOX_FILE) == []
    sent = run("send_email", {"draft_id": 1}, approved=True)
    assert sent == {"status": "sent", "draft_id": 1, "to": "priya.raman@example.com"}
    assert run("send_email", {"draft_id": 1}, approved=True)["message"] == "draft 1 was already sent"
    assert run("send_email", {"draft_id": 9}, approved=True)["message"] == "draft 9 does not exist"
    assert len(read_lines(tools.OUTBOX_FILE)) == 1
