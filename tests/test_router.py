import asyncio

import pytest

from fakes import REFUND, answer, call, fake_llm
from refund_agent import agent, llm, router
from refund_agent.helpers import read_json


def reply_with(text):
    def ask(messages, schemas=None):
        return answer(text), 10

    return ask


def keyword_llm(messages, schemas=None):
    text = messages[1]["content"].lower()
    if "policy" in text or "payment" in text or "hours" in text:
        return answer("general_info"), 10
    if "refund" in text or "money back" in text:
        return answer("refund"), 10
    return answer("order_status"), 10


@pytest.mark.parametrize("text, expected", [
    ("refund", "refund"),
    ("Order-Status", "order_status"),
    ("general info", "general_info"),
    ("no idea", "general_info"),
])
def test_router_reads_the_agent_name(monkeypatch, text, expected):
    monkeypatch.setattr(llm, "ask_llm", reply_with(text))
    assert router.route("anything") == expected


def test_routing_accuracy_on_9_requests(monkeypatch, capsys):
    tests = read_json(router.TESTS_FILE)
    for name in router.ROUTES:
        assert [test["expected"] for test in tests].count(name) == 3
    monkeypatch.setattr(llm, "ask_llm", keyword_llm)
    assert router.evaluate() == 9
    assert "Routing accuracy 9/9" in capsys.readouterr().out
    monkeypatch.setattr(llm, "ask_llm", reply_with("refund"))
    assert router.evaluate() == 3


def test_send_explains_a_refund_that_waits(monkeypatch):
    fake_llm(monkeypatch, [answer("refund"), REFUND])
    result = asyncio.run(router.send("Customer 5 asks for a refund for order 1042", "tester"))
    assert result["agent"] == "refund"
    assert result["answer"] == "This needs a human approval first (pending action 1)."


def test_order_status_agent_has_only_read_tools(monkeypatch):
    seen = []
    replies = [call("get_order", {"order_id": 1046}), answer("Order 1046 is in transit.")]

    def ask(messages, schemas=None):
        seen.append([schema["function"]["name"] for schema in schemas])
        return replies.pop(0), 100

    monkeypatch.setattr(llm, "ask_llm", ask)
    result = asyncio.run(agent.run_agent("Where is order 1046?", "tester", "order_status"))
    assert seen[0] == ["get_order", "get_customer"]
    assert result["answer"] == "Order 1046 is in transit."


def test_general_info_agent_answers_from_the_store_facts(monkeypatch):
    seen = []

    def ask(messages, schemas=None):
        seen.append(messages[-1]["content"])
        return answer("Support is open Monday to Saturday, 9 AM to 6 PM."), 100

    monkeypatch.setattr(llm, "ask_llm", ask)
    result = asyncio.run(agent.run_agent("What are your support hours?", "tester", "general_info"))
    assert seen[0].startswith("Store facts: ")
    assert result["status"] == "completed"
