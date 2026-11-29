"""Welcome cards, the quarantine role on join, and /verify-setup (posts the verification portal)."""
from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from ..evergarden.verification_ui import get_channel, post_portal
from ..evergarden.welcome import build_welcome_embed

log = logging.getLogger("violet.verification")


class VerificationCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        # Per-guild overrides are selected when a member joins; at cog-load time there may be no guild cache yet.
        if not self.bot.settings.server.members_intent:
            log.info("Welcome / quarantine require ENABLE_MEMBERS_INTENT=true and the Server Members Intent in the Developer Portal.")

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot:
            return
        bot, server = self.bot, self.bot.server_settings(member.guild.id)
        if bot.settings.guild_id and member.guild.id != bot.settings.guild_id:
            return  # this bot looks after one server

        # 1. Quarantine role until staff approve the verification letter
        if server.unverified_role_id and (role := member.guild.get_role(server.unverified_role_id)):
            try:
                await member.add_roles(role, reason="New member: waiting for verification")
            except discord.HTTPException:
                log.warning("Could not give the unverified role to %s (my role must be above it, with Manage Roles).", member, exc_info=True)

        # 2. Welcome card, sent right away (not after verification)
        if not server.welcome_channel_id:
            return
        channel = await get_channel(bot, server.welcome_channel_id)
        if channel is None or not hasattr(channel, "send"):
            log.warning("The welcome channel is missing or not writable.")
            return
        embed = build_welcome_embed(
            bot.theme, server, mention=f"<@{member.id}>", display_name=member.display_name,
            avatar_url=member.display_avatar.with_size(256).url, guild_name=member.guild.name, member_count=member.guild.member_count or 0,
        )
        try:
            await channel.send(content=f"<@{member.id}>", embed=embed, allowed_mentions=discord.AllowedMentions(users=[member]))
        except discord.HTTPException:
            log.warning("Could not send the welcome card.", exc_info=True)

    @app_commands.command(name="verify-setup", description="Post the verification portal in a channel")
    @app_commands.describe(channel="Channel where the portal should be posted")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def verify_setup(self, interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        bot = self.bot
        if not bot.server_settings(interaction.guild.id).admin_review_channel_id:
            await interaction.response.send_message(
                embed=bot.theme.embed("warning", description="⚠️ Set `ADMIN_REVIEW_CHANNEL_ID` first: that is where staff will read the letters."), ephemeral=True,
            )
            return
        try:
            await post_portal(bot, channel, interaction.guild)  # type: ignore[arg-type]
        except discord.HTTPException:
            log.exception("/verify-setup failed")
            await interaction.response.send_message(
                embed=bot.theme.embed("danger", description=f"❌ I couldn't post in <#{channel.id}>. Make sure I can view and send messages there."), ephemeral=True,
            )
            return
        await interaction.response.send_message(embed=bot.theme.embed("success", description=f"✅ Verification portal posted in <#{channel.id}>."), ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(VerificationCog(bot))
