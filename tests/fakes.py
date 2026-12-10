import asyncio
import json

from refund_agent import agent, audit, llm

TASK = "Customer 5 asks for a refund for order 1042"
USER = "tester"
NO_IDS_TASK = "Please refund my headphones"


def call(thought, name, args):
    tool_call = {"id": "call_" + name, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
    return {"thought": thought, "text": "", "tool_call": tool_call}


def answer(thought, text):
    return {"thought": thought, "text": text, "tool_call": None}


GET_ORDER = call("I need the order first.", "get_order", {"order_id": 1042})
CHECK_POLICY = call("Order 1042 belongs to customer 5. Now I check the policy.", "check_policy", {"order_id": 1042})
REFUND = call("The order is eligible, so I refund the full 89.99.", "issue_refund", {"order_id": 1042, "amount": 89.99})
RETRY_POLICY = call("check_policy failed, so I call it again.", "check_policy", {"order_id": 1042})


def fake_llm(replies):
    def ask(messages, schemas=None):
        return replies.pop(0), 100

    return ask


def run_with(monkeypatch, replies, task=TASK):
    monkeypatch.setattr(llm, "ask_llm", fake_llm(replies))
    result = asyncio.run(agent.run_agent(task, USER))
    return result, audit.get_audit(result["run_id"])


def lines_of(records):
    return [audit.short_line(record) for record in records]
