"""Role requests: the member portal, the request form, staff Approve / Reject, and the /roles setup panel."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord

from .persona import PHRASES, pick
from .roles import role_problem
from .ui import stamp
from .verification import PENDING_STATUS, account_note, decided_embed
from .verification_ui import get_channel, reply
from ..utils import truncate

if TYPE_CHECKING:
    from ..bot import VioletBot

log = logging.getLogger("violet.roles")


# ============================================================================ helpers
def _notice(bot: "VioletBot", kind: str, text: str) -> discord.Embed:
    return bot.theme.embed(kind, description=text)


def problem(bot: "VioletBot", guild: discord.Guild, role: discord.Role) -> str | None:
    s = bot.server_settings(guild.id)
    protected = {i for i in (s.verified_role_id, s.unverified_role_id) if i}
    return role_problem(role, guild_id=guild.id, protected_ids=protected, bot_top=guild.me.top_role.position)


def the_role(bot: "VioletBot", guild: discord.Guild) -> discord.Role | None:
    """The one requestable role (e.g. "Premonitions"), or None when none is set or it is no longer safe to offer."""
    role_id = bot.role_requests.role_id
    role = guild.get_role(role_id) if role_id else None
    return role if role is not None and problem(bot, guild, role) is None else None


def build_portal(bot: "VioletBot", guild: discord.Guild) -> dict:
    """{'embed': ..., 'view': ...} for the public portal message: one role, one button."""
    t = bot.theme.current
    role = the_role(bot, guild)
    if role is None:
        embed = bot.theme.embed("info", title="🔮  Role request", description="There is no role to request right now. Please check again later.")
        view = discord.ui.View(timeout=None)
        view.add_item(discord.ui.Button(label="Nothing to request right now", style=discord.ButtonStyle.secondary, disabled=True, custom_id="rol:none"))
        return {"embed": embed, "view": view}
    embed = bot.theme.with_banner(bot.theme.embed(
        "primary", title=f"🔮  The {role.name} role",
        description=(
            f"The {role.mention} role is not given automatically: you ask for it, and staff decide.\n\n"
            "> `1` Press the button below\n"
            "> `2` Tell us briefly why you would like it\n"
            f"> `3` Staff read your letter and answer you{t.signature}"
        ),
    ))
    icon = t.logo_url or (guild.icon.url if guild.icon else None)
    if icon:
        embed.set_thumbnail(url=icon)
    view = discord.ui.View(timeout=None)
    view.add_item(RoleAsk(f"Ask for {role.name}"))
    return {"embed": embed, "view": view}


async def refresh_portal(bot: "VioletBot", guild: discord.Guild) -> None:
    """Re-render the posted portal after the role list changes."""
    ref = bot.role_requests.portal
    if not ref:
        return
    channel = await get_channel(bot, ref[0])
    if channel is None:
        return
    try:
        message = await channel.fetch_message(ref[1])
        await message.edit(**build_portal(bot, guild))
    except discord.HTTPException:
        pass


async def post_portal(bot: "VioletBot", channel: discord.TextChannel) -> discord.Message:
    old = bot.role_requests.portal
    message = await channel.send(**build_portal(bot, channel.guild))
    bot.role_requests.set_portal(channel.id, message.id)
    if old and old[1] != message.id:  # remove the previous portal so there is only one
        old_channel = await get_channel(bot, old[0])
        if old_channel is not None:
            try:
                await old_channel.get_partial_message(old[1]).delete()
            except discord.HTTPException:
                pass
    return message


# ============================================================================ the member's side
class RoleAsk(discord.ui.DynamicItem[discord.ui.Button], template=r"rol:ask"):
    def __init__(self, label: str = "Ask for the role") -> None:
        super().__init__(discord.ui.Button(label=label[:80], emoji="🔮", style=discord.ButtonStyle.primary, custom_id="rol:ask"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        guild, member = interaction.guild, interaction.user
        if guild is None or not isinstance(member, discord.Member):
            return
        role = the_role(bot, guild)
        if role is None:
            await reply(interaction, _notice(bot, "danger", "❌ That role is not available right now. Ask staff to refresh the portal."))
        elif member.get_role(role.id):
            await reply(interaction, _notice(bot, "success", f"✅ You already have {role.mention}. Nothing more to ask for!"))
        elif bot.role_requests.has_pending(member.id, role.id):
            await reply(interaction, _notice(bot, "warning", "⏳ Your request is already waiting for staff. I will tell you as soon as they answer."))
        else:
            await interaction.response.send_modal(RoleRequestModal(role))

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Error in the role portal", exc_info=error)
        await reply(interaction, _notice(interaction.client, "danger", f"❌ {pick(PHRASES['generic_error'])}"))  # type: ignore[arg-type]


class RoleRequestModal(discord.ui.Modal):
    def __init__(self, role: discord.Role) -> None:
        super().__init__(title=f"Request: {role.name}"[:45])
        self.role_id = role.id
        self.reason = discord.ui.TextInput(label="Why would you like this role?", placeholder="A few words are enough…", style=discord.TextStyle.paragraph, min_length=5, max_length=300)
        self.add_item(self.reason)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        guild, member = interaction.guild, interaction.user
        role = guild.get_role(self.role_id) if guild else None
        if guild is None or not isinstance(member, discord.Member) or role is None:
            await reply(interaction, _notice(bot, "danger", "❌ That role no longer exists."))
            return
        rr = bot.role_requests
        if rr.role_id != self.role_id or problem(bot, guild, role):
            await reply(interaction, _notice(bot, "danger", "❌ That role is no longer available for requests."))
            return
        if member.get_role(role.id):
            await reply(interaction, _notice(bot, "danger", "❌ You already have that role."))
            return
        if rr.has_pending(member.id, role.id):
            await reply(interaction, _notice(bot, "danger", "❌ You already have a pending request for that role. Please wait for staff to reply."))
            return

        channel = await get_channel(bot, rr.review_channel_id)
        if channel is None:
            log.error("The role review channel is missing or not visible to me.")
            await reply(interaction, _notice(bot, "danger", "❌ Role requests are temporarily unavailable. Please contact a staff member."))
            return

        card = bot.theme.embed("warning", title="💌  New Role Request", description=f"<@{member.id}>  •  `{member}`  •  `{member.id}`")
        card.set_thumbnail(url=member.display_avatar.with_size(256).url)
        card.add_field(name="🎀 Requested role", value=role.mention, inline=True)
        note = account_note(member.created_at.timestamp())
        card.add_field(name="📥 Joined server", value=(stamp(member.joined_at.timestamp()) if member.joined_at else "—") + (f"\n{note}" if note else ""), inline=True)
        card.add_field(name="✍️ Their letter", value=f">>> {truncate(self.reason.value.strip(), 900)}", inline=False)
        card.add_field(name="Status", value=PENDING_STATUS, inline=False)
        card.timestamp = discord.utils.utcnow()
        view = discord.ui.View(timeout=None)
        view.add_item(RoleApprove(member.id, role.id))
        view.add_item(RoleReject(member.id, role.id))
        try:
            await channel.send(embed=card, view=view)
        except discord.HTTPException:
            log.exception("Could not post the role request card")
            await reply(interaction, _notice(bot, "danger", "❌ Role requests are temporarily unavailable. Please contact a staff member."))
            return
        rr.mark_pending(member.id, role.id)
        await reply(interaction, _notice(bot, "success", f"✅ **Your letter has been sent!**\nStaff will review your request for {role.mention} and let you know."))

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Error in the role request form", exc_info=error)
        await reply(interaction, _notice(interaction.client, "danger", f"❌ {pick(PHRASES['generic_error'])}"))  # type: ignore[arg-type]


# ============================================================================ the staff side
class _RoleDecision(discord.ui.DynamicItem[discord.ui.Button], template=r"rol:never:(?P<uid>\d+):(?P<rid>\d+)"):
    action, label, emoji, style = "never", "", "", discord.ButtonStyle.secondary

    def __init__(self, user_id: int, role_id: int) -> None:
        super().__init__(discord.ui.Button(label=self.label, emoji=self.emoji, style=self.style, custom_id=f"rol:{self.action}:{user_id}:{role_id}"))
        self.user_id, self.role_id = user_id, role_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(int(match["uid"]), int(match["rid"]))

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Error in role request button %s", self.action, exc_info=error)
        await reply(interaction, _notice(interaction.client, "danger", f"❌ {pick(PHRASES['generic_error'])}"))  # type: ignore[arg-type]

    @staticmethod
    async def allowed(interaction: discord.Interaction) -> bool:
        if interaction.permissions.manage_roles:
            return True
        await reply(interaction, _notice(interaction.client, "danger", "❌ You need the **Manage Roles** permission to review requests."))  # type: ignore[arg-type]
        return False


class RoleApprove(_RoleDecision, template=r"rol:ok:(?P<uid>\d+):(?P<rid>\d+)"):
    action, label, emoji, style = "ok", "Approve", "✅", discord.ButtonStyle.success

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        guild, reviewer = interaction.guild, interaction.user
        if guild is None or not isinstance(reviewer, discord.Member) or not await self.allowed(interaction):
            return
        rr = bot.role_requests
        role = guild.get_role(self.role_id)
        if role is None:
            await reply(interaction, _notice(bot, "danger", "❌ That role no longer exists."))
            return
        await interaction.response.defer()
        try:
            member = await guild.fetch_member(self.user_id)
        except discord.NotFound:
            rr.clear_pending(self.user_id, self.role_id)
            await interaction.followup.send(embed=_notice(bot, "danger", "❌ That member is no longer in the server."), ephemeral=True)
            return
        if (why := problem(bot, guild, role)):
            await interaction.followup.send(embed=_notice(bot, "danger", f"❌ I can't grant that role: {why}."), ephemeral=True)
            return
        if guild.owner_id != reviewer.id and role.position >= reviewer.top_role.position:
            await interaction.followup.send(embed=_notice(bot, "danger", "❌ That role is equal to or higher than your highest role."), ephemeral=True)
            return
        try:
            await member.add_roles(role, reason=f"Role request approved by {reviewer}")
        except discord.HTTPException:
            log.exception("Could not give %s to %s", role, member)
            await interaction.followup.send(embed=_notice(bot, "danger", "❌ Discord refused. My role must be above that role, with **Manage Roles**."), ephemeral=True)
            return
        rr.clear_pending(self.user_id, self.role_id)
        await interaction.edit_original_response(embed=decided_embed(bot.theme, interaction.message.embeds[0], approved=True, staff_id=reviewer.id, title_ok="✅  Role Request Approved", title_no=""), view=None)

        dm = bot.theme.embed("success", title="💌  Your request was approved", description=f"You now have the **{role.name}** role. Enjoy!{bot.theme.current.signature}")
        dm.set_author(name=guild.name, icon_url=guild.icon.url) if guild.icon else dm.set_author(name=guild.name)
        try:
            await member.send(embed=dm)
        except discord.HTTPException:
            pass
        await bot.modlog.log("ROLE_APPROVED", moderator=f"<@{reviewer.id}>", target=f"<@{member.id}> ({member})", reason=f"Role request approved: {role.name}", details={"Role": role.mention}, avatar_url=member.display_avatar.url)


class RoleRejectModal(discord.ui.Modal, title="Reject role request"):
    def __init__(self, user_id: int, role_id: int, message: discord.Message) -> None:
        super().__init__()
        self.user_id, self.role_id, self.message = user_id, role_id, message
        self.note = discord.ui.TextInput(label="Note for the member (optional)", placeholder="Tell them why, kindly…", style=discord.TextStyle.paragraph, required=False, max_length=300)
        self.add_item(self.note)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        guild = interaction.guild
        if guild is None:
            return
        note = self.note.value.strip()
        role = guild.get_role(self.role_id)
        bot.role_requests.clear_pending(self.user_id, self.role_id)
        embed = decided_embed(bot.theme, self.message.embeds[0], approved=False, staff_id=interaction.user.id, title_ok="", title_no="🚫  Role Request Rejected")
        if note:
            embed.add_field(name="Note to member", value=truncate(note, 500), inline=False)
        try:
            await self.message.edit(embed=embed, view=None)
        except discord.HTTPException:
            log.warning("Could not update the role request card", exc_info=True)
        await reply(interaction, _notice(bot, "success", "✅ Request rejected."))

        try:
            user = await bot.fetch_user(self.user_id)
        except discord.HTTPException:
            user = None
        if user is not None:
            text = f"Unfortunately, your request for **{role.name if role else 'that role'}** was not approved this time."
            if note:
                text += f"\n\n**Note from staff**\n> {truncate(note, 500)}"
            dm = bot.theme.embed("danger", title="💌  About your role request", description=text + bot.theme.current.signature)
            dm.set_author(name=guild.name, icon_url=guild.icon.url) if guild.icon else dm.set_author(name=guild.name)
            try:
                await user.send(embed=dm)
            except discord.HTTPException:
                pass
        await bot.modlog.log(
            "ROLE_REJECTED", moderator=f"<@{interaction.user.id}>", target=f"<@{user.id}> ({user})" if user else str(self.user_id),
            reason=note or f"Role request rejected: {role.name if role else self.role_id}",
            details={"Role": role.mention if role else str(self.role_id)}, avatar_url=user.display_avatar.url if user else None,
        )

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Error rejecting a role request", exc_info=error)
        await reply(interaction, _notice(interaction.client, "danger", f"❌ {pick(PHRASES['generic_error'])}"))  # type: ignore[arg-type]


class RoleReject(_RoleDecision, template=r"rol:no:(?P<uid>\d+):(?P<rid>\d+)"):
    action, label, emoji, style = "no", "Reject", "🚫", discord.ButtonStyle.danger

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await self.allowed(interaction):
            return
        await interaction.response.send_modal(RoleRejectModal(self.user_id, self.role_id, interaction.message))


# ============================================================================ /roles setup panel
class RoleSetupView(discord.ui.View):
    """Staff choose the ONE role members may ask for and where requests are reviewed, then post the portal."""

    def __init__(self, bot: "VioletBot", guild: discord.Guild, *, notice: str = "", kind: str = "primary") -> None:
        super().__init__(timeout=840)
        self.bot, self.guild, self.notice, self.kind = bot, guild, notice, kind
        self.post_button.disabled = the_role(bot, guild) is None

    def embed(self) -> discord.Embed:
        bot, guild, rr = self.bot, self.guild, self.bot.role_requests
        role = the_role(bot, guild)
        embed = bot.theme.embed(
            self.kind, title="🔮  Role Request — Setup",
            description=(
                (f"{self.notice}\n\n" if self.notice else "")
                + "Members ask for **one** special role from a portal message; staff approve or reject it in the review channel.\n"
                "> Run `/roles` **inside the channel** where members should ask, then press **Post portal here**."
            ),
        )
        saved = guild.get_role(rr.role_id) if rr.role_id else None
        embed.add_field(name="🔮 Requestable role", value=role.mention if role else (f"{saved.mention} — ⚠️ not safe to offer" if saved else "_None yet — pick one below_"), inline=False)
        review = rr.review_channel_id
        embed.add_field(name="📬 Staff review channel", value=f"<#{review}>" if review else "_Not set_", inline=True)
        portal = rr.portal
        embed.add_field(name="📮 Portal", value=f"[Posted in <#{portal[0]}>](https://discord.com/channels/{guild.id}/{portal[0]}/{portal[1]})" if portal else "_Not posted yet_", inline=True)
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.permissions.manage_roles:
            return True
        await reply(interaction, _notice(self.bot, "danger", "❌ You need the **Manage Roles** permission for this."))
        return False

    async def _redraw(self, interaction: discord.Interaction, notice: str, kind: str) -> None:
        fresh = RoleSetupView(self.bot, self.guild, notice=notice, kind=kind)
        self.stop()
        if interaction.response.is_done():  # we acknowledged early because the step was slow
            await interaction.edit_original_response(embed=fresh.embed(), view=fresh)
        else:
            await interaction.response.edit_message(embed=fresh.embed(), view=fresh)

    @discord.ui.select(cls=discord.ui.RoleSelect, placeholder="🔮  Choose the role members may ask for", min_values=1, max_values=1, row=0)
    async def pick_role(self, interaction: discord.Interaction, select: discord.ui.RoleSelect) -> None:
        await interaction.response.defer()  # refreshing the portal below is a network call
        role = self.guild.get_role(select.values[0].id)
        if role is None:
            await self._redraw(interaction, "❌ I can't find that role.", "danger")
            return
        why = problem(self.bot, self.guild, role)
        if why:
            await self._redraw(interaction, f"❌ I can't offer {role.mention}: {why}.", "danger")
            return
        self.bot.role_requests.set_role(role.id)
        await refresh_portal(self.bot, self.guild)
        await self._redraw(interaction, f"✅ Members can now ask for {role.mention}.", "success")

    @discord.ui.select(cls=discord.ui.ChannelSelect, channel_types=[discord.ChannelType.text], placeholder="📬  Choose the staff review channel", min_values=1, max_values=1, row=1)
    async def pick_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect) -> None:
        channel = self.guild.get_channel(select.values[0].id)
        perms = channel.permissions_for(self.guild.me) if channel else None
        if channel is None or not (perms.view_channel and perms.send_messages):
            await self._redraw(interaction, "❌ I can't view or write in that channel. Fix my permissions there first.", "danger")
            return
        self.bot.role_requests.set_review_channel(channel.id)
        await self._redraw(interaction, f"✅ Review channel set to <#{channel.id}>.", "success")

    @discord.ui.button(label="Post portal here", emoji="📮", style=discord.ButtonStyle.success, row=2)
    async def post_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel = interaction.channel
        perms = channel.permissions_for(self.guild.me) if isinstance(channel, discord.TextChannel) else None
        if perms is None or not (perms.view_channel and perms.send_messages):
            await self._redraw(interaction, "❌ I can only post the portal in a text channel where I can write.", "danger")
            return
        await interaction.response.defer()
        await post_portal(self.bot, channel)
        await self._redraw(interaction, f"✅ Portal posted in <#{channel.id}>.", "success")

    @discord.ui.button(label="Close", emoji="✖️", style=discord.ButtonStyle.secondary, row=2)
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(embed=_notice(self.bot, "info", "🔮 Closed. Use `/roles` to open the setup again."), view=None)


DYNAMIC_ITEMS = (RoleAsk, RoleApprove, RoleReject)
