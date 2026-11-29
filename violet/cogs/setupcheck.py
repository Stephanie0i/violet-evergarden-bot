"""/setup-check — a plain health check of the whole setup, with what to fix. The judging lives in evergarden/doctor.py."""
from __future__ import annotations

import importlib.util
import logging

import discord
from discord import app_commands
from discord.ext import commands

from ..evergarden import doctor
from ..evergarden.backup import list_backups
from ..evergarden.doctor import Check
from ..store import data_dir

log = logging.getLogger("violet.setupcheck")

WANTED = {  # permission -> what it is for
    "view_channel": "see channels", "send_messages": "reply", "embed_links": "show cards", "read_message_history": "clear messages",
    "manage_messages": "auto-moderation and clearing messages", "manage_roles": "verification and role requests",
    "kick_members": "/admin kick", "ban_members": "/admin ban", "moderate_members": "timeouts and spam protection", "connect": "the 24/7 voice channel",
}


class SetupCheckCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------------ gathering the facts
    def _channel(self, guild: discord.Guild, area: str, channel_id: int | None, needs: tuple[str, ...] = ("view_channel", "send_messages", "embed_links")) -> Check:
        channel = guild.get_channel(channel_id) if channel_id else None
        perms = channel.permissions_for(guild.me) if channel is not None else None
        return doctor.check_channel(area, channel_id, channel, perms, needs=needs)

    def gather(self, guild: discord.Guild) -> dict[str, list[Check]]:
        bot, s = self.bot, self.bot.settings
        sv, me = bot.server_settings(guild.id), guild.me
        gp = me.guild_permissions
        groups: dict[str, list[Check]] = {}

        basics: list[Check] = []
        if bot.intents.message_content:
            basics.append(Check("Message Content", doctor.OK, "on: I can hear my name, filter words and spot repeats"))
        else:
            basics.append(Check("Message Content", doctor.WARN, "off: I cannot hear my name in channels and the word filter is idle (`ENABLE_MESSAGE_CONTENT=true`, plus the intent in the Developer Portal)"))
        if bot.intents.members:
            basics.append(Check("Server Members", doctor.OK, "on: welcome cards and the quarantine role can work"))
        else:
            needed = bool(sv.welcome_channel_id or sv.unverified_role_id)
            basics.append(Check("Server Members", doctor.FAIL if needed else doctor.OFF, "off, but welcome/quarantine need it (`ENABLE_MEMBERS_INTENT=true`)" if needed else "off (nothing needs it)"))
        if s.guild_id and s.guild_id != guild.id:
            basics.append(Check("GUILD_ID", doctor.WARN, f"is set to `{s.guild_id}`, which is not this server"))
        basics.extend(doctor.check_permissions(gp, WANTED))
        groups["⚙️ Basics"] = basics

        groups["📣 Channels"] = [
            self._channel(guild, "Staff log (moderation)", s.mod_log_channel_id),
            self._channel(guild, "Bot log (failed replies, errors)", s.log_channel_id),
            self._channel(guild, "Welcome", sv.welcome_channel_id),
            self._channel(guild, "Verification portal", sv.verification_channel_id),
            self._channel(guild, "Verification review", sv.admin_review_channel_id),
            self._channel(guild, "Role review", bot.role_requests.review_channel_id),
            self._channel(guild, "Weekly letter", int(bot.runtime.get("digest_channel_id") or 0) or None),
            self._channel(guild, "Birthdays", sv.birthday_channel_id),
        ]

        top, can_roles = me.top_role.position, gp.manage_roles
        role_id = bot.role_requests.role_id
        groups["🎭 Roles"] = [
            doctor.check_role("Verified role", sv.verified_role_id, guild.get_role(sv.verified_role_id) if sv.verified_role_id else None, top, can_manage_roles=can_roles),
            doctor.check_role("Unverified role", sv.unverified_role_id, guild.get_role(sv.unverified_role_id) if sv.unverified_role_id else None, top, can_manage_roles=can_roles),
            doctor.check_role("Requestable role", role_id, guild.get_role(role_id) if role_id else None, top, can_manage_roles=can_roles),
        ]

        voice: list[Check] = [self._channel(guild, "24/7 voice channel", sv.voice_channel_id, needs=("view_channel", "connect"))]
        if sv.voice_channel_id:
            has_nacl = getattr(discord.voice_client, "has_nacl", True)
            voice.append(Check("PyNaCl", doctor.OK if has_nacl else doctor.FAIL, "installed" if has_nacl else "missing: install with `pip install \"discord.py[voice]\"`"))
            has_dave = importlib.util.find_spec("davey") is not None
            voice.append(Check("DAVE (voice encryption)", doctor.OK if has_dave else doctor.WARN, "installed" if has_dave else "not found: newer Discord voice may refuse me (`pip install davey`)"))
            keeper = getattr(bot.get_cog("VoiceKeeperCog"), "keeper", None)
            if keeper is not None:
                state = keeper.status()
                voice.append(Check("Voice status", doctor.OK if state == "Connected" else doctor.WARN, state))
        groups["🔊 Voice"] = voice

        clients = list(getattr(getattr(bot.responder, "chain", None), "clients", []) or [])
        language: list[Check] = []
        if clients:
            language.append(Check("Language services", doctor.OK, f"{len(clients)} configured: " + ", ".join(f"`{c.name}`" for c in clients)))
        else:
            language.append(Check("Language services", doctor.FAIL, "none configured: I cannot chat or write letters (`LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`)"))
        language.append(Check("Live lookups", doctor.OK if s.tavily_api_key else doctor.OFF, "web search key present" if s.tavily_api_key else "no `TAVILY_API_KEY`: no web search (Steam, AniList and Wikipedia still work)"))
        groups["🧠 Language"] = language

        storage: list[Check] = []
        try:
            probe = data_dir() / ".write-test"
            probe.parent.mkdir(parents=True, exist_ok=True)
            probe.write_text("ok")
            probe.unlink()
            storage.append(Check("Data folder", doctor.OK, f"`{data_dir()}` is writable"))
        except OSError:
            storage.append(Check("Data folder", doctor.FAIL, f"`{data_dir()}` is not writable: nothing I save will survive"))
        backups = list_backups(data_dir())
        if sv.backup_hours:
            storage.append(Check("Backups", doctor.OK if backups else doctor.WARN, f"{len(backups)} stored, newest `{backups[0].name}`" if backups else f"none yet (the first one is made shortly after start, then every {sv.backup_hours} h)"))
        else:
            storage.append(Check("Backups", doctor.OFF, "automatic backups are off (`BACKUP_HOURS=0`); `/backup now` still works"))
        groups["💾 Storage"] = storage
        return groups

    # ------------------------------------------------------------------ the command
    @app_commands.command(name="setup-check", description="Staff: check that intents, permissions, roles, channels and services are set up right")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def setup_check(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            groups = self.gather(interaction.guild)  # type: ignore[arg-type]
        except Exception:
            log.exception("/setup-check failed")
            await interaction.edit_original_response(embed=self.bot.theme.embed("danger", description="❌ The check itself failed. The log has the details."))
            return
        everything = [c for checks in groups.values() for c in checks]
        kind, verdict = doctor.summary(everything)
        embed = self.bot.theme.embed(kind, title="🩺  Setup check", description=verdict)
        for title, checks in groups.items():
            embed.add_field(name=title, value="\n".join(c.line for c in checks)[:1000], inline=False)
        fixes = [c for c in everything if c.status == doctor.FAIL]
        if fixes:
            embed.add_field(name="🔧 Fix first", value="\n".join(f"• {c.area}" for c in fixes)[:600], inline=False)
        await interaction.edit_original_response(embed=embed)


async def setup(bot) -> None:
    await bot.add_cog(SetupCheckCog(bot))
