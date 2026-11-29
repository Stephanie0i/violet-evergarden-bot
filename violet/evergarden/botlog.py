"""The plain bot log: what Violet did and what went wrong, in the log channel (LOG_CHANNEL_ID).

Moderation actions go to the staff log (evergarden/modlog.py). This channel is for the ordinary, technical side:
failed replies, unreadable answers, /explain misses, startup, and unexpected errors. It is built so a problem can never
spam the channel or break the thing that was being logged:
  * identical entries inside 30 seconds are dropped,
  * at most 12 entries per minute are sent (one notice says when entries were skipped),
  * unexpected ERROR records are batched and sent every few seconds,
  * every failure to write here is swallowed (it is only noted on the console).
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import TYPE_CHECKING

import discord

from ..utils import truncate

if TYPE_CHECKING:
    from ..bot import VioletBot

log = logging.getLogger("violet.botlog")

DUPLICATE_WINDOW = 30.0
MAX_PER_MINUTE = 12
FLUSH_SECONDS = 8.0

# which kind of failure is worth an alarm colour
_KIND_COLOR = {"unavailable": "danger", "auth": "danger", "not_configured": "danger", "rate_limited": "warning",
               "bad": "warning", "unexpected": "danger"}
_KIND_LABEL = {
    "unavailable": "No language service answered",
    "auth": "A language service rejected its key",
    "not_configured": "No language service is configured",
    "rate_limited": "Language services are rate limited",
    "bad": "An answer could not be read",
    "unexpected": "Unexpected failure",
}


class _ErrorForwarder(logging.Handler):
    """Hands ERROR records from the bot's own loggers to BotLog, from any thread, without blocking."""

    def __init__(self, botlog: "BotLog") -> None:
        super().__init__(level=logging.ERROR)
        self.botlog = botlog

    def emit(self, record: logging.LogRecord) -> None:
        if not record.name.startswith("violet") or record.name.startswith("violet.botlog"):
            return  # never forward our own problems (that would loop) or other libraries' chatter
        try:
            text = record.getMessage()
            if record.exc_info and record.exc_info[1] is not None:
                exc = record.exc_info[1]
                text += f"\n{type(exc).__name__}: {exc}"
            self.botlog.queue_error(record.name, text)
        except Exception:
            pass


class BotLog:
    def __init__(self, bot: "VioletBot") -> None:
        self.bot = bot
        self._recent: dict[str, float] = {}
        self._stamps: deque[float] = deque()
        self._skipped = 0
        self._pending: list[tuple[str, str]] = []
        self._task: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._handler: _ErrorForwarder | None = None

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        """Begin forwarding unexpected ERROR records. Called once from setup_hook."""
        self._loop = asyncio.get_running_loop()
        self._handler = _ErrorForwarder(self)
        logging.getLogger("violet").addHandler(self._handler)
        self._task = self._loop.create_task(self._flush_loop())

    def stop(self) -> None:
        if self._handler is not None:
            logging.getLogger("violet").removeHandler(self._handler)
            self._handler = None
        if self._task is not None:
            self._task.cancel()
            self._task = None

    # ------------------------------------------------------------------ public events
    async def startup(self, *, guilds: int, providers: int) -> None:
        await self.send("success", "✅ Violet is online",
                        f"Connected to **{guilds}** server(s). **{providers}** language service(s) configured.", key="startup")

    async def failed_reply(self, *, kind: str, detail: str, provider: str | None, guild: str, channel: str,
                           member: str, member_id: int, message: str) -> None:
        """A member asked something and Violet could not answer. Includes a short excerpt so the cause can be understood."""
        label = _KIND_LABEL.get(kind, "Reply failed")
        fields = {
            "Where": truncate(f"{guild or 'DM'} • #{channel}" if channel else guild or "DM", 200),
            "Member": f"{truncate(member, 60)} (`{member_id}`)",
            "Type": f"`{kind}`",
        }
        if provider:
            fields["Last service"] = truncate(provider, 80)
        body = f"**What they wrote**\n> {truncate((message or '(no text)').replace(chr(10), ' '), 220)}"
        if detail:
            body += f"\n\n**Technical detail**\n```{truncate(detail, 700)}```"
        await self.send(_KIND_COLOR.get(kind, "warning"), f"⚠️ {label}", body, fields=fields, key=f"fail:{kind}:{member_id}")

    async def explain_miss(self, *, subject: str, category: str, member: str, member_id: int) -> None:
        await self.send("info", "🔎 /explain found nothing",
                        f"**Subject**  {truncate(subject, 120)}\n**Category**  {category}\n**Member**  {truncate(member, 60)} (`{member_id}`)",
                        key=f"explain:{subject.casefold()[:60]}")

    async def event(self, kind: str, title: str, description: str = "", *, key: str | None = None) -> None:
        await self.send(kind, title, description, key=key)

    # ------------------------------------------------------------------ errors from the logging system
    def queue_error(self, logger_name: str, text: str) -> None:
        if self._loop is None or self._loop.is_closed():
            return
        self._loop.call_soon_threadsafe(self._pending.append, (logger_name, text))

    async def _flush_loop(self) -> None:
        while True:
            await asyncio.sleep(FLUSH_SECONDS)
            if not self._pending:
                continue
            batch, self._pending = self._pending[:], []
            seen: dict[str, int] = {}
            for name, text in batch:
                key = f"{name}|{text[:160]}"
                seen[key] = seen.get(key, 0) + 1
            lines = []
            for key, count in list(seen.items())[:5]:
                name, _, text = key.partition("|")
                lines.append(f"[{name}]{f' ×{count}' if count > 1 else ''} {truncate(text, 600)}")
            extra = f"\n…and {len(seen) - 5} more kinds of error." if len(seen) > 5 else ""
            await self.send("danger", "🚨 Unexpected errors", f"```\n{truncate(chr(10).join(lines), 3300)}\n```{extra}", key=None)

    # ------------------------------------------------------------------ the one place that writes
    async def send(self, kind: str, title: str, description: str = "", *, fields: dict[str, str] | None = None, key: str | None = None) -> None:
        channel_id = getattr(self.bot.settings, "log_channel_id", None)
        if not channel_id:
            return
        now = time.monotonic()
        if key is not None:
            if now - self._recent.get(key, -1e9) < DUPLICATE_WINDOW:
                return
            self._recent[key] = now
            if len(self._recent) > 300:
                self._recent = {k: t for k, t in self._recent.items() if now - t < DUPLICATE_WINDOW}
        while self._stamps and now - self._stamps[0] > 60:
            self._stamps.popleft()
        if len(self._stamps) >= MAX_PER_MINUTE:
            self._skipped += 1
            return
        self._stamps.append(now)
        try:
            channel = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
            if not hasattr(channel, "send"):
                log.warning("Log channel %s is not a text channel.", channel_id)
                return
            desc = description
            if self._skipped:
                desc += f"\n\n-# {self._skipped} entries were skipped to avoid flooding this channel."
                self._skipped = 0
            embed = self.bot.theme.embed(kind, title=truncate(title, 250), description=truncate(desc, 3900))
            for name, value in (fields or {}).items():
                embed.add_field(name=truncate(name, 250), value=truncate(str(value), 1000), inline=True)
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.warning("Could not write to the log channel %s (is it visible to me?)", channel_id, exc_info=True)
        except Exception:
            log.warning("Bot log failed", exc_info=True)
