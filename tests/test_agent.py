import asyncio
import sys

from fakes import CHECK_POLICY, GET_ORDER, NO_IDS_TASK, REFUND, TASK, USER, answer, call, fake_llm, lines_of, run_with
from refund_agent import agent, audit, database, llm, tools
from refund_agent.helpers import read_lines
from refund_agent.registry import tool_schemas


def test_refund_task_stops_at_pending_approval(monkeypatch):
    result, records = run_with(monkeypatch, [REFUND])
    assert result["stop_reason"] == "pending approval"
    assert lines_of(records) == [
        "Step 1: get_order(1042) -> found",
        "Step 2: get_customer(5) -> found",
        "Step 3: check_policy(1042) -> eligible",
        "Step 4: issue_refund(1042, 89.99) -> PENDING APPROVAL",
    ]
    assert read_lines(tools.REFUNDS_FILE) == []


def test_without_ids_the_ai_calls_the_tools_itself(monkeypatch):
    result, records = run_with(monkeypatch, [GET_ORDER, CHECK_POLICY, REFUND], NO_IDS_TASK)
    assert lines_of(records) == [
        "Step 1: get_order(1042) -> found",
        "Step 2: check_policy(1042) -> eligible",
        "Step 3: issue_refund(1042, 89.99) -> PENDING APPROVAL",
    ]


def test_find_ids():
    assert agent.find_ids(TASK) == (1042, 5)
    assert agent.find_ids(NO_IDS_TASK) is None


def test_every_step_has_all_fields_and_emails_are_masked(monkeypatch):
    result, records = run_with(monkeypatch, [REFUND])
    fields = ["run_id", "timestamp", "step", "thought", "action", "action_input", "observation", "tokens"]
    for record in records:
        assert list(record) == fields
    assert [record["tokens"] for record in records] == [0, 0, 0, 100]
    with open(audit.AUDIT_FILE, encoding="utf-8") as file:
        text = file.read()
    assert "priya.raman@example.com" not in text
    assert records[0]["observation"]["order"]["email"] == "p***@example.com"
    assert records[1]["observation"]["customer"]["email"] == "p***@example.com"


def test_step_numbers_start_at_1_for_each_run(monkeypatch):
    run_with(monkeypatch, [REFUND])
    result, records = run_with(monkeypatch, [REFUND])
    assert [record["step"] for record in records] == [1, 2, 3, 4]


def test_mask_hides_emails():
    assert audit.mask("write to priya.raman@example.com today") == "write to p***@example.com today"


def test_each_observation_goes_back_to_the_ai(monkeypatch):
    replies = [GET_ORDER, CHECK_POLICY, REFUND]
    last_messages = []
    given_schemas = []

    def ask(messages, schemas=None):
        last_messages.append(messages[-1])
        given_schemas.append(schemas)
        return replies.pop(0), 100

    monkeypatch.setattr(llm, "ask_llm", ask)
    asyncio.run(agent.run_agent(NO_IDS_TASK, USER))
    assert len(last_messages) == 3
    assert last_messages[0] == {"role": "user", "content": NO_IDS_TASK}
    assert last_messages[1]["role"] == "tool"
    assert last_messages[1]["tool_call_id"] == "call_get_order"
    assert last_messages[1]["content"].startswith('{"status": "found"')
    assert last_messages[2]["content"].startswith('{"status": "eligible"')
    assert given_schemas[0] == tool_schemas()


def test_agent_stops_on_final_answer(monkeypatch):
    replies = [
        call("It is not eligible, so I explain why.", "draft_email",
             {"customer_id": 5, "text": "Sorry, order 1043 is past the 30 day window."}),
        answer("The email draft is saved.", "Order 1043 is not eligible. Email drafted."),
    ]
    result, records = run_with(monkeypatch, replies, "Customer 5 asks for a refund for order 1043")
    assert result["stop_reason"] == "final answer"
    assert result["answer"] == "Order 1043 is not eligible. Email drafted."
    lines = lines_of(records)
    assert lines[2] == "Step 3: check_policy(1043) -> not eligible"
    assert lines[3] == "Step 4: draft_email(5, Sorry, order 1043 is past the 30 day window.) -> draft saved"
    assert lines[4] == "Step 5: final answer -> Order 1043 is not eligible. Email drafted."
    assert records[3]["observation"]["to"] == "p***@example.com"
    assert len(read_lines(tools.DRAFTS_FILE)) == 1


def test_agent_stops_after_8_iterations(monkeypatch):
    replies = [GET_ORDER] * 10
    result, records = run_with(monkeypatch, replies)
    assert result["stop_reason"] == "reached the limit of 8 iterations"
    assert len(records) == 3 + 8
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
    result, records = run_with(monkeypatch, replies, NO_IDS_TASK)
    assert lines_of(records)[:4] == [
        "Step 1: empty_reply() -> error",
        "Step 2: refund_now(1042) -> error",
        "Step 3: get_order(order 1042) -> error",
        "Step 4: get_order(abc) -> error",
    ]
    assert records[1]["observation"]["message"] == "unknown tool refund_now"
    assert records[2]["observation"]["message"] == "action_input must be a JSON object"
    assert result["stop_reason"] == "final answer"


def test_main_prints_the_full_audit_trail(monkeypatch, capsys):
    monkeypatch.setattr(llm, "ask_llm", fake_llm([REFUND]))
    monkeypatch.setattr(sys, "argv", ["agent", TASK])
    agent.main()
    output = capsys.readouterr().out
    assert "Parallel lookups: 0.0 s" in output
    assert "Step 1: get_order(1042) -> found" in output
    assert "Step 2: get_customer(5) -> found" in output
    assert "Step 3: check_policy(1042) -> eligible" in output
    assert "Step 4: issue_refund(1042, 89.99) -> PENDING APPROVAL" in output
    assert "Stopped because: pending approval" in output
    assert "Pending action 1 waits for a human." in output
    for field in ["run_id:", "timestamp:", "thought:", "action:", "action_input:", "observation:", "tokens:"]:
        assert field in output


def test_main_prints_the_final_answer(monkeypatch, capsys):
    monkeypatch.setattr(llm, "ask_llm", fake_llm([answer("Nothing to refund here.", "No refund needed.")]))
    monkeypatch.setattr(sys, "argv", ["agent", "Customer 5 asks if a refund is possible"])
    agent.main()
    output = capsys.readouterr().out
    assert "Step 1: final answer -> No refund needed." in output
    assert "Stopped because: final answer" in output
    assert "Final answer: No refund needed." in output


def test_main_shows_a_clear_message_when_the_ai_fails(monkeypatch, capsys):
    def broken_llm(messages, schemas):
        raise RuntimeError("OPENAI_API_KEY is missing.")

    monkeypatch.setattr(llm, "ask_llm", broken_llm)
    monkeypatch.setattr(sys, "argv", ["agent"])
    agent.main()
    assert "Stopped: OPENAI_API_KEY is missing." in capsys.readouterr().out


def test_audit_command_prints_the_last_run(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["audit"])
    audit.main()
    assert "No runs yet" in capsys.readouterr().out
    result, records = run_with(monkeypatch, [REFUND])
    audit.main()
    assert f"Audit trail for {result['run_id']} (4 steps, 100 tokens)" in capsys.readouterr().out


def test_order_status_agent_only_gets_read_tools(monkeypatch):
    seen = []
    replies = [call("Read the order.", "get_order", {"order_id": 1046}), answer("", "Order 1046 is in transit.")]

    def ask(messages, schemas=None):
        seen.append([schema["function"]["name"] for schema in schemas])
        return replies.pop(0), 100

    monkeypatch.setattr(llm, "ask_llm", ask)
    result = asyncio.run(agent.run_agent("Where is order 1046?", USER, "order_status"))
    assert seen[0] == ["get_order", "get_customer"]
    assert result["answer"] == "Order 1046 is in transit."
    assert lines_of(audit.get_audit(result["run_id"]))[0] == "Step 1: get_order(1046) -> found"


def test_specialists_cannot_use_the_tools_of_other_agents(monkeypatch):
    refund_call = call("Refund it.", "issue_refund", {"order_id": 1046, "amount": 19.99})
    monkeypatch.setattr(llm, "ask_llm", fake_llm([refund_call, answer("", "I can only check orders.")]))
    result = asyncio.run(agent.run_agent("Where is order 1046?", USER, "order_status"))
    first = audit.get_audit(result["run_id"])[0]
    assert first["observation"]["message"] == "issue_refund is not a tool of this agent"
    assert database.list_actions("pending") == []
    assert result["status"] == "completed"


def test_general_info_agent_gets_the_store_facts_and_no_tools(monkeypatch):
    seen = []

    def ask(messages, schemas=None):
        seen.append((messages[-1]["content"], schemas))
        return answer("", "Support is open Monday to Saturday, 9 AM to 6 PM."), 100

    monkeypatch.setattr(llm, "ask_llm", ask)
    result = asyncio.run(agent.run_agent("What are your support hours?", USER, "general_info"))
    assert seen[0][0].startswith("Store facts: ")
    assert not seen[0][1]
    assert result["answer"] == "Support is open Monday to Saturday, 9 AM to 6 PM."
