"""Discord wiring: decides which messages to answer and posts the reply."""

from __future__ import annotations

import logging
import re
import time

import discord

from .config import BotConfig
from .responder import FALLBACK_REPLY, Responder

log = logging.getLogger("memu_discord_bot")

_QUESTION_START = re.compile(
    r"^(how|what|why|where|when|which|who|can|could|does|do|is|are|should|will|would|has|have|any(one|body)?)\b",
    re.IGNORECASE,
)
FULLWIDTH_QUESTION_MARK = chr(0xFF1F)
_QUESTION_ZH = ("怎么", "如何", "为什么", "为啥", "能不能", "可以吗", "是否", "吗", "呢", "请问")


def looks_like_question(text: str) -> bool:
    text = text.strip()
    if len(text) < 4:
        return False
    if "?" in text or FULLWIDTH_QUESTION_MARK in text:
        return True
    if _QUESTION_START.match(text):
        return True
    return any(word in text for word in _QUESTION_ZH)


def should_reply(text: str, *, mentioned: bool, mode: str) -> bool:
    if mentioned:
        return True
    if mode == "all":
        return bool(text.strip())
    if mode == "question":
        return looks_like_question(text)
    return False


def strip_bot_mention(text: str, bot_id: int) -> str:
    return re.sub(rf"<@!?{bot_id}>", "", text).strip()


class Cooldown:
    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self._last: dict[int, float] = {}

    def allow(self, user_id: int, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        last = self._last.get(user_id)
        if last is not None and now - last < self.seconds:
            return False
        self._last[user_id] = now
        return True


class CommunityBot(discord.Client):
    def __init__(self, config: BotConfig, responder: Responder) -> None:
        intents = discord.Intents.default()
        intents.message_content = True  # also enable "Message Content Intent" in the developer portal
        super().__init__(intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self.config = config
        self.responder = responder
        self.cooldown = Cooldown(config.cooldown_seconds)

    async def on_ready(self) -> None:
        log.info("logged in as %s, listening in channels %s", self.user, sorted(self.config.channel_ids))

    def _in_scope(self, channel: object) -> bool:
        ids = {getattr(channel, "id", None), getattr(channel, "parent_id", None)}
        return bool(ids & self.config.channel_ids)

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or self.user is None or not self._in_scope(message.channel):
            return
        mentioned = self.user in message.mentions
        question = strip_bot_mention(message.content, self.user.id)
        if not question or not should_reply(question, mentioned=mentioned, mode=self.config.reply_mode):
            return
        if not self.cooldown.allow(message.author.id):
            log.info("cooldown: skip message %s from %s", message.id, message.author.id)
            return

        async with message.channel.typing():
            try:
                reply = await self.responder.answer(question)
            except Exception:
                log.exception("failed to answer message %s", message.id)
                reply = FALLBACK_REPLY
        await message.reply(reply, mention_author=False)
        log.info("answered message %s in channel %s", message.id, message.channel.id)
