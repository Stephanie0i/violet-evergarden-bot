"""Warnings, timeouts, kicks and bans.

The safety rules (who may act on whom) are plain functions, so they are unit-tested. `Moderation` does the Discord calls.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import discord

from ..store import JsonStore
from ..utils import truncate
from .ui import format_span

if TYPE_CHECKING:
    from ..bot import VioletBot

log = logging.getLogger("violet.moderation")


# ============================================================================ pure rules
def guard_error(*, owner_id: int, moderator_id: int, moderator_top: int, target_id: int, target_top: int | None, bot_id: int, needs_member: bool) -> str | None:
    """Why this moderator may not act on this target (None = allowed). `target_top` is None when not in the server."""
    if target_id == moderator_id:
        return "You can't moderate yourself."
    if target_id == bot_id:
        return "I can't moderate myself."
    if target_id == owner_id:
        return "The server owner can't be moderated."
    if target_top is None:
        return "That user is not in the server." if needs_member else None
    if moderator_id != owner_id and target_top >= moderator_top:
        return "That member has the same or a higher role than you."
    return None


def bot_limit_error(action: str, *, bot_has_permission: bool, bot_top: int, target_top: int | None, target_is_owner: bool) -> str | None:
    """Why *I* can't do this (my role is too low, or I lack the permission)."""
    perm = {"timeout": "Moderate Members", "kick": "Kick Members", "ban": "Ban Members"}[action]
    verb = {"timeout": "time out", "kick": "kick", "ban": "ban"}[action]
    if target_is_owner or not bot_has_permission or (target_top is not None and bot_top <= target_top):
        return f"I can't {verb} that member (my role must be above theirs, with {perm} permission)."
    return None


def escalation_for(count: int, rules: tuple[tuple[int, int], ...]) -> int | None:
    """Timeout seconds to apply when a member has JUST reached `count` warnings. Exact match, so each step fires once."""
    for threshold, seconds in rules:
        if threshold == count:
            return seconds
    return None


@dataclass
class ActionResult:
    ok: bool
    message: str


class WarningStore:
    """data/warnings.json — {userId: [{id, reason, moderatorId, moderatorTag, at(ms)}]} (Evergarden's format)."""

    def __init__(self, store: JsonStore | None = None) -> None:
        self._store = store or JsonStore("warnings.json", dict)
        raw = self._store.read()
        self._db: dict[str, list[dict[str, Any]]] = raw if isinstance(raw, dict) else {}

    def list(self, user_id: int) -> list[dict[str, Any]]:
        return list(self._db.get(str(user_id), []))

    def add(self, user_id: int, reason: str, moderator_id: int, moderator_name: str, *, now_ms: int | None = None) -> int:
        now = int(time.time() * 1000) if now_ms is None else now_ms
        entries = self._db.setdefault(str(user_id), [])
        entries.append({"id": f"{now:x}", "reason": reason, "moderatorId": str(moderator_id), "moderatorTag": moderator_name, "at": now})
        self._store.write(self._db)
        return len(entries)

    def clear(self, user_id: int) -> int:
        count = len(self._db.pop(str(user_id), []))
        self._store.write(self._db)
        return count


# ============================================================================ Discord actions
class Moderation:
    def __init__(self, bot: "VioletBot") -> None:
        self.bot = bot
        self.warnings = WarningStore()

    # ------------------------------------------------------------------ checks
    def check(self, guild: discord.Guild, moderator: discord.Member, target_id: int, target: discord.Member | None, *, needs_member: bool) -> str | None:
        return guard_error(
            owner_id=guild.owner_id or 0,
            moderator_id=moderator.id,
            moderator_top=moderator.top_role.position,
            target_id=target_id,
            target_top=target.top_role.position if target else None,
            bot_id=self.bot.user.id if self.bot.user else 0,
            needs_member=needs_member,
        )

    @staticmethod
    def _bot_error(guild: discord.Guild, action: str, target: discord.Member | None) -> str | None:
        me = guild.me
        perms = me.guild_permissions
        has = {"timeout": perms.moderate_members, "kick": perms.kick_members, "ban": perms.ban_members}[action]
        return bot_limit_error(action, bot_has_permission=has, bot_top=me.top_role.position, target_top=target.top_role.position if target else None, target_is_owner=bool(target and target.id == guild.owner_id))

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _audit(moderator: discord.abc.User, reason: str) -> str:
        return truncate(f"{reason} (by {moderator})", 500)

    async def _dm(self, user: discord.abc.User, guild: discord.Guild, title: str, kind: str, reason: str, extra: str = "") -> bool:
        if not self.bot.settings.server.mod_dm_enabled:
            return False
        theme = self.bot.theme
        try:
            embed = theme.embed(kind, title=title, description=f"{extra}\n\n" * bool(extra) + f"**Reason**\n> {truncate(reason, 900)}{theme.current.signature}")
            embed.set_author(name=guild.name, icon_url=guild.icon.url) if guild.icon else embed.set_author(name=guild.name)
            await user.send(embed=embed)
            return True
        except discord.HTTPException:
            return False  # DMs closed

    async def _log(self, action: str, moderator: discord.abc.User, target: discord.abc.User, reason: str, details: dict[str, str] | None = None) -> None:
        await self.bot.modlog.log(action, moderator=f"<@{moderator.id}>", target=f"<@{target.id}> ({target})", reason=reason, details=details, avatar_url=target.display_avatar.url)

    # ------------------------------------------------------------------ actions
    async def warn(self, guild: discord.Guild, moderator: discord.abc.User, target: discord.abc.User, reason: str) -> ActionResult:
        total = self.warnings.add(target.id, reason, moderator.id, str(moderator))
        dm_ok = await self._dm(target, guild, "⚠️ You received a warning", "warning", reason, f"Total warnings: **{total}**")
        await self._log("MEMBER_WARNED", moderator, target, reason, {"Total warnings": str(total), "DM delivered": "Yes" if dm_ok else "No"})
        message = f"Warned **{target}** — they now have **{total}** warning(s)." + ("" if dm_ok else " (DM could not be delivered)")
        seconds = escalation_for(total, self.bot.settings.server.warn_escalation)
        if seconds:
            message += await self._escalate(guild, target, total, seconds)
        return ActionResult(True, message)

    async def _escalate(self, guild: discord.Guild, target: discord.abc.User, total: int, seconds: int) -> str:
        """The automatic step after enough warnings. Never raises: the warning itself already succeeded."""
        try:
            member = await guild.fetch_member(target.id)
        except discord.HTTPException:
            return ""  # not in the server any more
        me = self.bot.user
        if me is None or self.check(guild, guild.me, target.id, member, needs_member=True):  # type: ignore[arg-type]
            return f"\n⚠️ At **{total}** warnings they would be timed out automatically, but I cannot act on this member."
        if not await self.auto_timeout(guild, member, seconds, f"Reached {total} warnings"):
            return f"\n⚠️ At **{total}** warnings they should be timed out, but Discord refused. Check my role position."
        span = format_span(seconds)
        await self._log("MEMBER_TIMEOUT", me, target, f"Reached {total} warnings (automatic)", {"Duration": span, "Automatic": "Yes"})
        return f"\n⏳ Automatic timeout for **{span}** (reached {total} warnings)."

    async def auto_timeout(self, guild: discord.Guild, member: discord.Member, seconds: int, reason: str) -> bool:
        """A timeout the bot applies by itself (spam, raids, warning steps). Never raises; returns whether it worked."""
        if member.id == guild.owner_id or member.guild_permissions.administrator or self._bot_error(guild, "timeout", member):
            return False
        try:
            await member.timeout(timedelta(seconds=seconds), reason=truncate(f"{reason} (automatic)", 500))
        except discord.HTTPException:
            log.warning("Automatic timeout of %s failed", member, exc_info=True)
            return False
        return True

    async def clear_warnings(self, moderator: discord.abc.User, target: discord.abc.User) -> ActionResult:
        count = self.warnings.clear(target.id)
        await self._log("WARNINGS_CLEARED", moderator, target, f"Cleared {count} warning(s)")
        return ActionResult(True, f"Cleared **{count}** warning(s) for **{target}**.")

    async def timeout(self, guild: discord.Guild, moderator: discord.abc.User, target: discord.Member, seconds: int, reason: str) -> ActionResult:
        if (bad := self._bot_error(guild, "timeout", target)):
            return ActionResult(False, bad)
        span = format_span(seconds)
        dm_ok = await self._dm(target, guild, "⏳ You have been timed out", "warning", reason, f"Duration: **{span}**")
        await target.timeout(timedelta(seconds=seconds), reason=self._audit(moderator, reason))
        await self._log("MEMBER_TIMEOUT", moderator, target, reason, {"Duration": span, "DM delivered": "Yes" if dm_ok else "No"})
        return ActionResult(True, f"Timed out **{target}** for **{span}**.")

    async def untimeout(self, guild: discord.Guild, moderator: discord.abc.User, target: discord.Member) -> ActionResult:
        if self._bot_error(guild, "timeout", target):
            return ActionResult(False, "I can't change that member's timeout.")
        await target.timeout(None, reason=self._audit(moderator, "Timeout removed"))
        await self._log("MEMBER_UNTIMEOUT", moderator, target, "Timeout removed by staff")
        return ActionResult(True, f"Removed the timeout from **{target}**.")

    async def kick(self, guild: discord.Guild, moderator: discord.abc.User, target: discord.Member, reason: str) -> ActionResult:
        if (bad := self._bot_error(guild, "kick", target)):
            return ActionResult(False, bad)
        dm_ok = await self._dm(target, guild, "👢 You were kicked", "danger", reason)  # must DM before the kick
        await target.kick(reason=self._audit(moderator, reason))
        await self._log("MEMBER_KICKED", moderator, target, reason, {"DM delivered": "Yes" if dm_ok else "No"})
        return ActionResult(True, f"Kicked **{target}**.")

    async def ban(self, guild: discord.Guild, moderator: discord.abc.User, target: discord.abc.User, member: discord.Member | None, reason: str, delete_days: int) -> ActionResult:
        if member is not None and (bad := self._bot_error(guild, "ban", member)):
            return ActionResult(False, bad)
        dm_ok = await self._dm(target, guild, "🔨 You were banned", "danger", reason) if member else False
        await guild.ban(discord.Object(id=target.id), reason=self._audit(moderator, reason), delete_message_seconds=delete_days * 86400)
        await self._log("MEMBER_BANNED", moderator, target, reason, {"Messages deleted": f"{delete_days} day(s)", "DM delivered": "Yes" if dm_ok else "No"})
        return ActionResult(True, f"Banned **{target}**.")

    async def unban(self, guild: discord.Guild, moderator: discord.abc.User, user_id: int, reason: str) -> ActionResult:
        try:
            await guild.unban(discord.Object(id=user_id), reason=self._audit(moderator, reason))
        except discord.NotFound:
            return ActionResult(False, "That user is not banned (or the ID is invalid).")
        try:
            user = await self.bot.fetch_user(user_id)
        except discord.HTTPException:
            user = None
        await self.bot.modlog.log(
            "MEMBER_UNBANNED", moderator=f"<@{moderator.id}>", target=f"<@{user_id}> ({user})" if user else str(user_id),
            reason=reason, avatar_url=user.display_avatar.url if user else None,
        )
        return ActionResult(True, f"Unbanned **{user or user_id}**.")
