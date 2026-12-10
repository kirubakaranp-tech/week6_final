import pytest

from refund_agent import agent, audit, database, tools


@pytest.fixture(autouse=True)
def temp_files(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "AUDIT_FILE", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "refund_agent.db"))
    monkeypatch.setattr(agent, "NOTIFY_FILE", str(tmp_path / "notifications.jsonl"))
    monkeypatch.setattr(tools, "DRAFTS_FILE", str(tmp_path / "email_drafts.jsonl"))
    monkeypatch.setattr(tools, "REFUNDS_FILE", str(tmp_path / "refunds.jsonl"))
    monkeypatch.setattr(tools, "OUTBOX_FILE", str(tmp_path / "outbox.jsonl"))
    monkeypatch.setattr(tools, "LOOKUP_SECONDS", 0)
    monkeypatch.setattr(tools, "FAIL_RATE", 0)
    monkeypatch.setenv("OPENAI_API_KEY", "")
