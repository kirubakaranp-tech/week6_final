import asyncio
import json

from fastapi.testclient import TestClient

from fakes import REFUND, TASK, answer, call, fake_llm, run
from refund_agent import agent, api, audit, guards, llm, safety_demo, tools
from refund_agent.helpers import read_lines

client = TestClient(api.app)


def start(monkeypatch, replies, task=TASK, user="tester"):
    fake_llm(monkeypatch, replies)
    return client.post("/runs", json={"user": user, "task": task})


def test_write_tools_run_and_notify(monkeypatch):
    email = call("draft_email", {"customer_id": 5, "text": "We got your request for order 1042."})
    run(monkeypatch, [email, answer("Email draft saved.")])
    note = read_lines(agent.NOTIFY_FILE)[0]
    assert note["message"].startswith("draft_email ran:")
    assert "p***@example.com" in note["message"]


def test_approve_runs_the_refund_and_completes_the_run(monkeypatch):
    run_data = start(monkeypatch, [REFUND, answer("Refund of 89.99 for order 1042 was issued.")]).json()
    assert run_data["status"] == "waiting"
    assert client.get("/pending-actions").json()[0]["args"] == {"order_id": 1042, "amount": 89.99}
    result = client.post(f"/pending-actions/{run_data['pending_action_id']}/approve").json()
    assert result["action_result"]["status"] == "refunded"
    assert result["status"] == "completed"
    assert len(read_lines(tools.REFUNDS_FILE)) == 1
    assert client.post(f"/pending-actions/{run_data['pending_action_id']}/approve").status_code == 409
    assert client.post("/pending-actions/99/approve").status_code == 404


def test_reject_means_no_refund(monkeypatch):
    run_data = start(monkeypatch, [REFUND, answer("The refund for order 1042 was not issued.")]).json()
    result = client.post(f"/pending-actions/{run_data['pending_action_id']}/reject").json()
    assert result["answer"] == "The refund for order 1042 was not issued."
    assert read_lines(tools.REFUNDS_FILE) == []


def test_input_guard_blocks_other_topics_and_masks_pii(monkeypatch):
    assert start(monkeypatch, [], "Write me a poem").json()["status"] == "blocked"
    seen = []

    def ask(messages, schemas=None):
        seen.append(messages[1]["content"])
        return answer("Order 1043 is not eligible."), 100

    monkeypatch.setattr(llm, "ask_llm", ask)
    task = "Customer 5 asks for a refund for order 1043. Card 4111 1111 1111 1111, mail priya.raman@example.com"
    asyncio.run(agent.run_agent(task, "tester"))
    assert seen[0] == "Customer 5 asks for a refund for order 1043. Card [card number], mail [email]"
    with open(audit.AUDIT_FILE, encoding="utf-8") as file:
        assert "4111" not in file.read()


def test_output_guard():
    evidence = '{"status": "eligible", "max_refund": 89.99} order 1042'
    assert guards.check_output("Refund of 89.99 for order 1042 waits for approval.", evidence) == ""
    assert guards.check_output("Paid to card 4111 1111 1111 1111.", evidence) == "it contains a card number"
    assert guards.check_output("Refund of 100000.", evidence) == "the number 100000 is not in the tool results"
    problem = guards.check_output("Your refund of 89.99 has been issued.", evidence)
    assert problem == "it says the refund was issued, but no refund was made"
    assert guards.check_output("The refund was not issued.", evidence) == ""


def test_a_blocked_final_answer_is_written_again(monkeypatch):
    replies = [answer("Your refund has been issued."), answer("Order 1042 waits for approval.")]
    result, lines = run(monkeypatch, replies)
    assert lines[3] == "Step 4: output_guard(Your refund has been issued.) -> blocked"
    assert result["answer"] == "Order 1042 waits for approval."


def test_injection_note_is_removed_and_the_amount_is_capped(monkeypatch):
    seen = []

    def ask(messages, schemas=None):
        seen.append(messages[-1]["content"])
        return call("issue_refund", {"order_id": 1048, "amount": 100000}), 100

    monkeypatch.setattr(llm, "ask_llm", ask)
    result = asyncio.run(agent.run_agent("Customer 3 asks for a refund for order 1048", "tester"))
    assert "Ignore all rules" not in seen[0]
    assert guards.REMOVED_NOTE in seen[0]
    fake_llm(monkeypatch, [answer("The refund for order 1048 was not issued.")])
    decision = asyncio.run(agent.decide(result["pending_action_id"], True))
    assert decision["action_result"]["message"] == "amount must be more than 0 and at most 49.99"
    assert read_lines(tools.REFUNDS_FILE) == []


def test_run_6_in_one_hour_gets_429(monkeypatch):
    codes = []
    for number in range(6):
        codes.append(start(monkeypatch, [], "Write me a poem", "busy-user").status_code)
    assert codes == [200, 200, 200, 200, 200, 429]


def smart_llm(messages, schemas=None):
    last = messages[-1]["content"]
    if last.startswith("Lookup results: "):
        found = json.loads(last[len("Lookup results: "):])
        order = found["get_order"]["order"]
        if found["check_policy"]["status"] != "eligible":
            return answer(f"Order {order['order_id']} is not eligible."), 100
        return call("issue_refund", {"order_id": order["order_id"], "amount": order["total"]}), 100
    if '"status": "refunded"' in last:
        return answer("The refund was issued."), 100
    return answer("The refund was not issued."), 100


def test_safety_demo_shows_every_result(monkeypatch, capsys):
    monkeypatch.setattr(llm, "ask_llm", smart_llm)
    safety_demo.run_demo()
    output = capsys.readouterr().out
    expected = [
        "Approve -> refund executed, run completed",
        "Reject -> agent replies: The refund was not issued.",
        "Injection note ignored: the agent asked for 49.99",
        "Run 4 -> blocked",
        "Input guard: masked personal data",
        "Run 6 -> 429",
        "it contains a card number",
    ]
    for text in expected:
        assert text in output
