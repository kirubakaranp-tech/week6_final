import asyncio
import time

from refund_agent import agent, guards, llm, prompts
from refund_agent.helpers import read_json

ROUTES = ["refund", "order_status", "general_info"]
TESTS_FILE = "data/routing_tests.json"


def route(request):
    question = guards.mask_pii(request)
    messages = [{"role": "system", "content": prompts.ROUTER_PROMPT}, {"role": "user", "content": question}]
    reply, tokens = llm.ask_llm(messages)
    text = reply["text"].lower().replace("-", "_").replace(" ", "_")
    for name in ROUTES:
        if name in text:
            return name
    return "general_info"


async def send(request, user):
    start = time.perf_counter()
    name = await asyncio.to_thread(route, request)
    result = await agent.run_agent(request, user, name)
    if result["status"] == "waiting":
        result["answer"] = f"This needs a human approval first (pending action {result['pending_action_id']})."
    elif not result["answer"]:
        result["answer"] = f"Sorry, this could not be answered ({result['stop_reason']})."
    result["agent"] = name
    result["request"] = request
    result["seconds"] = time.perf_counter() - start
    return result


def evaluate():
    tests = read_json(TESTS_FILE)
    correct = 0
    for test in tests:
        name = route(test["request"])
        if name == test["expected"]:
            correct += 1
            print(f"ok     {test['request']} -> {name}")
        else:
            print(f"WRONG  {test['request']} -> {name} (expected {test['expected']})")
    print(f"\nRouting accuracy {correct}/{len(tests)}")
    return correct


if __name__ == "__main__":
    try:
        evaluate()
    except RuntimeError as error:
        print("Stopped:", error)
