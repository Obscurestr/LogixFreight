"""Interactive CLI: `python -m agent.cli [--role operator]`. Needs the mock APIs running (make run-mocks)."""

from __future__ import annotations

import argparse
import asyncio

from agent.config import get_settings
from agent.observability import configure_logging
from agent.service import build_agent
from agent.tools.registry import Role


async def repl(role: Role) -> None:
    settings = get_settings()
    configure_logging("WARNING")
    agent = build_agent(settings)
    conversation_id: str | None = None
    print(f"Logix Freight operations assistant (role: {role}). Type 'exit' to quit.\n")
    try:
        while True:
            try:
                message = (await asyncio.to_thread(input, "you> ")).strip()
            except EOFError:
                break
            if message.lower() in {"exit", "quit"}:
                break
            if not message:
                continue
            result = await agent.run(message, conversation_id, role=role)
            conversation_id = result.conversation_id
            print(f"\nagent> {result.answer}\n")
            if result.tool_calls:
                calls = ", ".join(f"{c['name']}({'ok' if c['ok'] else 'error'})" for c in result.tool_calls)
                print(f"  [tools: {calls}]\n")
            if result.pending_confirmation:
                print("  [pending confirmation - reply 'yes' to confirm or anything else to cancel]\n")
    finally:
        await agent.api.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=["viewer", "operator"], default="viewer")
    args = parser.parse_args()
    role: Role = "operator" if args.role == "operator" else "viewer"
    asyncio.run(repl(role))


if __name__ == "__main__":
    main()
