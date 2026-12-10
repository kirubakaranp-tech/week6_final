import json
import re
import sys

from refund_agent.guards import CARD_PATTERN
from refund_agent.helpers import add_line, now, read_lines

AUDIT_FILE = "results/audit.jsonl"
EMAIL_PATTERN = r"([\w.+-])[\w.+-]*@([\w-]+\.[\w.-]+)"
FIELDS = ["run_id", "timestamp", "thought", "action", "action_input", "observation", "tokens"]


def mask(text):
    text = re.sub(CARD_PATTERN, "[card number]", text)
    return re.sub(EMAIL_PATTERN, r"\1***@\2", text)


def log_step(run_id, thought, action, action_input, observation, tokens):
    record = {
        "run_id": run_id,
        "timestamp": now(),
        "step": len(get_audit(run_id)) + 1,
        "thought": thought,
        "action": action,
        "action_input": action_input,
        "observation": observation,
        "tokens": tokens,
    }
    add_line(AUDIT_FILE, json.loads(mask(json.dumps(record))))


def get_audit(run_id):
    return [record for record in read_lines(AUDIT_FILE) if record["run_id"] == run_id]


def last_run_id():
    records = read_lines(AUDIT_FILE)
    if not records:
        return None
    return records[-1]["run_id"]


def short_line(record):
    if record["action"] == "final_answer":
        return f"Step {record['step']}: final answer -> {record['observation']}"
    args = record["action_input"]
    if isinstance(args, dict):
        args = ", ".join(str(value) for value in args.values())
    return f"Step {record['step']}: {record['action']}({args}) -> {record['observation']['status']}"


def print_audit(run_id):
    records = get_audit(run_id)
    tokens = sum(record["tokens"] for record in records)
    print(f"Audit trail for {run_id} ({len(records)} steps, {tokens} tokens)")
    for record in records:
        print()
        print(short_line(record))
        for field in FIELDS:
            value = record[field]
            if not isinstance(value, str):
                value = json.dumps(value)
            print("  " + (field + ":").ljust(14) + value)


def main():
    run_id = sys.argv[1] if len(sys.argv) > 1 else last_run_id()
    if run_id is None:
        print("No runs yet. Start one with: python -m refund_agent.agent")
        return
    print_audit(run_id)


if __name__ == "__main__":
    main()
