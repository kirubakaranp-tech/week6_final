import asyncio

import pytest

from fakes import REFUND, USER, answer
from refund_agent import agent, llm, prompts, router
from refund_agent.helpers import read_json

PAYMENT_ANSWER = "We accept UPI, credit cards, debit cards and cash on delivery."


def reply_with(text):
    def ask(messages, schemas=None):
        return answer("", text), 10

    return ask


def keyword_router(messages, schemas=None):
    text = messages[1]["content"].lower()
    if "policy" in text or "payment" in text or "hours" in text:
        return answer("", "general_info"), 10
    if "refund" in text or "money back" in text:
        return answer("", "refund"), 10
    return answer("", "order_status"), 10


@pytest.mark.parametrize("text, expected", [
    ("refund", "refund"),
    ("order_status", "order_status"),
    ("Order-Status", "order_status"),
    ("general info", "general_info"),
    ("I think this is a refund", "refund"),
    ("no idea", "general_info"),
])
def test_router_reads_the_agent_name(monkeypatch, text, expected):
    monkeypatch.setattr(llm, "ask_llm", reply_with(text))
    assert router.route("anything") == expected


def test_router_masks_pii_before_the_ai_sees_it(monkeypatch):
    seen = []

    def ask(messages, schemas=None):
        seen.append(messages[1]["content"])
        return answer("", "refund"), 10

    monkeypatch.setattr(llm, "ask_llm", ask)
    router.route("Refund order 1042 to card 4111 1111 1111 1111")
    assert seen == ["Refund order 1042 to card [card number]"]


def test_routing_test_set_has_3_requests_per_agent():
    tests = read_json(router.TESTS_FILE)
    assert len(tests) == 9
    for name in router.ROUTES:
        assert [test["expected"] for test in tests].count(name) == 3


def test_evaluate_reports_the_routing_accuracy(monkeypatch, capsys):
    monkeypatch.setattr(llm, "ask_llm", keyword_router)
    assert router.evaluate() == 9
    assert "Routing accuracy 9/9" in capsys.readouterr().out


def test_evaluate_shows_wrong_routes(monkeypatch, capsys):
    monkeypatch.setattr(llm, "ask_llm", reply_with("refund"))
    assert router.evaluate() == 3
    output = capsys.readouterr().out
    assert "Routing accuracy 3/9" in output
    assert output.count("WRONG") == 6


def test_router_main_says_when_the_ai_is_down(monkeypatch, capsys):
    def broken_llm(messages, schemas=None):
        raise RuntimeError("the AI call failed: connection error")

    monkeypatch.setattr(llm, "ask_llm", broken_llm)
    router.main()
    assert "Stopped: the AI call failed" in capsys.readouterr().out


def test_send_routes_the_request_and_runs_the_specialist(monkeypatch):
    def ask(messages, schemas=None):
        if messages[0]["content"] == prompts.ROUTER_PROMPT:
            return answer("", "general_info"), 10
        return answer("", PAYMENT_ANSWER), 10

    monkeypatch.setattr(llm, "ask_llm", ask)
    result = asyncio.run(router.send("Which payment methods do you accept?", USER))
    assert result["agent"] == "general_info"
    assert result["status"] == "completed"
    assert result["answer"] == PAYMENT_ANSWER


def test_send_explains_a_refund_that_waits_for_approval(monkeypatch):
    replies = [answer("", "refund"), REFUND]
    monkeypatch.setattr(llm, "ask_llm", lambda messages, schemas=None: (replies.pop(0), 10))
    result = asyncio.run(router.send("Customer 5 asks for a refund for order 1042", USER))
    assert result["agent"] == "refund"
    assert result["status"] == "waiting"
    assert result["answer"] == "This needs a human approval first (pending action 1)."


def test_send_does_not_crash_on_the_rate_limit(monkeypatch):
    monkeypatch.setattr(llm, "ask_llm", reply_with("general_info"))
    monkeypatch.setattr(agent, "MAX_RUNS_PER_HOUR", 0)
    result = asyncio.run(router.send("Which payment methods do you accept?", USER))
    assert result["status"] == "failed"
    assert result["answer"].startswith("Sorry, this could not be answered (tester already started 0 runs")
