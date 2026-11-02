"""/admin (the moderation panel), the auto-moderation listener (invites, blocked words, spam, mass pings) and raid alerts."""
from __future__ import annotations

import logging
from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands

from ..evergarden import automod
from ..evergarden.panel_ui import PanelView
from ..evergarden.persona import PHRASES, pick
from ..evergarden.shield import JoinTracker, RaidAlert, SpamShield, Verdict
from ..evergarden.ui import format_span
from ..utils import truncate

log = logging.getLogger("violet.moderation")


class ModerationCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        s = bot.settings.server
        self.shield = SpamShield(max_messages=s.spam_max_messages, window=s.spam_window_seconds, duplicate_limit=s.spam_duplicate_limit, mass_mentions=s.mass_mention_limit)
        self.joins = JoinTracker(limit=s.raid_join_limit, window=s.raid_window_seconds, new_account_days=s.raid_new_account_days, mode_seconds=s.raid_mode_minutes * 60)

    async def cog_load(self) -> None:
        s = self.bot.settings
        if (s.server.enable_anti_invite or s.server.blocked_keywords) and not s.enable_message_content:
            log.info("ℹ️ ENABLE_MESSAGE_CONTENT is off: the invite and blocked-word filter cannot read messages, so it is idle.")

    @app_commands.command(name="admin", description="Open the moderation panel (warn, timeout, kick, ban, clear messages)")
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.guild_only()
    async def admin(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        view = PanelView(self.bot, guild, interaction.user.id)  # type: ignore[arg-type]
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)

    # ------------------------------------------------------------------ every message
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None or not isinstance(message.author, discord.Member):
            return
        author = message.author
        if author.guild_permissions.manage_guild:
            return  # staff are exempt from every filter
        server = self.bot.settings.server

        # 1) invites and blocked words (need the Message Content intent)
        if message.content and (server.enable_anti_invite or server.blocked_keywords):
            violation = automod.check_message(message.content, anti_invite=server.enable_anti_invite, keywords=server.blocked_keywords)
            if violation is not None:
                await self._punish(message, violation)
                return

        # 2) floods, repeats and mass pings (work without the Message Content intent, except for repeats)
        if server.enable_spam_protection and not author.guild_permissions.manage_messages:
            pings = len({m.id for m in message.mentions if not m.bot and m.id != author.id}) + len(message.role_mentions)
            verdict = self.shield.check(author.id, message.content or "", pings)
            if verdict is not None:
                await self._spam(message, verdict)

    async def _delete(self, message: discord.Message) -> bool:
        try:
            await message.delete()
            return True
        except discord.HTTPException:
            log.warning("Auto-mod could not delete a message in #%s (I need Manage Messages there).", getattr(message.channel, "name", "?"))
            return False

    async def _notice(self, message: discord.Message, text: str) -> None:
        try:
            await message.channel.send(
                content=f"<@{message.author.id}>", embed=self.bot.theme.embed("warning", description=f"⚠️ {text}"),
                delete_after=8, allowed_mentions=discord.AllowedMentions(users=[message.author]),
            )
        except discord.HTTPException:
            pass

    async def _punish(self, message: discord.Message, violation: automod.Violation) -> None:
        content = message.content
        await self._delete(message)
        await self._notice(message, pick(PHRASES["automod_invite" if violation.kind == "invite" else "automod_keyword"]))
        await self.bot.modlog.log(
            "AUTOMOD", moderator="Auto-Moderation", target=f"<@{message.author.id}> ({message.author})", reason=violation.reason,
            avatar_url=message.author.display_avatar.url,
            details={"Channel": f"<#{message.channel.id}>", "Message": f"```{truncate(content.replace('`', chr(39)), 200)}```"},
        )

    async def _spam(self, message: discord.Message, verdict: Verdict) -> None:
        bot, guild, member = self.bot, message.guild, message.author
        await self._delete(message)
        channel = message.channel
        if hasattr(channel, "purge") and channel.permissions_for(guild.me).manage_messages:  # type: ignore[union-attr]
            try:  # also remove what they sent in the last minute
                await channel.purge(limit=25, check=lambda m: m.author.id == member.id, after=discord.utils.utcnow() - timedelta(seconds=60), oldest_first=False, bulk=True)  # type: ignore[union-attr]
            except discord.HTTPException:
                pass
        seconds = bot.settings.server.spam_timeout_minutes * 60
        timed = await bot.moderation.auto_timeout(guild, member, seconds, verdict.reason)  # type: ignore[arg-type]
        await self._notice(message, pick(PHRASES["automod_mentions" if verdict.kind == "mentions" else "automod_spam"]))
        await bot.modlog.log(
            "AUTOMOD", moderator="Spam protection", target=f"<@{member.id}> ({member})", reason=verdict.reason, avatar_url=member.display_avatar.url,
            details={"Rule": verdict.kind, "Channel": f"<#{channel.id}>", "Action": f"Messages removed and timed out for {format_span(seconds)}" if timed else "Messages removed (I could not time them out)"},
        )

    # ------------------------------------------------------------------ raids
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        bot, server = self.bot, self.bot.settings.server
        if member.bot or not server.enable_spam_protection:
            return
        if bot.settings.guild_id and member.guild.id != bot.settings.guild_id:
            return
        age_days = (discord.utils.utcnow() - member.created_at).total_seconds() / 86400
        alert = self.joins.record(member.id, age_days)
        if alert is not None:
            await self._raid_alert(member.guild, alert)
        if server.raid_action == "timeout" and self.joins.in_raid_mode():
            if await bot.moderation.auto_timeout(member.guild, member, 600, "Raid protection"):
                await bot.modlog.log("AUTOMOD", moderator="Raid protection", target=f"<@{member.id}> ({member})", reason="Joined during a possible raid: timed out for 10 minutes", avatar_url=member.display_avatar.url)

    async def _raid_alert(self, guild: discord.Guild, alert: RaidAlert) -> None:
        bot, server = self.bot, self.bot.settings.server
        who = " ".join(f"<@{uid}>" for uid in alert.user_ids[-10:])
        embed = bot.theme.embed(
            "danger", title="🚨  Possible raid",
            description=(
                f"**{alert.joins}** people joined within **{alert.window} seconds** — **{alert.new_accounts}** of them have very new accounts.\n\n"
                f"**Latest arrivals**\n{who}\n\n"
                "**What to do**\n> Look at the members above. Use `/admin` to kick or ban anyone suspicious.\n"
                + ("> Raid mode is on: new joiners are timed out for 10 minutes until staff look at them.\n" if server.raid_action == "timeout" else "> Nothing was done automatically.\n")
                + f"> I will watch quietly for **{bot.settings.server.raid_mode_minutes} minutes** before warning again."
            ),
        )
        target = server.admin_review_channel_id or bot.settings.mod_log_channel_id
        try:
            channel = bot.get_channel(target) or await bot.fetch_channel(target) if target else None
            if channel is not None:
                await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.warning("Could not post the raid alert", exc_info=True)
        log.warning("Possible raid in %s: %d joins in %ds (%d new accounts)", guild, alert.joins, alert.window, alert.new_accounts)


async def setup(bot) -> None:
    await bot.add_cog(ModerationCog(bot))
