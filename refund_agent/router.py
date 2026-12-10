import asyncio
import time

from refund_agent import agent, guards, llm, prompts
from refund_agent.helpers import read_json

ROUTES = ["refund", "order_status", "general_info"]
TESTS_FILE = "data/routing_tests.json"


def route(request):
    messages = [
        {"role": "system", "content": prompts.ROUTER_PROMPT},
        {"role": "user", "content": guards.mask_pii(request)},
    ]
    reply, tokens = llm.ask_llm(messages)
    text = reply["text"].lower().replace("-", "_").replace(" ", "_")
    for name in ROUTES:
        if name in text:
            return name
    return "general_info"


def explain(result):
    if result["status"] == "waiting":
        return f"This needs a human approval first (pending action {result['pending_action_id']})."
    return f"Sorry, this could not be answered ({result['stop_reason']})."


async def send(request, user):
    start = time.perf_counter()
    result = {"agent": "none", "run_id": "", "status": "failed", "stop_reason": "", "answer": ""}
    try:
        result["agent"] = await asyncio.to_thread(route, request)
        result.update(await agent.run_agent(request, user, result["agent"]))
    except (agent.RateLimitError, RuntimeError) as error:
        result["stop_reason"] = str(error)
    result["request"] = request
    result["answer"] = result["answer"] or explain(result)
    result["seconds"] = time.perf_counter() - start
    return result


def evaluate():
    tests = read_json(TESTS_FILE)
    correct = 0
    for test in tests:
        got = route(test["request"])
        if got == test["expected"]:
            correct += 1
        mark = "ok" if got == test["expected"] else "WRONG"
        print(f"{test['expected']:<13} -> {got:<13} {mark:<6} {test['request']}")
    print(f"\nRouting accuracy {correct}/{len(tests)}")
    return correct


def main():
    try:
        evaluate()
    except RuntimeError as error:
        print("Stopped:", error)


if __name__ == "__main__":
    main()
