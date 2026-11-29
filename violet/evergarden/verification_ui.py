"""Verification: the portal button, the letter form, and the staff Approve / Reject buttons (all survive restarts)."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord

from .persona import PHRASES, pick
from .verification import Applicant, decided_embed, portal_embed, review_embed

if TYPE_CHECKING:
    from ..bot import VioletBot

log = logging.getLogger("violet.verification")


def _notice(bot: "VioletBot", kind: str, text: str) -> discord.Embed:
    return bot.theme.embed(kind, description=text)


async def reply(interaction: discord.Interaction, embed: discord.Embed) -> None:
    """Send an ephemeral embed whether or not the interaction was already answered."""
    if interaction.response.is_done():
        await interaction.followup.send(embed=embed, ephemeral=True)
    else:
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def get_channel(bot: "VioletBot", channel_id: int | None):
    if not channel_id:
        return None
    try:
        return bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
    except discord.HTTPException:
        return None


def portal_view(bot: "VioletBot") -> discord.ui.View:
    t = bot.theme.current
    view = discord.ui.View(timeout=None)
    view.add_item(VerifyStart(t.verification_button_label, t.verification_button_emoji))
    return view


async def post_portal(bot: "VioletBot", channel: discord.abc.Messageable, guild: discord.Guild) -> discord.Message:
    embed = portal_embed(bot.theme, fallback_icon=guild.icon.url if guild.icon else None)
    return await channel.send(embed=embed, view=portal_view(bot))


# ============================================================================ the member's side
class VerifyStart(discord.ui.DynamicItem[discord.ui.Button], template=r"verify_start"):
    def __init__(self, label: str = "Write your letter", emoji: str = "✉️") -> None:
        super().__init__(discord.ui.Button(label=label or "Write your letter", emoji=emoji or None, style=discord.ButtonStyle.primary, custom_id="verify_start"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        role_id = bot.server_settings(interaction.guild.id).verified_role_id if interaction.guild else None
        user = interaction.user
        if role_id and isinstance(user, discord.Member) and user.get_role(role_id):
            await reply(interaction, _notice(bot, "success", "✅ You're already verified — enjoy the server!"))
            return
        await interaction.response.send_modal(VerificationModal(bot, interaction.guild.id if interaction.guild else None))

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Error in the verification button", exc_info=error)
        await reply(interaction, _notice(interaction.client, "danger", f"❌ {pick(PHRASES['generic_error'])}"))  # type: ignore[arg-type]


class VerificationModal(discord.ui.Modal, title="Community Verification"):
    def __init__(self, bot: "VioletBot", guild_id: int | None = None) -> None:
        super().__init__()
        s = bot.server_settings(guild_id) if guild_id else bot.settings.server
        self.reason = discord.ui.TextInput(label=s.verify_q1_label[:45], placeholder=s.verify_q1_placeholder[:100], style=discord.TextStyle.paragraph, required=True, max_length=500)
        self.rules = discord.ui.TextInput(label=s.verify_q2_label[:45], placeholder=s.verify_q2_placeholder[:100], style=discord.TextStyle.short, required=True, max_length=20)
        self.referral = discord.ui.TextInput(label=s.verify_q3_label[:45], placeholder=s.verify_q3_placeholder[:100], style=discord.TextStyle.short, required=False, max_length=100)
        for item in (self.reason, self.rules, self.referral):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        server = bot.server_settings(interaction.guild.id) if interaction.guild else bot.settings.server
        channel = await get_channel(bot, server.admin_review_channel_id)
        if channel is None:
            log.error("The verification review channel (ADMIN_REVIEW_CHANNEL_ID) is missing or not visible to me.")
            await reply(interaction, _notice(bot, "danger", "❌ Verification is temporarily unavailable. Please contact a staff member."))
            return

        user = interaction.user
        who = Applicant(
            id=user.id, name=str(user), avatar_url=user.display_avatar.with_size(256).url,
            created_ts=user.created_at.timestamp(),
            joined_ts=user.joined_at.timestamp() if isinstance(user, discord.Member) and user.joined_at else None,
        )
        card = review_embed(bot.theme, server, who, reason=self.reason.value.strip(), rules=self.rules.value.strip(), referral=self.referral.value.strip())
        view = discord.ui.View(timeout=None)
        view.add_item(VerifyApprove(user.id))
        view.add_item(VerifyReject(user.id))
        try:
            await channel.send(embed=card, view=view)
        except discord.HTTPException:
            log.exception("Could not post the verification card in the review channel")
            await reply(interaction, _notice(bot, "danger", "❌ Verification is temporarily unavailable. Please contact a staff member."))
            return
        await reply(interaction, _notice(bot, "success", "✅ **Your letter has been sent!**\nStaff will read it soon — the doors will open as soon as it is approved."))

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Error in the verification form", exc_info=error)
        await reply(interaction, _notice(interaction.client, "danger", f"❌ {pick(PHRASES['generic_error'])}"))  # type: ignore[arg-type]


# ============================================================================ the staff side
class _Decision(discord.ui.DynamicItem[discord.ui.Button], template=r"verify_never_(?P<id>\d+)"):
    """Base: the applicant's id lives in the custom_id, so the buttons keep working after a restart."""

    action, label, emoji, style = "never", "", "", discord.ButtonStyle.secondary

    def __init__(self, user_id: int) -> None:
        super().__init__(discord.ui.Button(label=self.label, emoji=self.emoji, style=self.style, custom_id=f"verify_{self.action}_{user_id}"))
        self.user_id = user_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(int(match["id"]))

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Error in verification button %s", self.action, exc_info=error)
        await reply(interaction, _notice(interaction.client, "danger", f"❌ {pick(PHRASES['generic_error'])}"))  # type: ignore[arg-type]

    @staticmethod
    async def allowed(interaction: discord.Interaction) -> bool:
        if interaction.permissions.manage_roles:  # administrators have it too
            return True
        await reply(interaction, _notice(interaction.client, "danger", "❌ You need the **Manage Roles** permission to review applications."))  # type: ignore[arg-type]
        return False


class VerifyApprove(_Decision, template=r"verify_approve_(?P<id>\d+)"):
    action, label, emoji, style = "approve", "Approve", "✅", discord.ButtonStyle.success

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        guild = interaction.guild
        if guild is None or not await self.allowed(interaction):
            return
        await interaction.response.defer()  # giving roles can take a moment
        try:
            member = await guild.fetch_member(self.user_id)
        except discord.NotFound:
            await interaction.followup.send(embed=_notice(bot, "danger", "❌ That member is no longer in the server."), ephemeral=True)
            return

        server = bot.server_settings(guild.id)
        try:
            if server.verified_role_id and (role := guild.get_role(server.verified_role_id)):
                await member.add_roles(role, reason=f"Verified by {interaction.user}")
            if server.unverified_role_id and (quarantine := guild.get_role(server.unverified_role_id)):
                await member.remove_roles(quarantine, reason=f"Verified by {interaction.user}")
        except discord.HTTPException:
            log.exception("Could not change roles while approving %s", member)
            await interaction.followup.send(
                embed=_notice(bot, "danger", "❌ I couldn't change that member's roles. My role must be **above** the verified/unverified roles, with **Manage Roles**."),
                ephemeral=True,
            )
            return  # leave the card untouched so staff can fix the role order and press Approve again

        original = interaction.message.embeds[0]
        await interaction.edit_original_response(embed=decided_embed(bot.theme, original, approved=True, staff_id=interaction.user.id, title_ok="✅  Application Approved", title_no=""), view=None)
        await bot.modlog.log(
            "MEMBER_VERIFIED", moderator=f"<@{interaction.user.id}>", target=f"<@{member.id}> ({member})",
            reason="Staff approved the verification application", avatar_url=member.display_avatar.url,
            details={"Role given": f"<@&{server.verified_role_id}>"} if server.verified_role_id else None,
        )
        if server.auto_dm_on_approval:
            dm = bot.theme.embed("success", title="💌  Your letter was approved", description=f"{server.dm_approval_message or f'You have been approved for **{guild.name}**. Welcome!'}{bot.theme.current.signature}")
            dm.set_author(name=guild.name, icon_url=guild.icon.url) if guild.icon else dm.set_author(name=guild.name)
            try:
                await member.send(embed=dm)
            except discord.HTTPException:
                pass  # DMs closed


class VerifyReject(_Decision, template=r"verify_reject_(?P<id>\d+)"):
    action, label, emoji, style = "reject", "Reject", "🚫", discord.ButtonStyle.danger

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        if not await self.allowed(interaction):
            return
        await interaction.response.defer()
        original = interaction.message.embeds[0]
        await interaction.edit_original_response(embed=decided_embed(bot.theme, original, approved=False, staff_id=interaction.user.id, title_ok="", title_no="🚫  Application Rejected"), view=None)
        try:
            user = await bot.fetch_user(self.user_id)
        except discord.HTTPException:
            user = None
        await bot.modlog.log(
            "MEMBER_REJECTED", moderator=f"<@{interaction.user.id}>", target=f"<@{user.id}> ({user})" if user else str(self.user_id),
            reason="Staff rejected the verification application", avatar_url=user.display_avatar.url if user else None,
        )


DYNAMIC_ITEMS = (VerifyStart, VerifyApprove, VerifyReject)
