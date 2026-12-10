import json
import sys

from refund_agent import agent, audit, llm, tools
from refund_agent.helpers import read_lines
from refund_agent.registry import tool_schemas

TASK = "Customer 5 asks for a refund for order 1042"


def call(thought, name, args):
    tool_call = {"id": "call_" + name, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
    return {"thought": thought, "text": "", "tool_call": tool_call}


def answer(thought, text):
    return {"thought": thought, "text": text, "tool_call": None}


GET_ORDER = call("I need the order first.", "get_order", {"order_id": 1042})
CHECK_POLICY = call("Order 1042 belongs to customer 5. Now I check the policy.", "check_policy", {"order_id": 1042})
REFUND = call("The order is eligible, so I refund the full 89.99.", "issue_refund", {"order_id": 1042, "amount": 89.99})


def fake_llm(replies):
    def ask(messages, tools):
        return replies.pop(0), 100

    return ask


def run_with(monkeypatch, replies, task=TASK):
    monkeypatch.setattr(llm, "ask_llm", fake_llm(replies))
    result = agent.run_agent(task)
    return result, audit.get_audit(result["run_id"])


def test_refund_task_stops_at_pending_approval(monkeypatch):
    result, records = run_with(monkeypatch, [GET_ORDER, CHECK_POLICY, REFUND])
    assert result["stop_reason"] == "pending approval"
    assert [audit.short_line(record) for record in records] == [
        "Step 1: get_order(1042) -> found",
        "Step 2: check_policy(1042) -> eligible",
        "Step 3: issue_refund(1042, 89.99) -> PENDING APPROVAL",
    ]
    assert read_lines(tools.REFUNDS_FILE) == []


def test_every_step_has_all_fields_and_emails_are_masked(monkeypatch):
    result, records = run_with(monkeypatch, [GET_ORDER, CHECK_POLICY, REFUND])
    fields = ["run_id", "timestamp", "step", "thought", "action", "action_input", "observation", "tokens"]
    for record in records:
        assert list(record) == fields
        assert record["tokens"] == 100
    with open(audit.AUDIT_FILE, encoding="utf-8") as file:
        text = file.read()
    assert "priya.raman@example.com" not in text
    assert records[0]["observation"]["order"]["email"] == "p***@example.com"


def test_mask_hides_emails():
    assert audit.mask("write to priya.raman@example.com today") == "write to p***@example.com today"


def test_each_observation_goes_back_to_the_ai(monkeypatch):
    replies = [GET_ORDER, CHECK_POLICY, REFUND]
    last_messages = []
    given_tools = []

    def ask(messages, tools):
        last_messages.append(messages[-1])
        given_tools.append(tools)
        return replies.pop(0), 100

    monkeypatch.setattr(llm, "ask_llm", ask)
    agent.run_agent(TASK)
    assert len(last_messages) == 3
    assert last_messages[0] == {"role": "user", "content": TASK}
    assert last_messages[1]["role"] == "tool"
    assert last_messages[1]["tool_call_id"] == "call_get_order"
    assert last_messages[1]["content"].startswith('{"status": "found"')
    assert last_messages[2]["content"].startswith('{"status": "eligible"')
    assert given_tools[0] == tool_schemas()


def test_agent_stops_on_final_answer(monkeypatch):
    replies = [
        call("Read the order.", "get_order", {"order_id": 1043}),
        call("Check the policy.", "check_policy", {"order_id": 1043}),
        call("It is not eligible, so I explain why.", "draft_email",
             {"customer_id": 5, "text": "Sorry, order 1043 is past the 30 day window."}),
        answer("The email draft is saved.", "Order 1043 is not eligible. Email drafted."),
    ]
    result, records = run_with(monkeypatch, replies, "Customer 5 asks for a refund for order 1043")
    assert result["stop_reason"] == "final answer"
    assert result["answer"] == "Order 1043 is not eligible. Email drafted."
    email_line = audit.short_line(records[2])
    assert email_line == "Step 3: draft_email(5, Sorry, order 1043 is past the 30 day window.) -> draft saved"
    assert audit.short_line(records[3]) == "Step 4: final answer -> Order 1043 is not eligible. Email drafted."
    assert records[2]["observation"]["to"] == "p***@example.com"
    assert len(read_lines(tools.DRAFTS_FILE)) == 1


def test_agent_stops_after_8_steps(monkeypatch):
    replies = [GET_ORDER] * 10
    result, records = run_with(monkeypatch, replies)
    assert result["stop_reason"] == "reached the limit of 8 steps"
    assert len(records) == 8
    assert len(replies) == 2


def test_bad_replies_are_logged_and_the_agent_goes_on(monkeypatch):
    not_json = call("Read the order.", "get_order", {})
    not_json["tool_call"]["function"]["arguments"] = "order 1042"
    replies = [
        answer("", ""),
        call("Refund right away.", "refund_now", {"order_id": 1042}),
        not_json,
        call("Read the order.", "get_order", {"order_id": "abc"}),
        answer("I cannot go on.", "Stopped, the order id is not clear."),
    ]
    result, records = run_with(monkeypatch, replies)
    assert [audit.short_line(record) for record in records[:4]] == [
        "Step 1: empty_reply() -> error",
        "Step 2: refund_now(1042) -> error",
        "Step 3: get_order(order 1042) -> error",
        "Step 4: get_order(abc) -> error",
    ]
    assert records[1]["observation"]["message"] == "unknown tool refund_now"
    assert records[2]["observation"]["message"] == "action_input must be a JSON object"
    assert result["stop_reason"] == "final answer"


def test_main_prints_the_full_audit_trail(monkeypatch, capsys):
    monkeypatch.setattr(llm, "ask_llm", fake_llm([GET_ORDER, CHECK_POLICY, REFUND]))
    monkeypatch.setattr(sys, "argv", ["agent", TASK])
    agent.main()
    output = capsys.readouterr().out
    assert "Step 1: get_order(1042) -> found" in output
    assert "Step 2: check_policy(1042) -> eligible" in output
    assert "Step 3: issue_refund(1042, 89.99) -> PENDING APPROVAL" in output
    assert "Stopped because: pending approval" in output
    for field in ["run_id:", "timestamp:", "thought:", "action:", "action_input:", "observation:", "tokens:"]:
        assert field in output


def test_main_prints_the_final_answer(monkeypatch, capsys):
    monkeypatch.setattr(llm, "ask_llm", fake_llm([answer("Nothing to refund here.", "No refund needed.")]))
    monkeypatch.setattr(sys, "argv", ["agent", "Customer 5 says thank you"])
    agent.main()
    output = capsys.readouterr().out
    assert "Step 1: final answer -> No refund needed." in output
    assert "Stopped because: final answer" in output
    assert "Final answer: No refund needed." in output


def test_main_shows_a_clear_message_when_the_ai_fails(monkeypatch, capsys):
    def broken_llm(messages, tools):
        raise RuntimeError("OPENAI_API_KEY is missing.")

    monkeypatch.setattr(llm, "ask_llm", broken_llm)
    monkeypatch.setattr(sys, "argv", ["agent"])
    agent.main()
    assert "Stopped: OPENAI_API_KEY is missing." in capsys.readouterr().out


def test_audit_command_prints_the_last_run(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["audit"])
    audit.main()
    assert "No runs yet" in capsys.readouterr().out
    result, records = run_with(monkeypatch, [GET_ORDER, CHECK_POLICY, REFUND])
    audit.main()
    assert f"Audit trail for {result['run_id']} (3 steps, 300 tokens)" in capsys.readouterr().out
