import asyncio
import getpass
import json
import re
import sys
import uuid

from refund_agent import audit, database, guards, llm, prompts
from refund_agent.helpers import add_line, read_json
from refund_agent.registry import PENDING, REGISTRY, WRITE, run_tool, tool_schemas

MAX_ITERATIONS = 8
MAX_RETRIES = 2
MAX_RUNS_PER_HOUR = 5
TASK = "Customer 5 asks for a refund for order 1042"
STORE_FILE = "data/store_info.json"
NOTIFY_FILE = "results/notifications.jsonl"
AGENTS = {
    "refund": {"prompt": prompts.REFUND_PROMPT, "tools": list(REGISTRY)},
    "order_status": {"prompt": prompts.STATUS_PROMPT, "tools": ["get_order", "get_customer"]},
    "general_info": {"prompt": prompts.INFO_PROMPT, "tools": []},
}


def find_ids(task):
    customer = re.search(r"customer\s+(\d+)", task, re.IGNORECASE)
    order = re.search(r"order\s+(\d+)", task, re.IGNORECASE)
    if customer and order:
        return int(order.group(1)), int(customer.group(1))
    return None


def lookup_calls(order_id, customer_id):
    return [
        ("get_order", {"order_id": order_id}),
        ("get_customer", {"customer_id": customer_id}),
        ("check_policy", {"order_id": order_id}),
    ]


def evidence_of(messages):
    return " ".join(message["content"] for message in messages if message["role"] in ["user", "tool"])


async def use_tool(run_id, name, args, failures, evidence):
    errors = failures.get(name, [])
    if len(errors) > MAX_RETRIES:
        return {"status": "error", "message": f"{name} failed {len(errors)} times, do not call it again"}
    problem = ""
    if isinstance(args, dict) and "text" in args:
        problem = guards.check_output(str(args["text"]), evidence)
    if problem:
        observation = {"status": "error", "message": "output guard: " + problem}
    else:
        observation = await run_tool(name, args)
    if guards.remove_injection(observation):
        observation["guard"] = "removed a prompt injection from the order note"
        print("Guard: removed a prompt injection from the order note")
    if observation["status"] == "error":
        failures[name] = errors + [observation["message"]]
        observation["retries_left"] = MAX_RETRIES + 1 - len(failures[name])
        if observation["retries_left"] == 0:
            print(f"Tool failed: {name} {observation['message']} -> retry {MAX_RETRIES} failed, no retries left")
        return observation
    if errors:
        print(f"Tool failed: {name} {errors[-1]} -> retry {len(errors)} succeeded")
        failures[name] = []
    if REGISTRY[name]["risk"] == WRITE:
        message = audit.mask(f"{name} ran: {json.dumps(observation)}")
        add_line(NOTIFY_FILE, {"run_id": run_id, "message": message})
        print("NOTIFY:", message)
    return observation


async def parallel_lookups(run_id, order_id, customer_id, failures):
    calls = lookup_calls(order_id, customer_id)
    results = await asyncio.gather(*[use_tool(run_id, name, args, failures, "") for name, args in calls])
    found = {}
    for (name, args), observation in zip(calls, results):
        audit.log_step(run_id, "Look up order, customer and policy at the same time.", name, args, observation, 0)
        found[name] = observation
    return found


def finish(run_id, status, stop_reason, answer, messages):
    database.save_run(run_id, status, answer, messages)
    return {"run_id": run_id, "status": status, "stop_reason": stop_reason, "answer": answer}


async def agent_loop(run_id, messages, failures, tools):
    for _ in range(MAX_ITERATIONS):
        reply, tokens = await asyncio.to_thread(llm.ask_llm, messages, tools)
        call = reply["tool_call"]
        if call is None and not reply["text"]:
            observation = {"status": "error", "message": "call a tool or give a final answer"}
            audit.log_step(run_id, reply["thought"], "empty_reply", {}, observation, tokens)
            messages.append({"role": "user", "content": json.dumps(observation)})
            continue
        if call is None:
            problem = guards.check_output(reply["text"], evidence_of(messages))
            if not problem:
                audit.log_step(run_id, reply["thought"], "final_answer", {}, reply["text"], tokens)
                return finish(run_id, "completed", "final answer", reply["text"], messages)
            observation = {"status": "blocked", "message": f"output guard: {problem}. Write it again."}
            audit.log_step(run_id, reply["thought"], "output_guard", {"text": reply["text"]}, observation, tokens)
            messages.append({"role": "user", "content": json.dumps(observation)})
            continue
        action = call["function"]["name"]
        try:
            action_input = json.loads(call["function"]["arguments"] or "{}")
        except ValueError:
            action_input = call["function"]["arguments"]
        observation = await use_tool(run_id, action, action_input, failures, evidence_of(messages))
        messages.append({"role": "assistant", "content": reply["text"], "tool_calls": [call]})
        if observation["status"] == PENDING:
            observation["action_id"] = database.add_action(run_id, action, action_input, call["id"])
        audit.log_step(run_id, reply["thought"], action, action_input, observation, tokens)
        if observation["status"] == PENDING:
            result = finish(run_id, "waiting", "pending approval", "", messages)
            result["pending_action_id"] = observation["action_id"]
            return result
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(observation)})
    return finish(run_id, "stopped", f"reached the limit of {MAX_ITERATIONS} iterations", "", messages)


async def run_agent(task, user, specialist="refund"):
    if database.count_recent_runs(user) >= MAX_RUNS_PER_HOUR:
        message = f"{user} already started {MAX_RUNS_PER_HOUR} runs in the last hour, try again later"
        audit.log_step("rate_limited", message, "rate_limit", {"user": user}, {"status": 429, "message": message}, 0)
        return {"run_id": "", "status": "rate limited", "stop_reason": message, "answer": ""}
    run_id = "run-" + uuid.uuid4().hex[:8]
    text = guards.mask_pii(task)
    database.start_run(run_id, user, text)
    if text != task:
        print("Input guard: masked personal data")
        audit.log_step(run_id, "The request has personal data.", "input_guard", {"task": text}, {"status": "masked"}, 0)
    problem = guards.check_input(task, specialist == "refund")
    if problem:
        print("Input guard: blocked,", problem)
        observation = {"status": "blocked", "reason": problem}
        audit.log_step(run_id, problem, "input_guard", {"task": text}, observation, 0)
        return finish(run_id, "blocked", "input guard: " + problem, "", [])
    messages = [{"role": "system", "content": AGENTS[specialist]["prompt"]}, {"role": "user", "content": text}]
    failures = {}
    ids = find_ids(text)
    if specialist == "refund" and ids:
        found = await parallel_lookups(run_id, ids[0], ids[1], failures)
        messages.append({"role": "user", "content": "Lookup results: " + json.dumps(found)})
    if specialist == "general_info":
        messages.append({"role": "user", "content": "Store facts: " + json.dumps(read_json(STORE_FILE))})
    return await agent_loop(run_id, messages, failures, tool_schemas(AGENTS[specialist]["tools"]))


async def decide(action_id, approved):
    action = database.get_action(action_id)
    if action is None:
        raise LookupError(f"pending action {action_id} does not exist")
    status = "approved" if approved else "rejected"
    if not database.decide_action(action_id, status):
        raise ValueError(f"pending action {action_id} is already {action['status']}")
    if approved:
        observation = await run_tool(action["tool"], action["args"], approved=True)
    else:
        observation = {"status": "rejected", "message": f"a human rejected {action['tool']}, it was not done"}
    print(f"Human decision: {status} pending action {action_id}")
    audit.log_step(action["run_id"], f"A human {status} it.", action["tool"], action["args"], observation, 0)
    messages = database.get_messages(action["run_id"])
    messages.append({"role": "tool", "tool_call_id": action["tool_call_id"], "content": json.dumps(observation)})
    result = await agent_loop(action["run_id"], messages, {}, tool_schemas(AGENTS["refund"]["tools"]))
    result["action_result"] = observation
    return result


def main():
    task = " ".join(sys.argv[1:]) or TASK
    print("Task:", task)
    try:
        result = asyncio.run(run_agent(task, getpass.getuser()))
    except RuntimeError as error:
        print("Stopped:", error)
        return
    if result["run_id"]:
        print()
        audit.print_audit(result["run_id"])
    print("\nStopped because:", result["stop_reason"])
    if result["answer"]:
        print("Final answer:", result["answer"])


if __name__ == "__main__":
    main()
