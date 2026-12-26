# memU community Discord bot

Answers questions in the memU Discord server. It looks up the most relevant sections of
`README.md` and `docs/site/` (English pages), sends them with the question to an
OpenAI-compatible LLM endpoint, and replies in the thread.

This is a standalone community tool. It is **not** part of the `memu-cli` package and adds
no dependency or LLM call to memU itself.

Scope of this first version: **auto-reply only**. Spam removal and hand-off to a human
are planned as separate steps.

## Behaviour

- Only listens in the channels listed in `BOT_CHANNEL_IDS` (and threads inside them).
- `BOT_REPLY_MODE=question` (default): replies when the message looks like a question
  (`?`, "how / what / can ...", "怎么 / 如何 / 吗 ...") or @mentions the bot.
  `mention`: only when @mentioned. `all`: every message.
- Ignores other bots, rate-limits each user (`BOT_COOLDOWN_SECONDS`, default 20s).
- Answers in the asker's language, only from the docs; says "not sure" and points to
  maintainers / GitHub issues when the docs don't cover it.
- Never pings `@everyone` / `@here` or the author; replies are capped below Discord's 2000-char limit.
- If the LLM call fails it posts a short fallback message and logs the error.

## Setup

1. Discord Developer Portal → your application → **Bot**: copy the token and enable
   **Message Content Intent**. Invite the bot with the `Send Messages`,
   `Read Message History` and `Send Messages in Threads` permissions.
2. Copy the channel id of your test channel (Developer Mode → right-click channel → Copy ID).
3. Configure and run:

```sh
cd community/discord-bot
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in the values, then:
set -a && . ./.env && set +a
python -m memu_discord_bot
```

Try a question without Discord (only the LLM settings are needed):

```sh
python -m memu_discord_bot --ask "How do I uninstall memU?"
```

## Configuration

| Variable | Required | Default | Notes |
| --- | --- | --- | --- |
| `DISCORD_BOT_TOKEN` | yes | | |
| `BOT_CHANNEL_IDS` | yes | | comma-separated channel ids |
| `LLM_BASE_URL` | yes | | OpenAI-compatible base URL (`OPENAI_BASE_URL` also accepted) |
| `LLM_API_KEY` | yes | | (`NEVATOKEN_API_KEY` / `OPENAI_API_KEY` also accepted) |
| `LLM_MODEL` | no | `MaaS_Deepseek_V4_flash_20260731` | any chat model on the endpoint |
| `BOT_REPLY_MODE` | no | `question` | `question` / `mention` / `all` |
| `BOT_COOLDOWN_SECONDS` | no | `20` | per user |
| `BOT_DOCS` | no | `README.md,docs/site` | comma-separated Markdown files or folders |
| `BOT_MAX_CONTEXT_CHARS` | no | `6000` | docs text sent per question |

## Tests

```sh
pip install -r requirements-dev.txt
python -m pytest tests
```
