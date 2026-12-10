import asyncio
import json

from refund_agent import agent, audit, llm

TASK = "Customer 5 asks for a refund for order 1042"


def call(name, args):
    tool_call = {"id": "call_" + name, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
    return {"thought": "I call " + name, "text": "", "tool_call": tool_call}


def answer(text):
    return {"thought": "I am done.", "text": text, "tool_call": None}


REFUND = call("issue_refund", {"order_id": 1042, "amount": 89.99})
RETRY_POLICY = call("check_policy", {"order_id": 1042})


def fake_llm(monkeypatch, replies):
    def ask(messages, tools=None):
        return replies.pop(0), 100

    monkeypatch.setattr(llm, "ask_llm", ask)


def run(monkeypatch, replies, task=TASK, specialist="refund"):
    fake_llm(monkeypatch, replies)
    result = asyncio.run(agent.run_agent(task, "tester", specialist))
    return result, [audit.short_line(record) for record in audit.get_audit(result["run_id"])]
