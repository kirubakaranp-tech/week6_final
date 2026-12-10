import json
import os
import sqlite3
from datetime import datetime, timedelta

from refund_agent.helpers import now

DB_FILE = "results/refund_agent.db"
TABLES = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    user TEXT,
    task TEXT,
    status TEXT,
    stop_reason TEXT,
    answer TEXT,
    messages TEXT,
    started TEXT,
    updated TEXT
);
CREATE TABLE IF NOT EXISTS pending_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    tool TEXT,
    args TEXT,
    tool_call_id TEXT,
    status TEXT,
    created TEXT,
    decided TEXT,
    decided_by TEXT,
    result TEXT
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    message TEXT,
    created TEXT
);
"""


def connect():
    os.makedirs(os.path.dirname(DB_FILE), exist_ok=True)
    connection = sqlite3.connect(DB_FILE)
    connection.row_factory = sqlite3.Row
    connection.executescript(TABLES)
    return connection


def execute(sql, values=()):
    connection = connect()
    try:
        cursor = connection.execute(sql, values)
        connection.commit()
        return cursor
    finally:
        connection.close()


def fetch(sql, values=()):
    connection = connect()
    try:
        return [dict(row) for row in connection.execute(sql, values).fetchall()]
    finally:
        connection.close()


def start_run(run_id, user, task):
    sql = "INSERT INTO runs (run_id, user, task, status, started, updated) VALUES (?, ?, ?, 'running', ?, ?)"
    execute(sql, (run_id, user, task, now(), now()))


def save_run(run_id, status, stop_reason, answer, messages):
    sql = "UPDATE runs SET status = ?, stop_reason = ?, answer = ?, messages = ?, updated = ? WHERE run_id = ?"
    execute(sql, (status, stop_reason, answer, json.dumps(messages), now(), run_id))


def get_run(run_id):
    rows = fetch("SELECT * FROM runs WHERE run_id = ?", (run_id,))
    if not rows:
        return None
    run = rows[0]
    run["messages"] = json.loads(run["messages"] or "[]")
    return run


def count_recent_runs(user):
    since = (datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds")
    rows = fetch("SELECT COUNT(*) AS total FROM runs WHERE user = ? AND started >= ?", (user, since))
    return rows[0]["total"]


def add_pending_action(run_id, tool, args, tool_call_id):
    sql = "INSERT INTO pending_actions (run_id, tool, args, tool_call_id, status, created) VALUES (?, ?, ?, ?, ?, ?)"
    cursor = execute(sql, (run_id, tool, json.dumps(args), tool_call_id, "pending", now()))
    return cursor.lastrowid


def read_action(row):
    row["args"] = json.loads(row["args"])
    row["result"] = json.loads(row["result"]) if row["result"] else None
    return row


def get_action(action_id):
    rows = fetch("SELECT * FROM pending_actions WHERE id = ?", (action_id,))
    if not rows:
        return None
    return read_action(rows[0])


def list_actions(status):
    rows = fetch("SELECT * FROM pending_actions WHERE status = ? ORDER BY id", (status,))
    return [read_action(row) for row in rows]


def decide_action(action_id, status, reviewer):
    sql = "UPDATE pending_actions SET status = ?, decided = ?, decided_by = ? WHERE id = ? AND status = 'pending'"
    cursor = execute(sql, (status, now(), reviewer, action_id))
    return cursor.rowcount == 1


def save_action_result(action_id, result):
    execute("UPDATE pending_actions SET result = ? WHERE id = ?", (json.dumps(result), action_id))


def add_notification(run_id, message):
    execute("INSERT INTO notifications (run_id, message, created) VALUES (?, ?, ?)", (run_id, message, now()))


def get_notifications():
    return fetch("SELECT * FROM notifications ORDER BY id")
