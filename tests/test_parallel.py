import asyncio
import time

from fakes import REFUND, RETRY_POLICY, TASK, USER, answer, lines_of, run_with
from refund_agent import agent, audit, demo, llm, tools


def test_speed_test_shows_the_time_saved(monkeypatch, capsys):
    monkeypatch.setattr(tools, "LOOKUP_SECONDS", 0.2)
    sequential, parallel = asyncio.run(demo.speed_test(1042, 5))
    assert sequential >= 0.6
    assert parallel < 0.4
    output = capsys.readouterr().out
    assert output.startswith("Sequential ")
    assert " s | Parallel " in output
    assert " s | saved " in output


def test_the_agent_runs_the_3_lookups_at_the_same_time(monkeypatch):
    monkeypatch.setattr(tools, "LOOKUP_SECONDS", 0.2)
    start = time.perf_counter()
    run_with(monkeypatch, [REFUND])
    assert time.perf_counter() - start < 0.5


def test_a_failed_tool_goes_back_to_the_ai_and_retry_1_succeeds(monkeypatch, capsys):
    monkeypatch.setattr(tools, "FAIL_RATE", 0.5)
    random_numbers = iter([0.1, 0.9])
    monkeypatch.setattr(tools.random, "random", lambda: next(random_numbers))
    replies = [RETRY_POLICY, REFUND]
    seen = []

    def ask(messages, schemas=None):
        seen.append(messages[-1]["content"])
        return replies.pop(0), 100

    monkeypatch.setattr(llm, "ask_llm", ask)
    result = asyncio.run(agent.run_agent(TASK, USER))
    assert lines_of(audit.get_audit(result["run_id"])) == [
        "Step 1: get_order(1042) -> found",
        "Step 2: get_customer(5) -> found",
        "Step 3: check_policy(1042) -> error",
        "Step 4: check_policy(1042) -> eligible",
        "Step 5: issue_refund(1042, 89.99) -> PENDING APPROVAL",
    ]
    assert seen[0].startswith("Lookup results: ")
    assert '"check_policy": {"status": "error", "message": "timeout", "retries_left": 2}' in seen[0]
    assert "Tool failed: check_policy timeout -> retry 1 succeeded" in capsys.readouterr().out


def test_retries_stop_after_2(monkeypatch, capsys):
    monkeypatch.setattr(tools, "FAIL_RATE", 1)
    final = answer("check_policy keeps failing.", "A human must check order 1042.")
    result, records = run_with(monkeypatch, [RETRY_POLICY, RETRY_POLICY, RETRY_POLICY, final])
    assert lines_of(records) == [
        "Step 1: get_order(1042) -> found",
        "Step 2: get_customer(5) -> found",
        "Step 3: check_policy(1042) -> error",
        "Step 4: check_policy(1042) -> error",
        "Step 5: check_policy(1042) -> error",
        "Step 6: check_policy(1042) -> error",
        "Step 7: final answer -> A human must check order 1042.",
    ]
    assert [records[number]["observation"]["retries_left"] for number in [2, 3, 4]] == [2, 1, 0]
    blocked = {"status": "error", "message": "check_policy failed 3 times, do not call it again"}
    assert records[5]["observation"] == blocked
    assert "Tool failed: check_policy timeout -> retry 2 failed, no retries left" in capsys.readouterr().out
    assert result["stop_reason"] == "final answer"


def test_demo_runs_3_times_and_never_crashes(monkeypatch, capsys):
    monkeypatch.setattr(tools, "FAIL_RATE", 1)

    def ask(messages, schemas=None):
        if '"retries_left": 0' in messages[-1]["content"]:
            return answer("check_policy is down.", "A human must check this refund."), 100
        return RETRY_POLICY, 100

    monkeypatch.setattr(llm, "ask_llm", ask)
    asyncio.run(demo.run_demo())
    output = capsys.readouterr().out
    assert output.startswith("Sequential ")
    assert output.count("Stopped because: final answer") == 3
    assert output.count("no retries left") == 3
    assert "3 of 3 runs completed, no crash." in output


def test_demo_keeps_going_when_the_ai_is_down(monkeypatch, capsys):
    def broken_llm(messages, schemas):
        raise RuntimeError("the AI call failed: connection error")

    monkeypatch.setattr(llm, "ask_llm", broken_llm)
    asyncio.run(demo.run_demo())
    output = capsys.readouterr().out
    assert output.count("Stopped: the AI call failed") == 3
    assert "0 of 3 runs completed, no crash." in output
