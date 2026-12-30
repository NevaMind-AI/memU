import pytest

from memu_discord_bot.bot import Cooldown, looks_like_question, should_reply, strip_bot_mention
from memu_discord_bot.config import BotConfig, ConfigError

ENV = {
    "DISCORD_BOT_TOKEN": "t",
    "BOT_CHANNEL_IDS": "123, 456",
    "LLM_API_KEY": "k",
    "LLM_BASE_URL": "https://example.invalid/v1",
}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("How do I install memU?", True),
        ("does memU support cursor", True),
        ("memU 怎么卸载", True),
        ("thanks!", False),
        ("gm", False),
    ],
)
def test_looks_like_question(text, expected):
    assert looks_like_question(text) is expected


def test_should_reply_modes():
    assert should_reply("thanks", mentioned=True, mode="mention")
    assert not should_reply("how?", mentioned=False, mode="mention")
    assert should_reply("hello there", mentioned=False, mode="all")
    assert should_reply("how?", mentioned=False, mode="question")


def test_strip_bot_mention():
    assert strip_bot_mention("<@42> hi <@!42>", 42) == "hi"


def test_cooldown_per_user():
    cd = Cooldown(10)
    assert cd.allow(1, now=0)
    assert not cd.allow(1, now=5)
    assert cd.allow(2, now=5)
    assert cd.allow(1, now=11)


def test_config_from_env():
    cfg = BotConfig.from_env(ENV)
    assert cfg.channel_ids == frozenset({123, 456})
    assert cfg.reply_mode == "question"


def test_config_reports_missing_and_bad_values():
    with pytest.raises(ConfigError, match="DISCORD_BOT_TOKEN"):
        BotConfig.from_env({k: v for k, v in ENV.items() if k != "DISCORD_BOT_TOKEN"})
    with pytest.raises(ConfigError):
        BotConfig.from_env({**ENV, "BOT_CHANNEL_IDS": "abc"})
    with pytest.raises(ConfigError):
        BotConfig.from_env({**ENV, "BOT_REPLY_MODE": "loud"})
    assert (
        BotConfig.from_env({"LLM_API_KEY": "k", "LLM_BASE_URL": "u"}, require_discord=False).channel_ids == frozenset()
    )
