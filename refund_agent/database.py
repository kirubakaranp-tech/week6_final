import json
import os
import sqlite3
from datetime import datetime, timedelta

from refund_agent.helpers import now

DB_FILE = "results/refund_agent.db"
TABLES = """
CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, user TEXT, task TEXT, status TEXT, answer TEXT,
    messages TEXT, started TEXT);
CREATE TABLE IF NOT EXISTS pending_actions (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, tool TEXT,
    args TEXT, tool_call_id TEXT, status TEXT, created TEXT);
"""


def connect():
    os.makedirs(os.path.dirname(DB_FILE), exist_ok=True)
    connection = sqlite3.connect(DB_FILE)
    connection.row_factory = sqlite3.Row
    connection.executescript(TABLES)
    return connection


def write(sql, values):
    connection = connect()
    cursor = connection.execute(sql, values)
    connection.commit()
    connection.close()
    return cursor


def read(sql, values):
    connection = connect()
    rows = [dict(row) for row in connection.execute(sql, values).fetchall()]
    connection.close()
    for row in rows:
        if "args" in row:
            row["args"] = json.loads(row["args"])
    return rows


def start_run(run_id, user, task):
    sql = "INSERT INTO runs (run_id, user, task, status, started) VALUES (?, ?, ?, 'running', ?)"
    write(sql, (run_id, user, task, now()))


def save_run(run_id, status, answer, messages):
    sql = "UPDATE runs SET status = ?, answer = ?, messages = ? WHERE run_id = ?"
    write(sql, (status, answer, json.dumps(messages), run_id))


def get_messages(run_id):
    rows = read("SELECT messages FROM runs WHERE run_id = ?", (run_id,))
    return json.loads(rows[0]["messages"])


def count_recent_runs(user):
    since = (datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds")
    return len(read("SELECT run_id FROM runs WHERE user = ? AND started >= ?", (user, since)))


def add_action(run_id, tool, args, tool_call_id):
    sql = "INSERT INTO pending_actions (run_id, tool, args, tool_call_id, status, created) VALUES (?, ?, ?, ?, ?, ?)"
    return write(sql, (run_id, tool, json.dumps(args), tool_call_id, "pending", now())).lastrowid


def get_action(action_id):
    rows = read("SELECT * FROM pending_actions WHERE id = ?", (action_id,))
    if not rows:
        return None
    return rows[0]


def pending_actions():
    return read("SELECT * FROM pending_actions WHERE status = 'pending' ORDER BY id", ())


def decide_action(action_id, status):
    sql = "UPDATE pending_actions SET status = ? WHERE id = ? AND status = 'pending'"
    return write(sql, (status, action_id)).rowcount == 1
