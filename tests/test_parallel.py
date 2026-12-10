import asyncio

from fakes import REFUND, RETRY_POLICY, answer, run
from refund_agent import audit, demo, llm, tools


def test_the_3_lookups_run_at_the_same_time(monkeypatch):
    monkeypatch.setattr(tools, "LOOKUP_SECONDS", 0.2)
    sequential, parallel = asyncio.run(demo.speed_test())
    assert sequential >= 0.6
    assert parallel < 0.4


def test_a_failed_tool_goes_back_to_the_ai_and_retry_1_succeeds(monkeypatch, capsys):
    monkeypatch.setattr(tools, "FAIL_RATE", 0.5)
    numbers = iter([0.1, 0.9])
    monkeypatch.setattr(tools.random, "random", lambda: next(numbers))
    result, lines = run(monkeypatch, [RETRY_POLICY, REFUND])
    assert lines[2:] == [
        "Step 3: check_policy(1042) -> error",
        "Step 4: check_policy(1042) -> eligible",
        "Step 5: issue_refund(1042, 89.99) -> PENDING APPROVAL",
    ]
    assert "Tool failed: check_policy timeout -> retry 1 succeeded" in capsys.readouterr().out


def test_a_tool_is_retried_at_most_2_times(monkeypatch, capsys):
    monkeypatch.setattr(tools, "FAIL_RATE", 1)
    result, lines = run(monkeypatch, [RETRY_POLICY] * 3 + [answer("A human must check order 1042.")])
    records = audit.get_audit(result["run_id"])
    assert [record["observation"].get("retries_left") for record in records[2:6]] == [2, 1, 0, None]
    assert records[5]["observation"]["message"] == "check_policy failed 3 times, do not call it again"
    assert "no retries left" in capsys.readouterr().out
    assert result["answer"] == "A human must check order 1042."


def test_3_demo_runs_never_crash(monkeypatch, capsys):
    monkeypatch.setattr(tools, "FAIL_RATE", 1)

    def ask(messages, schemas=None):
        if '"retries_left": 0' in messages[-1]["content"]:
            return answer("A human must check order 1042."), 100
        return RETRY_POLICY, 100

    monkeypatch.setattr(llm, "ask_llm", ask)
    asyncio.run(demo.run_demo())
    output = capsys.readouterr().out
    assert output.count("Stopped because: final answer") == 3
    assert "3 runs finished, the agent did not crash." in output
