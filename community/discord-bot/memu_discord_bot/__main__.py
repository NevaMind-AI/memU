"""Entry point.

python -m memu_discord_bot                 # run the Discord bot
python -m memu_discord_bot --ask "..."     # answer one question in the terminal (no Discord needed)
"""

from __future__ import annotations

import argparse
import asyncio
import logging

from .config import REPO_ROOT, BotConfig
from .knowledge import KnowledgeBase
from .responder import Responder, openai_complete


def main() -> None:
    parser = argparse.ArgumentParser(prog="memu_discord_bot")
    parser.add_argument("--ask", help="answer a single question and exit (no Discord connection)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    config = BotConfig.from_env(require_discord=args.ask is None)
    kb = KnowledgeBase.from_paths(config.docs_paths)
    logging.getLogger("memu_discord_bot").info("loaded %d doc sections, model=%s", len(kb.chunks), config.llm_model)
    responder = Responder(
        kb,
        openai_complete(config.llm_api_key, config.llm_base_url, config.llm_model),
        max_context_chars=config.max_context_chars,
        repo_root=REPO_ROOT,
    )

    if args.ask is not None:
        print(asyncio.run(responder.answer(args.ask)))
        return

    from .bot import CommunityBot

    CommunityBot(config, responder).run(config.discord_token, log_handler=None)


if __name__ == "__main__":
    main()
