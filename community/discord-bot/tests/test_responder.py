import asyncio

from memu_discord_bot.knowledge import KnowledgeBase, split_markdown
from memu_discord_bot.responder import FALLBACK_REPLY, REPLY_LIMIT, Responder, sanitize_reply

DOC = "# Install\n\nRun `pip install memu-cli`.\n\n# Other\n\nUnrelated."


def make_responder(reply: str, seen: list):
    async def complete(messages):
        seen.append(messages)
        return reply

    return Responder(KnowledgeBase(split_markdown(DOC, "README.md")), complete)


def test_answer_puts_docs_and_question_in_prompt():
    seen: list = []
    out = asyncio.run(make_responder("Use pip.", seen).answer("how to install?"))
    assert out == "Use pip."
    system, user = seen[0]
    assert system["role"] == "system"
    assert "pip install memu-cli" in user["content"]
    assert "how to install?" in user["content"]


def test_sanitize_blocks_mass_mentions_and_truncates():
    assert "@everyone" not in sanitize_reply("hi @everyone and @here")
    assert len(sanitize_reply("x" * 5000)) <= REPLY_LIMIT
    assert sanitize_reply("   ") == FALLBACK_REPLY
