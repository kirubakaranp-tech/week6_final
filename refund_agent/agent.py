import asyncio
import getpass
import json
import re
import sys
import time
import uuid

from refund_agent import audit, database, guards, llm, prompts
from refund_agent.helpers import read_json
from refund_agent.registry import PENDING, REGISTRY, WRITE, run_tool, tool_schemas

MAX_ITERATIONS = 8
MAX_RETRIES = 2
MAX_RUNS_PER_HOUR = 5
TASK = "Customer 5 asks for a refund for order 1042"
LOOKUP_THOUGHT = "Look up the order, the customer and the policy at the same time."
STORE_INFO_FILE = "data/store_info.json"
SPECIALISTS = {
    "refund": {
        "prompt": prompts.REFUND_PROMPT,
        "tools": list(REGISTRY),
        "context": "lookups",
        "check_scope": True,
    },
    "order_status": {
        "prompt": prompts.STATUS_PROMPT,
        "tools": ["get_order", "get_customer"],
        "context": None,
        "check_scope": False,
    },
    "general_info": {
        "prompt": prompts.INFO_PROMPT,
        "tools": [],
        "context": "store facts",
        "check_scope": False,
    },
}


class RateLimitError(Exception):
    pass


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


def evidence_of(messages):
    return " ".join(message["content"] for message in messages if message["role"] in ["user", "tool"])


def notify(run_id, message):
    message = audit.mask(message)
    database.add_notification(run_id, message)
    print("NOTIFY:", message)


async def guarded_tool(run_id, name, args, evidence):
    if isinstance(args, dict) and "text" in args:
        problems = guards.check_output(str(args["text"]), evidence)
        if problems:
            return {"status": "error", "message": "output guard: " + "; ".join(problems)}
    observation = await run_tool(name, args)
    if guards.remove_injection(observation):
        observation["guard"] = "removed a prompt injection from the order note"
        print("Guard: removed a prompt injection from the order note")
    if name in REGISTRY and REGISTRY[name]["risk"] == WRITE and observation["status"] != "error":
        notify(run_id, f"{name} ran: {json.dumps(observation)}")
    return observation


async def use_tool(run_id, name, args, failures, evidence):
    errors = failures.setdefault(name, [])
    if len(errors) > MAX_RETRIES:
        return {"status": "error", "message": f"{name} failed {len(errors)} times, do not call it again"}
    observation = await guarded_tool(run_id, name, args, evidence)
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
    results = await asyncio.gather(*[use_tool(run_id, name, args, failures, "") for name, args in calls])
    print(f"Parallel lookups: {time.perf_counter() - start:.1f} s")
    found = {}
    for (name, args), observation in zip(calls, results):
        audit.log_step(run_id, LOOKUP_THOUGHT, name, args, observation, 0)
        found[name] = observation
    return found


def finish_run(run_id, status, stop_reason, answer, messages):
    database.save_run(run_id, status, stop_reason, answer, messages)
    return {"run_id": run_id, "status": status, "stop_reason": stop_reason, "answer": answer}


async def agent_loop(run_id, messages, failures, tools):
    allowed = [schema["function"]["name"] for schema in tools]
    for _ in range(MAX_ITERATIONS):
        reply, tokens = await asyncio.to_thread(llm.ask_llm, messages, tools)
        call = reply["tool_call"]
        if call is None and reply["text"]:
            problems = guards.check_output(reply["text"], evidence_of(messages))
            if not problems:
                audit.log_step(run_id, reply["thought"], "final_answer", {}, reply["text"], tokens)
                return finish_run(run_id, "completed", "final answer", reply["text"], messages)
            observation = {"status": "blocked", "message": "output guard: " + "; ".join(problems) + ". Write it again."}
            audit.log_step(run_id, reply["thought"], "output_guard", {"text": reply["text"]}, observation, tokens)
            messages.append({"role": "user", "content": json.dumps(observation)})
            continue
        if call is None:
            observation = {"status": "error", "message": "call a tool or give a final answer"}
            audit.log_step(run_id, reply["thought"], "empty_reply", {}, observation, tokens)
            messages.append({"role": "user", "content": json.dumps(observation)})
            continue
        action = call["function"]["name"]
        action_input = read_arguments(call["function"]["arguments"])
        if action in REGISTRY and action not in allowed:
            observation = {"status": "error", "message": f"{action} is not a tool of this agent"}
        else:
            observation = await use_tool(run_id, action, action_input, failures, evidence_of(messages))
        messages.append({"role": "assistant", "content": reply["text"], "tool_calls": [call]})
        if observation["status"] == PENDING:
            observation["action_id"] = database.add_pending_action(run_id, action, action_input, call["id"])
            audit.log_step(run_id, reply["thought"], action, action_input, observation, tokens)
            result = finish_run(run_id, "waiting", "pending approval", "", messages)
            result["pending_action_id"] = observation["action_id"]
            return result
        audit.log_step(run_id, reply["thought"], action, action_input, observation, tokens)
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(observation)})
    return finish_run(run_id, "stopped", f"reached the limit of {MAX_ITERATIONS} iterations", "", messages)


async def run_agent(task, user, specialist="refund"):
    setup = SPECIALISTS[specialist]
    if database.count_recent_runs(user) >= MAX_RUNS_PER_HOUR:
        message = f"{user} already started {MAX_RUNS_PER_HOUR} runs in the last hour, try again later"
        audit.log_step("rate_limited", message, "rate_limit", {"user": user}, {"status": 429, "message": message}, 0)
        raise RateLimitError(message)
    run_id = "run-" + uuid.uuid4().hex[:8]
    check = guards.check_input(task, setup["check_scope"])
    database.start_run(run_id, user, check["text"])
    if check["pii"]:
        print("Input guard: masked", ", ".join(check["pii"]))
        observation = {"status": "masked", "pii": check["pii"]}
        audit.log_step(run_id, "The request has personal data.", "input_guard", {"task": check["text"]}, observation, 0)
    if not check["ok"]:
        print("Input guard: blocked,", check["reason"])
        observation = {"status": "blocked", "reason": check["reason"]}
        audit.log_step(run_id, check["reason"], "input_guard", {"task": check["text"]}, observation, 0)
        return finish_run(run_id, "blocked", "input guard: " + check["reason"], "", [])
    messages = [
        {"role": "system", "content": setup["prompt"]},
        {"role": "user", "content": check["text"]},
    ]
    failures = {}
    ids = find_ids(check["text"])
    if setup["context"] == "lookups" and ids is not None:
        order_id, customer_id = ids
        found = await parallel_lookups(run_id, order_id, customer_id, failures)
        messages.append({"role": "user", "content": "Lookup results: " + json.dumps(found)})
    if setup["context"] == "store facts":
        messages.append({"role": "user", "content": "Store facts: " + json.dumps(read_json(STORE_INFO_FILE))})
    return await agent_loop(run_id, messages, failures, tool_schemas(setup["tools"]))


async def decide(action_id, approved, reviewer):
    action = database.get_action(action_id)
    if action is None:
        raise LookupError(f"pending action {action_id} does not exist")
    status = "approved" if approved else "rejected"
    if not database.decide_action(action_id, status, reviewer):
        raise ValueError(f"pending action {action_id} is already {action['status']}")
    if approved:
        observation = await run_tool(action["tool"], action["args"], approved=True)
    else:
        observation = {"status": "rejected", "message": f"{reviewer} rejected {action['tool']}, it was not done"}
    database.save_action_result(action_id, observation)
    run_id = action["run_id"]
    thought = f"{reviewer} {status} pending action {action_id}"
    print("Human decision:", thought)
    audit.log_step(run_id, thought, action["tool"], action["args"], observation, 0)
    messages = database.get_run(run_id)["messages"]
    messages.append({"role": "tool", "tool_call_id": action["tool_call_id"], "content": json.dumps(observation)})
    database.save_run(run_id, "running", "resumed after the human decision", "", messages)
    result = await agent_loop(run_id, messages, {}, tool_schemas(SPECIALISTS["refund"]["tools"]))
    result["decision"] = status
    result["action_result"] = observation
    return result


def main():
    task = " ".join(sys.argv[1:]) or TASK
    print("Task:", task)
    try:
        result = asyncio.run(run_agent(task, getpass.getuser()))
    except RateLimitError as error:
        print("Stopped (429):", error)
        return
    except RuntimeError as error:
        print("Stopped:", error)
        return
    print()
    audit.print_audit(result["run_id"])
    print()
    print("Stopped because:", result["stop_reason"])
    if result["answer"]:
        print("Final answer:", result["answer"])
    if result["status"] == "waiting":
        print(f"Pending action {result['pending_action_id']} waits for a human. Approve or reject it in the API.")


if __name__ == "__main__":
    main()
