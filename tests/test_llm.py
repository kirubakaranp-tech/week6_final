from types import SimpleNamespace

import pytest
from openai.types.chat import ChatCompletion

from refund_agent import llm

TOOL_CALL = {"id": "fc_1", "type": "function", "function": {"name": "get_order", "arguments": '{"order_id": 1042}'}}


def use_fake_groq(monkeypatch, message):
    response = ChatCompletion.model_validate({
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 1765000000,
        "model": "openai/gpt-oss-120b",
        "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
        "usage": {"prompt_tokens": 400, "completion_tokens": 50, "total_tokens": 450},
    })
    requests = []

    def create(**kwargs):
        requests.append(kwargs)
        return response

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(llm, "OpenAI", lambda max_retries: client)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    return requests


def test_a_tool_call_is_read(monkeypatch):
    message = {"role": "assistant", "content": None, "reasoning": "I need the order first.", "tool_calls": [TOOL_CALL]}
    requests = use_fake_groq(monkeypatch, message)
    reply, tokens = llm.ask_llm([{"role": "user", "content": "hi"}], ["tool schemas"])
    assert reply == {"thought": "I need the order first.", "text": "", "tool_call": TOOL_CALL}
    assert tokens == 450
    assert requests[0]["tools"] == ["tool schemas"]


def test_a_final_answer_is_read(monkeypatch):
    use_fake_groq(monkeypatch, {"role": "assistant", "content": "Order 1043 is not eligible."})
    reply, tokens = llm.ask_llm([{"role": "user", "content": "hi"}], [])
    assert reply == {"thought": "Order 1043 is not eligible.", "text": "Order 1043 is not eligible.", "tool_call": None}


def test_missing_key_gives_a_clear_error():
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY is missing"):
        llm.ask_llm([{"role": "user", "content": "hi"}], [])


def test_tools_are_not_sent_when_there_are_none(monkeypatch):
    requests = use_fake_groq(monkeypatch, {"role": "assistant", "content": "refund"})
    reply, tokens = llm.ask_llm([{"role": "user", "content": "Which agent?"}])
    assert reply["text"] == "refund"
    assert "tools" not in requests[0]
