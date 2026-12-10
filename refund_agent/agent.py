import asyncio
import json
import re
import sys
import time
import uuid

from refund_agent import audit, llm
from refund_agent.registry import PENDING, run_tool, tool_schemas

MAX_ITERATIONS = 8
MAX_RETRIES = 2
TASK = "Customer 5 asks for a refund for order 1042"
LOOKUP_THOUGHT = "Look up the order, the customer and the policy at the same time."
SYSTEM_PROMPT = """You are a refund agent for an online store. Use the tools, one at a time.

At the start, get_order, get_customer and check_policy are called for you at the same time
and you get their results. If there are no results, call these tools yourself.

How to work:
1. Make sure the order belongs to the customer who asks.
2. If a tool returns an error, call it again. You can retry a tool at most 2 times.
3. If check_policy says eligible, call issue_refund with the order total. Never refund more than max_refund.
4. If it is not eligible or it belongs to another customer, call draft_email to explain why to the customer.
5. If check_policy still fails after 2 retries, do not refund. Say that a human must check it.
6. When you are done, reply with a short summary for the store team."""


def find_ids(task):
    customer = re.search(r"customer\s+(\d+)", task, re.IGNORECASE)
    order = re.search(r"order\s+(\d+)", task, re.IGNORECASE)
    if customer is None or order is None:
        return None
    return int(order.group(1)), int(customer.group(1))


def lookup_calls(order_id, customer_id):
    return [
        ("get_order", {"order_id": order_id}),
        ("get_customer", {"customer_id": customer_id}),
        ("check_policy", {"order_id": order_id}),
    ]


def read_arguments(text):
    try:
        return json.loads(text or "{}")
    except ValueError:
        return text


async def use_tool(name, args, failures):
    errors = failures.setdefault(name, [])
    if len(errors) > MAX_RETRIES:
        return {"status": "error", "message": f"{name} failed {len(errors)} times, do not call it again"}
    observation = await run_tool(name, args)
    if observation["status"] == "error":
        errors.append(observation["message"])
        observation["retries_left"] = MAX_RETRIES + 1 - len(errors)
        if observation["retries_left"] == 0:
            print(f"Tool failed: {name} {observation['message']} -> retry {MAX_RETRIES} failed, no retries left")
    elif errors:
        print(f"Tool failed: {name} {errors[-1]} -> retry {len(errors)} succeeded")
        errors.clear()
    return observation


async def parallel_lookups(run_id, order_id, customer_id, failures):
    calls = lookup_calls(order_id, customer_id)
    start = time.perf_counter()
    results = await asyncio.gather(*[use_tool(name, args, failures) for name, args in calls])
    print(f"Parallel lookups: {time.perf_counter() - start:.1f} s")
    found = {}
    for (name, args), observation in zip(calls, results):
        audit.log_step(run_id, LOOKUP_THOUGHT, name, args, observation, 0)
        found[name] = observation
    return found


async def run_agent(task):
    run_id = "run-" + uuid.uuid4().hex[:8]
    tools = tool_schemas()
    failures = {}
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": task},
    ]
    ids = find_ids(task)
    if ids is not None:
        order_id, customer_id = ids
        found = await parallel_lookups(run_id, order_id, customer_id, failures)
        messages.append({"role": "user", "content": "Lookup results: " + json.dumps(found)})
    for _ in range(MAX_ITERATIONS):
        reply, tokens = llm.ask_llm(messages, tools)
        call = reply["tool_call"]
        if call is None and reply["text"]:
            audit.log_step(run_id, reply["thought"], "final_answer", {}, reply["text"], tokens)
            return {"run_id": run_id, "stop_reason": "final answer", "answer": reply["text"]}
        if call is None:
            observation = {"status": "error", "message": "call a tool or give a final answer"}
            audit.log_step(run_id, reply["thought"], "empty_reply", {}, observation, tokens)
            messages.append({"role": "user", "content": json.dumps(observation)})
            continue
        action = call["function"]["name"]
        action_input = read_arguments(call["function"]["arguments"])
        observation = await use_tool(action, action_input, failures)
        audit.log_step(run_id, reply["thought"], action, action_input, observation, tokens)
        if observation["status"] == PENDING:
            return {"run_id": run_id, "stop_reason": "pending approval", "answer": ""}
        messages.append({"role": "assistant", "content": reply["text"], "tool_calls": [call]})
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(observation)})
    return {"run_id": run_id, "stop_reason": f"reached the limit of {MAX_ITERATIONS} iterations", "answer": ""}


def main():
    task = " ".join(sys.argv[1:]) or TASK
    print("Task:", task)
    try:
        result = asyncio.run(run_agent(task))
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
