import asyncio
import shutil
import time
import uuid

from refund_agent import agent, audit, database, tools
from refund_agent.registry import run_tool


def use_demo_folder(folder):
    shutil.rmtree(folder, ignore_errors=True)
    audit.AUDIT_FILE = folder + "/audit.jsonl"
    database.DB_FILE = folder + "/refund_agent.db"
    agent.NOTIFY_FILE = folder + "/notifications.jsonl"
    tools.DRAFTS_FILE = folder + "/email_drafts.jsonl"
    tools.REFUNDS_FILE = folder + "/refunds.jsonl"
    tools.OUTBOX_FILE = folder + "/outbox.jsonl"


async def speed_test():
    calls = agent.lookup_calls(1042, 5)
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
    await speed_test()
    user = "demo-" + uuid.uuid4().hex[:6]
    for number in [1, 2, 3]:
        print(f"\nRun {number} of 3: {agent.TASK}")
        try:
            result = await agent.run_agent(agent.TASK, user)
        except RuntimeError as error:
            print("  Stopped:", error)
            continue
        for record in audit.get_audit(result["run_id"]):
            print("  " + audit.short_line(record))
        print("  Stopped because:", result["stop_reason"])
    print("\n3 runs finished, the agent did not crash.")


if __name__ == "__main__":
    use_demo_folder("results/demo_parallel")
    asyncio.run(run_demo())
