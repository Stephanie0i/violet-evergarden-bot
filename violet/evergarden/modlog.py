"""The staff log: one tidy embed per action, in the mod-log channel (MOD_LOG_CHANNEL_ID)."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord

from ..utils import truncate

if TYPE_CHECKING:
    from ..bot import VioletBot

log = logging.getLogger("violet.modlog")

# action -> (emoji, label, color kind)
META: dict[str, tuple[str, str, str]] = {
    "MEMBER_VERIFIED": ("✅", "Member Verified", "success"),
    "MEMBER_REJECTED": ("🚫", "Application Rejected", "danger"),
    "ROLE_APPROVED": ("🎀", "Role Request Approved", "success"),
    "ROLE_REJECTED": ("🚫", "Role Request Rejected", "danger"),
    "MEMBER_WARNED": ("⚠️", "Member Warned", "warning"),
    "WARNINGS_CLEARED": ("🧽", "Warnings Cleared", "info"),
    "MEMBER_TIMEOUT": ("⏳", "Member Timed Out", "warning"),
    "MEMBER_UNTIMEOUT": ("🔓", "Timeout Removed", "info"),
    "MEMBER_KICKED": ("👢", "Member Kicked", "danger"),
    "MEMBER_BANNED": ("🔨", "Member Banned", "danger"),
    "MEMBER_UNBANNED": ("🕊️", "Member Unbanned", "success"),
    "MESSAGES_CLEARED": ("🧹", "Messages Cleared", "info"),
    "AUTOMOD": ("🤖", "Auto-Moderation", "warning"),
    "RAID_ALERT": ("🚨", "Possible Raid", "danger"),
    "BACKUP": ("💾", "Backup Created", "info"),
    "THEME_UPDATED": ("🎨", "Theme Updated", "primary"),
    "VOICE_RECONNECTED": ("🔊", "Voice Reconnected", "info"),
    "SYSTEM_ERROR": ("🚨", "System Error", "danger"),
}


def build_log_embed(theme, action: str, *, moderator: str, target: str, reason: str, details: dict[str, str] | None = None, avatar_url: str | None = None) -> discord.Embed:
    emoji, label, kind = META[action]
    quoted = truncate(reason or "No reason provided", 900).replace("\n", "\n> ")
    embed = theme.embed(kind, title=f"{emoji}  {label}", description=f"**Target**  {target}\n**Staff**  {moderator}\n\n**Reason**\n> {quoted}")
    if avatar_url:
        embed.set_thumbnail(url=avatar_url)
    for key, value in (details or {}).items():
        embed.add_field(name=truncate(str(key), 256), value=truncate(str(value), 1000), inline=True)
    return embed


class ModLog:
    def __init__(self, bot: "VioletBot") -> None:
        self.bot = bot

    async def log(self, action: str, *, moderator: str, target: str, reason: str, details: dict[str, str] | None = None, avatar_url: str | None = None) -> None:
        channel_id = self.bot.settings.mod_log_channel_id
        if not channel_id:
            return
        try:
            channel = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
            if not hasattr(channel, "send"):
                log.warning("Mod-log channel %s is not a text channel.", channel_id)
                return
            embed = build_log_embed(self.bot.theme, action, moderator=moderator, target=target, reason=reason, details=details, avatar_url=avatar_url)
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.warning("Could not write to the mod-log channel %s (is it visible to me?)", channel_id, exc_info=True)
        except Exception:  # a log failure must never break the action that was just taken
            log.exception("Mod-log failed")
