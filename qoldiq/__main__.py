"""Command line: python -m qoldiq {takliflar|ask|bot|mcp}"""
from __future__ import annotations

import argparse
import asyncio
import html
import logging
import re
import sys

from . import engine, fmt
from .config import Settings
from .engine import Params
from .sources import make_source
from .tools import Toolbox


def _plain(text: str) -> str:
    """Telegram HTML -> terminal text."""
    return html.unescape(re.sub(r"</?(?:b|s|i|code|a)(?:\s[^>]*)?>", "", text))


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m qoldiq")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("takliflar", help="print today's transfer proposals")
    ask = sub.add_parser("ask", help="ask the agent one question (needs OPENROUTER_API_KEY)")
    ask.add_argument("question")
    sub.add_parser("bot", help="run the Telegram bot")
    sub.add_parser("mcp", help="run the MCP server on stdio")
    args = parser.parse_args()

    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per HTTP request is noise; errors still show
    settings = Settings.load()

    if args.cmd == "takliflar":
        snap = make_source(settings).snapshot()
        routes = engine.propose(snap, Params())
        print(_plain(fmt.run_header(routes, snap.taken_at.strftime("%d.%m.%Y %H:%M"))))
        for route in routes:
            print("\n" + _plain(fmt.route_text(route, snap.window_long)))
    elif args.cmd == "ask":
        from .agent import Agent

        toolbox = Toolbox(make_source(settings).snapshot, Params(), settings.snapshot_ttl_s)
        agent = Agent(toolbox, settings.model, settings.fallback_model, settings.effort, settings.openrouter_api_key)
        reply = asyncio.run(agent.answer(0, args.question))
        print(reply.text)
        error = f"; error: {reply.error}" if reply.error else ""
        print(f"\n[model: {reply.model or '-'}; tools: {', '.join(reply.tools_used) or '-'}; "
              f"tokens in/out: {reply.input_tokens}/{reply.output_tokens}; {reply.latency_ms} ms{error}]",
              file=sys.stderr)
    elif args.cmd == "bot":
        from .bot import run_bot

        try:
            asyncio.run(run_bot(settings))
        except KeyboardInterrupt:  # Ctrl+C: a normal way to stop the bot, not an error
            print("Bot to'xtatildi.")
    elif args.cmd == "mcp":
        from .mcp_server import main as mcp_main

        logging.getLogger().handlers.clear()  # stdout belongs to the MCP protocol
        mcp_main()


if __name__ == "__main__":
    main()
