import os

from dotenv import load_dotenv
from openai import APIError, AuthenticationError, OpenAI

load_dotenv(override=True)
MODEL = os.getenv("OPENAI_MODEL", "openai/gpt-oss-120b")


def ask_llm(messages, tools=None):
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY is missing. Copy .env.example to .env and add your Groq API key.")
    options = {"model": MODEL, "temperature": 0, "messages": messages}
    if tools:
        options["tools"] = tools
    try:
        response = OpenAI(max_retries=5).chat.completions.create(**options)
    except AuthenticationError:
        raise RuntimeError("the API key in .env is not valid. A Groq key starts with gsk_.")
    except APIError as error:
        raise RuntimeError(f"the AI call failed: {error}")
    message = response.choices[0].message
    reply = {
        "thought": getattr(message, "reasoning", None) or message.content or "",
        "text": message.content or "",
        "tool_call": None,
    }
    if message.tool_calls:
        call = message.tool_calls[0]
        reply["tool_call"] = {
            "id": call.id,
            "type": "function",
            "function": {"name": call.function.name, "arguments": call.function.arguments},
        }
    tokens = response.usage.total_tokens if response.usage else 0
    return reply, tokens
