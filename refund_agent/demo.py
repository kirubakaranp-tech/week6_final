import asyncio
import time

from refund_agent import agent, audit
from refund_agent.registry import run_tool

RUNS = 3


async def speed_test(order_id, customer_id):
    calls = agent.lookup_calls(order_id, customer_id)
    start = time.perf_counter()
    for name, args in calls:
        await run_tool(name, args)
    sequential = time.perf_counter() - start
    start = time.perf_counter()
    await asyncio.gather(*[run_tool(name, args) for name, args in calls])
    parallel = time.perf_counter() - start
    print(f"Sequential {sequential:.1f} s | Parallel {parallel:.1f} s | saved {sequential - parallel:.1f} s")
    return sequential, parallel


async def run_demo():
    order_id, customer_id = agent.find_ids(agent.TASK)
    await speed_test(order_id, customer_id)
    completed = 0
    for number in range(1, RUNS + 1):
        print(f"\nRun {number} of {RUNS}: {agent.TASK}")
        try:
            result = await agent.run_agent(agent.TASK)
        except RuntimeError as error:
            print("Stopped:", error)
            continue
        for record in audit.get_audit(result["run_id"]):
            print("  " + audit.short_line(record))
        print("  Stopped because:", result["stop_reason"])
        completed += 1
    print(f"\n{completed} of {RUNS} runs completed, no crash.")


if __name__ == "__main__":
    asyncio.run(run_demo())
