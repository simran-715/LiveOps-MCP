import asyncio
import json
import os
import re

from langchain_groq import ChatGroq
from mcp_use import MCPAgent, MCPClient

from src.config import config
from src.output_writer import save_output
from src.prompts import system_prompt
from src.settings import GROQ_HELP, groq_configured, groq_model, load_env


def _build_agent() -> MCPAgent:
    load_env()
    llm = ChatGroq(
        model=groq_model(),
        api_key=os.getenv("GROQ_API_KEY"),
        temperature=0,
    )
    client = MCPClient(config)
    return MCPAgent(
        llm=llm,
        client=client,
        max_steps=10,
        system_prompt=system_prompt,
    )


def _error_payload(query: str, code: str, message: str, raw: str | None = None) -> dict:
    payload = {
        "ok": False,
        "error": {
            "code": code,
            "message": message,
        },
        "user_query": query,
        "servers_used": [],
        "tools_used": [],
        "evidence": {
            "services": [],
            "incidents": [],
            "tickets": [],
            "changes": [],
        },
        "operations_summary": "",
        "possible_change_correlation": "",
        "recommended_next_actions": [],
        "limitations": [message],
    }
    if raw is not None:
        payload["error"]["raw"] = raw[:1000]
    return payload


def parse_agent_output(query: str, result: object) -> dict:
    if isinstance(result, dict):
        data = dict(result)
        data.setdefault("ok", True)
        data.setdefault("user_query", query)
        return data

    text = str(result or "").strip()
    if not text:
        return _error_payload(query, "empty_response", "The model returned an empty response.")

    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    for candidate in (cleaned, _extract_json_object(cleaned)):
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                parsed.setdefault("ok", True)
                parsed.setdefault("user_query", query)
                return parsed
        except json.JSONDecodeError:
            continue

    return _error_payload(
        query,
        "invalid_json",
        "The model did not return valid JSON matching the operations response contract.",
        raw=text,
    )


def _extract_json_object(text: str) -> str | None:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    return text[start : end + 1]


async def ask_operations(query: str) -> dict:
    query = (query or "").strip()
    if not query:
        return _error_payload(query, "empty_query", "Please enter a question.")
    if not groq_configured():
        return _error_payload(query, "missing_groq_key", GROQ_HELP)

    try:
        agent = _build_agent()
        result = await agent.run(query)
    except Exception as exc:
        return _error_payload(query, "agent_error", f"Failed to run operations query: {exc}")

    return parse_agent_output(query, result)


async def main() -> None:
    print("Enterprise Operations Assistant")
    if not groq_configured():
        print(GROQ_HELP)
        return

    while True:
        query = input("\nEnter your query: ").strip()
        if query.lower() in {"exit", "quit"}:
            print("Exiting...")
            break
        if not query:
            print("Please enter a query.")
            continue

        output = await ask_operations(query)
        print("\nOutput:")
        print(json.dumps(output, indent=2))
        if output.get("ok"):
            save_output(output, "sample_run_outputs.json")


if __name__ == "__main__":
    asyncio.run(main())
