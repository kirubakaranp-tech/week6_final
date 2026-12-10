import json
import sys
import uuid

from refund_agent import audit, llm
from refund_agent.registry import PENDING, run_tool, tool_schemas

MAX_STEPS = 8
TASK = "Customer 5 asks for a refund for order 1042"
SYSTEM_PROMPT = """You are a refund agent for an online store. Use the tools, one at a time.

How to work:
1. Call get_order to read the order.
2. Make sure the order belongs to the customer who asks.
3. Call check_policy for the order.
4. If it is eligible, call issue_refund with the order total. Never refund more than max_refund.
5. If it is not eligible or it belongs to another customer, call draft_email to explain why to the customer.
6. When you are done, reply with a short summary for the store team."""


def read_arguments(text):
    try:
        return json.loads(text or "{}")
    except ValueError:
        return text


def run_agent(task):
    run_id = "run-" + uuid.uuid4().hex[:8]
    tools = tool_schemas()
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": task},
    ]
    for step in range(1, MAX_STEPS + 1):
        reply, tokens = llm.ask_llm(messages, tools)
        call = reply["tool_call"]
        if call is None and reply["text"]:
            audit.log_step(run_id, step, reply["thought"], "final_answer", {}, reply["text"], tokens)
            return {"run_id": run_id, "stop_reason": "final answer", "answer": reply["text"]}
        if call is None:
            observation = {"status": "error", "message": "call a tool or give a final answer"}
            audit.log_step(run_id, step, reply["thought"], "empty_reply", {}, observation, tokens)
            messages.append({"role": "user", "content": json.dumps(observation)})
            continue
        action = call["function"]["name"]
        action_input = read_arguments(call["function"]["arguments"])
        observation = run_tool(action, action_input)
        audit.log_step(run_id, step, reply["thought"], action, action_input, observation, tokens)
        if observation["status"] == PENDING:
            return {"run_id": run_id, "stop_reason": "pending approval", "answer": ""}
        messages.append({"role": "assistant", "content": reply["text"], "tool_calls": [call]})
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(observation)})
    return {"run_id": run_id, "stop_reason": f"reached the limit of {MAX_STEPS} steps", "answer": ""}


def main():
    task = " ".join(sys.argv[1:]) or TASK
    print("Task:", task)
    try:
        result = run_agent(task)
    except RuntimeError as error:
        print("Stopped:", error)
        return
    print()
    audit.print_audit(result["run_id"])
    print()
    print("Stopped because:", result["stop_reason"])
    if result["answer"]:
        print("Final answer:", result["answer"])


if __name__ == "__main__":
    main()
