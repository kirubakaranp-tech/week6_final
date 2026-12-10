import asyncio
import json
import sys
import time

from fakes import answer, call
from refund_agent import llm, orchestrator, prompts

ORDER_ANSWER = "Your desk lamp from order 1046 is in transit."
PAYMENT_ANSWER = "We accept UPI, credit cards, debit cards and cash on delivery."


def store_llm(messages, schemas=None):
    time.sleep(0.3)
    system = messages[0]["content"]
    if system == prompts.SPLIT_PROMPT:
        return answer(json.dumps(["Where is order 1046?", "Which payment methods do you accept?"])), 10
    if system == prompts.ROUTER_PROMPT:
        return answer("order_status" if "1046" in messages[1]["content"] else "general_info"), 10
    if system == prompts.STATUS_PROMPT and messages[-1]["role"] == "user":
        return call("get_order", {"order_id": 1046}), 10
    if system == prompts.STATUS_PROMPT:
        return answer(ORDER_ANSWER), 10
    if system == prompts.INFO_PROMPT:
        return answer(PAYMENT_ANSWER), 10
    return answer(ORDER_ANSWER + " " + PAYMENT_ANSWER), 10


def test_2_sub_agents_run_in_parallel_and_give_one_answer(monkeypatch):
    monkeypatch.setattr(llm, "ask_llm", store_llm)
    job = asyncio.run(orchestrator.orchestrate(orchestrator.DEMO_REQUEST, "tester"))
    assert [result["agent"] for result in job["results"]] == ["order_status", "general_info"]
    assert job["answer"] == ORDER_ANSWER + " " + PAYMENT_ANSWER
    assert job["seconds"] < sum(result["seconds"] for result in job["results"]) - 0.3


def test_split_and_combine_have_safe_fallbacks(monkeypatch):
    monkeypatch.setattr(llm, "ask_llm", lambda messages, schemas=None: (answer("not json"), 10))
    assert orchestrator.split("Where is order 1046?") == ["Where is order 1046?"]
    monkeypatch.setattr(llm, "ask_llm", lambda messages, schemas=None: (answer("It arrives in 2 days."), 10))
    results = [{"answer": ORDER_ANSWER}, {"answer": PAYMENT_ANSWER}]
    assert orchestrator.combine("Where is order 1046?", results) == f"- {ORDER_ANSWER}\n- {PAYMENT_ANSWER}"


def test_main_prints_each_sub_agent_and_the_answer(monkeypatch, capsys):
    monkeypatch.setattr(llm, "ask_llm", store_llm)
    monkeypatch.setattr(sys, "argv", ["orchestrator"])
    orchestrator.main()
    output = capsys.readouterr().out
    assert "- order_status agent (" in output
    assert "Sub-agents in parallel:" in output
    assert "Answer: " + ORDER_ANSWER in output
