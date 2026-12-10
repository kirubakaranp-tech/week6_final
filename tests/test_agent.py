import sys

from fakes import REFUND, answer, call, fake_llm, run
from refund_agent import agent, audit


def test_refund_task_stops_at_pending_approval(monkeypatch):
    result, lines = run(monkeypatch, [REFUND])
    assert lines == [
        "Step 1: get_order(1042) -> found",
        "Step 2: get_customer(5) -> found",
        "Step 3: check_policy(1042) -> eligible",
        "Step 4: issue_refund(1042, 89.99) -> PENDING APPROVAL",
    ]
    assert result["status"] == "waiting"


def test_audit_has_every_field_and_masks_emails(monkeypatch):
    result, lines = run(monkeypatch, [REFUND])
    record = audit.get_audit(result["run_id"])[0]
    assert list(record) == ["run_id", "timestamp", "step", "thought", "action", "action_input", "observation", "tokens"]
    assert record["observation"]["order"]["email"] == "p***@example.com"
    with open(audit.AUDIT_FILE, encoding="utf-8") as file:
        assert "priya.raman@example.com" not in file.read()


def test_agent_stops_on_a_final_answer(monkeypatch):
    email = call("draft_email", {"customer_id": 5, "text": "Sorry, order 1043 is older than 30 days."})
    replies = [email, answer("Order 1043 is not eligible.")]
    result, lines = run(monkeypatch, replies, "Customer 5 asks for a refund for order 1043")
    assert lines[2:] == [
        "Step 3: check_policy(1043) -> not eligible",
        "Step 4: draft_email(5, Sorry, order 1043 is older than 30 days.) -> draft saved",
        "Step 5: final answer -> Order 1043 is not eligible.",
    ]
    assert result["status"] == "completed"


def test_agent_stops_after_8_iterations(monkeypatch):
    result, lines = run(monkeypatch, [call("get_order", {"order_id": 1042})] * 10)
    assert result["stop_reason"] == "reached the limit of 8 iterations"
    assert len(lines) == 3 + 8


def test_bad_replies_go_back_to_the_ai(monkeypatch):
    replies = [answer(""), call("refund_now", {}), call("get_order", {"order_id": "abc"}), answer("I cannot go on.")]
    result, lines = run(monkeypatch, replies, "Please refund my headphones")
    assert lines == [
        "Step 1: empty_reply() -> error",
        "Step 2: refund_now() -> error",
        "Step 3: get_order(abc) -> error",
        "Step 4: final answer -> I cannot go on.",
    ]


def test_main_prints_the_full_audit_trail(monkeypatch, capsys):
    fake_llm(monkeypatch, [REFUND])
    monkeypatch.setattr(sys, "argv", ["agent"])
    agent.main()
    output = capsys.readouterr().out
    assert "Step 4: issue_refund(1042, 89.99) -> PENDING APPROVAL" in output
    assert "  thought: " in output


def test_audit_command_prints_the_last_run(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["audit"])
    audit.main()
    assert "No runs yet" in capsys.readouterr().out
    result, lines = run(monkeypatch, [REFUND])
    audit.main()
    assert f"Audit trail for {result['run_id']} (4 steps, 100 tokens)" in capsys.readouterr().out
