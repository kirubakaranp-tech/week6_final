import asyncio

import pytest

from refund_agent import tools
from refund_agent.helpers import read_lines
from refund_agent.registry import REGISTRY, run_tool, tool_schemas


def run(name, args, approved=False):
    return asyncio.run(run_tool(name, args, approved))


def test_registry_has_6_tools_with_schema_and_risk_level():
    risks = {name: tool["risk"] for name, tool in REGISTRY.items()}
    assert risks == {
        "get_order": "READ",
        "get_customer": "READ",
        "check_policy": "READ",
        "draft_email": "WRITE",
        "issue_refund": "DELETE/SEND",
        "send_email": "DELETE/SEND",
    }
    schema = tool_schemas(["issue_refund"])[0]["function"]["parameters"]
    assert schema["properties"] == {"order_id": {"type": "integer"}, "amount": {"type": "number"}}


@pytest.mark.parametrize("order_id, reason", [
    (1043, "delivered 45 days ago, the limit is 30 days"),
    (1044, "gift card items cannot be refunded"),
    (1045, "the order was already refunded"),
    (1046, "the order is in transit, not delivered yet"),
])
def test_refund_policy(order_id, reason):
    assert run("check_policy", {"order_id": 1042})["status"] == "eligible"
    assert run("check_policy", {"order_id": order_id}) == {"status": "not eligible", "reason": reason}


def test_bad_tool_calls_return_an_error():
    assert run("delete_orders", {})["message"] == "unknown tool delete_orders"
    assert run("get_order", {})["message"] == "missing argument order_id"
    assert run("get_order", {"order_id": "abc"})["message"] == "order_id must be int"


def test_delete_send_tools_need_approval():
    assert run("issue_refund", {"order_id": 1042, "amount": 89.99})["status"] == "PENDING APPROVAL"
    assert read_lines(tools.REFUNDS_FILE) == []
    assert run("issue_refund", {"order_id": 1042, "amount": 500}, True)["status"] == "error"
    assert run("issue_refund", {"order_id": 1042, "amount": 89.99}, True)["status"] == "refunded"
    assert run("issue_refund", {"order_id": 1042, "amount": 89.99}, True)["message"] == "the order was already refunded"
    run("draft_email", {"customer_id": 5, "text": "Hello"})
    assert run("send_email", {"draft_id": 1})["status"] == "PENDING APPROVAL"
    assert run("send_email", {"draft_id": 1}, True)["status"] == "sent"
    assert run("send_email", {"draft_id": 1}, True)["message"] == "draft 1 was already sent"


def test_check_policy_can_time_out(monkeypatch):
    monkeypatch.setattr(tools, "FAIL_RATE", 1)
    assert run("check_policy", {"order_id": 1042}) == {"status": "error", "message": "timeout"}
