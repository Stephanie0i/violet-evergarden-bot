"""The /admin moderation panel: pick a member, then warn / timeout / kick / ban, review warnings, clear messages, unban."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Awaitable, Callable

import discord

from ..utils import truncate
from .moderation import ActionResult
from .ui import MAX_TIMEOUT_SECONDS, one_line, parse_duration, stamp

if TYPE_CHECKING:
    from ..bot import VioletBot

log = logging.getLogger("violet.panel")

NEED = {  # which Discord permission each action needs (checked again on every click)
    "warn": "moderate_members", "timeout": "moderate_members", "untimeout": "moderate_members", "warnings": "moderate_members",
    "kick": "kick_members", "ban": "ban_members", "unban": "ban_members", "clear": "manage_messages",
}


async def load_target(bot: "VioletBot", guild: discord.Guild, user_id: int) -> tuple[discord.User | discord.Member | None, discord.Member | None]:
    """(user, member). member is None when they are not in the server; user is None when the id is unknown."""
    try:
        member = await guild.fetch_member(user_id)
        return member, member
    except discord.NotFound:
        pass
    except discord.HTTPException:
        return None, None
    try:
        return await bot.fetch_user(user_id), None
    except discord.HTTPException:
        return None, None


def notice_from(res: ActionResult) -> tuple[str, str]:
    return ("success", f"✅ {res.message}") if res.ok else ("danger", f"❌ {res.message}")


async def safely(fn: Callable[[], Awaitable[ActionResult]]) -> ActionResult:
    """Turn unexpected Discord API errors into a friendly panel notice instead of a crash."""
    try:
        return await fn()
    except discord.HTTPException:
        log.exception("Admin panel action failed")
        return ActionResult(False, "Discord rejected that action. Check my permissions and role position.")


async def deny(interaction: discord.Interaction, bot: "VioletBot") -> None:
    embed = bot.theme.embed("danger", description="❌ You don't have permission to use this action.")
    if interaction.response.is_done():
        await interaction.followup.send(embed=embed, ephemeral=True)
    else:
        await interaction.response.send_message(embed=embed, ephemeral=True)


# ============================================================================ the panel
class PanelView(discord.ui.View):
    """Stateless between clicks: every click builds a fresh PanelView for the (possibly new) selected member."""

    def __init__(self, bot: "VioletBot", guild: discord.Guild, moderator_id: int, *, target: discord.User | discord.Member | None = None, member: discord.Member | None = None, notice: tuple[str, str] | None = None) -> None:
        super().__init__(timeout=840)  # an ephemeral message can't be edited after 15 minutes anyway
        self.bot, self.guild, self.moderator_id = bot, guild, moderator_id
        self.target, self.member, self.notice = target, member, notice

        select = discord.ui.UserSelect(placeholder="👤  Select a member…", min_values=1, max_values=1, row=0)
        select.callback = self._picked
        self.add_item(select)

        has_target, in_server = target is not None, member is not None
        self._button("Warn", "⚠️", discord.ButtonStyle.secondary, 1, self._warn, disabled=not has_target, need="warn")
        self._button("Timeout", "⏳", discord.ButtonStyle.secondary, 1, self._timeout, disabled=not in_server, need="timeout")
        self._button("Untimeout", "🔓", discord.ButtonStyle.secondary, 1, self._untimeout, disabled=not in_server, need="untimeout")
        self._button("Kick", "👢", discord.ButtonStyle.danger, 1, self._kick, disabled=not in_server, need="kick")
        self._button("Ban", "🔨", discord.ButtonStyle.danger, 1, self._ban, disabled=not has_target, need="ban")
        self._button("Warnings", "📜", discord.ButtonStyle.primary, 2, self._warnings, disabled=not has_target, need="warnings")
        self._button("Clear messages", "🧹", discord.ButtonStyle.secondary, 2, self._clear, need="clear")
        self._button("Unban", "🕊️", discord.ButtonStyle.secondary, 2, self._unban, need="unban")
        self._button("Close", "✖️", discord.ButtonStyle.secondary, 2, self._close)

    # ------------------------------------------------------------------ building
    def _button(self, label: str, emoji: str, style: discord.ButtonStyle, row: int, handler, *, disabled: bool = False, need: str | None = None) -> None:
        button = discord.ui.Button(label=label, emoji=emoji, style=style, row=row, disabled=disabled)

        async def callback(interaction: discord.Interaction) -> None:
            if need and not getattr(interaction.permissions, NEED[need], False):
                await deny(interaction, self.bot)
                return
            await handler(interaction)

        button.callback = callback
        self.add_item(button)

    def embed(self) -> discord.Embed:
        bot, t, m = self.bot, self.target, self.member
        kind, text = self.notice or ("primary", "")
        embed = bot.theme.embed(kind, title="🛡️  Moderation Panel")
        lead = f"{text}\n\n" if text else ""
        if t is None:
            icon = bot.theme.current.logo_url or (self.guild.icon.url if self.guild.icon else None)
            if icon:
                embed.set_thumbnail(url=icon)
            embed.description = f"{lead}Pick a member from the menu below, then choose an action.\n> You can also **clear messages** or **unban** without picking anyone."
            return embed
        embed.set_thumbnail(url=t.display_avatar.with_size(256).url)
        embed.description = f"{lead}**Selected member**\n<@{t.id}>  •  `{t}`  •  `{t.id}`"
        embed.add_field(name="📅 Account created", value=stamp(t.created_at.timestamp()), inline=True)
        embed.add_field(name="📥 Joined server", value=stamp(m.joined_at.timestamp()) if m and m.joined_at else "`Not in server`", inline=True)
        embed.add_field(name="⚠️ Warnings", value=f"`{len(bot.moderation.warnings.list(t.id))}`", inline=True)
        embed.add_field(name="🎖️ Top role", value=m.top_role.mention if m else "—", inline=True)
        until = m.timed_out_until if m else None
        embed.add_field(name="⏳ Timeout", value=stamp(until.timestamp()) if until and until > discord.utils.utcnow() else "None", inline=True)
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.moderator_id:
            return True
        await deny(interaction, self.bot)
        return False

    # ------------------------------------------------------------------ rendering
    async def show(self, interaction: discord.Interaction, *, target=None, member=None, notice: tuple[str, str] | None = None) -> None:
        """Replace this panel with a fresh one (use after any change)."""
        fresh = PanelView(self.bot, self.guild, self.moderator_id, target=target, member=member, notice=notice)
        self.stop()
        if interaction.response.is_done():
            await interaction.edit_original_response(embed=fresh.embed(), view=fresh)
        else:
            await interaction.response.edit_message(embed=fresh.embed(), view=fresh)

    async def reload(self, interaction: discord.Interaction, notice: tuple[str, str] | None = None) -> None:
        """Re-read the selected member from Discord (after a kick/ban/timeout their state has changed)."""
        user, member = await load_target(self.bot, self.guild, self.target.id) if self.target else (None, None)
        await self.show(interaction, target=user or self.target, member=member, notice=notice)

    # ------------------------------------------------------------------ handlers
    async def _picked(self, interaction: discord.Interaction) -> None:
        user_id = int(interaction.data["values"][0])  # type: ignore[index]
        user, member = await load_target(self.bot, self.guild, user_id)
        if user is None:
            await self.show(interaction, notice=("danger", "❌ Could not find that user."))
        else:
            await self.show(interaction, target=user, member=member)

    async def _warn(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(ReasonModal(self, "warn", "Warn member", "Why are you warning this member?"))

    async def _kick(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(ReasonModal(self, "kick", "Kick member", "Why are you kicking this member?"))

    async def _ban(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(ReasonModal(self, "ban", "Ban member", "Why are you banning this member?"))

    async def _timeout(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(TimeoutModal(self))

    async def _clear(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(ClearModal(self))

    async def _unban(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(UnbanModal(self))

    async def _untimeout(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        member = self.member
        if member is None or (bad := self.bot.moderation.check(self.guild, interaction.user, member.id, member, needs_member=True)):  # type: ignore[arg-type]
            await self.reload(interaction, ("danger", f"❌ {bad if member else 'That member is not in the server.'}"))
            return
        res = await safely(lambda: self.bot.moderation.untimeout(self.guild, interaction.user, member))
        await self.reload(interaction, notice_from(res))

    async def _warnings(self, interaction: discord.Interaction) -> None:
        if self.target is None:
            return
        view = WarningsView(self, self.target)
        await interaction.response.edit_message(embed=view.embed(), view=view)

    async def _close(self, interaction: discord.Interaction) -> None:
        self.stop()
        await interaction.response.edit_message(embed=self.bot.theme.embed("info", description="🛡️ Moderation panel closed. Use `/admin` to open it again."), view=None)


class WarningsView(discord.ui.View):
    def __init__(self, panel: PanelView, target: discord.User | discord.Member, notice: str = "") -> None:
        super().__init__(timeout=840)
        self.panel, self.target, self.notice = panel, target, notice
        self.entries = panel.bot.moderation.warnings.list(target.id)

    def embed(self) -> discord.Embed:
        shown = self.entries[-8:][::-1]
        total = len(self.entries)
        lines = [
            f"**{total - i}.** {stamp(w['at'] / 1000)} • by <@{w['moderatorId']}>\n> {truncate(one_line(w['reason']), 180)}"
            for i, w in enumerate(shown)
        ]
        body = "\n\n".join(lines) or "_No warnings on record._"
        embed = self.panel.bot.theme.embed("warning", title=f"📜  Warnings — {self.target}", description=(f"{self.notice}\n\n" if self.notice else "") + body)
        embed.set_thumbnail(url=self.target.display_avatar.with_size(256).url)
        if total > len(shown):
            embed.add_field(name="\u200b", value=f"_Showing the latest {len(shown)} of {total}._", inline=False)
        return embed

    @discord.ui.button(label="Back", emoji="⬅️", style=discord.ButtonStyle.secondary)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        user, member = await load_target(self.panel.bot, self.panel.guild, self.target.id)
        self.stop()
        fresh = PanelView(self.panel.bot, self.panel.guild, self.panel.moderator_id, target=user or self.target, member=member)
        await interaction.response.edit_message(embed=fresh.embed(), view=fresh)

    @discord.ui.button(label="Clear all warnings", emoji="🧽", style=discord.ButtonStyle.danger)
    async def clear_all(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not interaction.permissions.moderate_members:
            await deny(interaction, self.panel.bot)
            return
        res = await self.panel.bot.moderation.clear_warnings(interaction.user, self.target)
        fresh = WarningsView(self.panel, self.target, f"✅ {res.message}")
        fresh.clear_all.disabled = True
        self.stop()
        await interaction.response.edit_message(embed=fresh.embed(), view=fresh)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.panel.moderator_id:
            return True
        await deny(interaction, self.panel.bot)
        return False


# ============================================================================ forms
class _PanelModal(discord.ui.Modal):
    def __init__(self, panel: PanelView, *, title: str) -> None:
        super().__init__(title=title)
        self.panel = panel

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Error in an admin panel form", exc_info=error)
        await self.panel.show(interaction, target=self.panel.target, member=self.panel.member, notice=("danger", "❌ Something went wrong. Please try again."))


class ReasonModal(_PanelModal):
    def __init__(self, panel: PanelView, action: str, title: str, placeholder: str) -> None:
        super().__init__(panel, title=title)
        self.action = action
        self.reason = discord.ui.TextInput(label="Reason", style=discord.TextStyle.paragraph, placeholder=placeholder, required=True, max_length=400)
        self.add_item(self.reason)
        self.days: discord.ui.TextInput | None = None
        if action == "ban":
            self.days = discord.ui.TextInput(label="Delete message history (days, 0-7)", placeholder="0", required=False, max_length=1)
            self.add_item(self.days)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()  # DM + action + log can take more than 3 seconds
        p, bot = self.panel, self.panel.bot
        if p.target is None:
            await p.show(interaction, notice=("danger", "❌ Could not find that user."))
            return
        user, member = await load_target(bot, p.guild, p.target.id)
        if user is None:
            await p.show(interaction, notice=("danger", "❌ Could not find that user."))
            return
        needs_member = self.action not in ("warn", "ban")
        if (bad := bot.moderation.check(p.guild, interaction.user, user.id, member, needs_member=needs_member)):  # type: ignore[arg-type]
            await p.show(interaction, target=user, member=member, notice=("danger", f"❌ {bad}"))
            return
        reason = self.reason.value.strip() or "No reason provided"
        mod, guild = bot.moderation, p.guild
        if self.action == "warn":
            res = await safely(lambda: mod.warn(guild, interaction.user, user, reason))
        elif self.action == "kick":
            res = await safely(lambda: mod.kick(guild, interaction.user, member, reason))  # type: ignore[arg-type]
        else:
            raw = (self.days.value.strip() if self.days else "") or "0"
            days = min(7, max(0, int(raw))) if raw.isdigit() else 0
            res = await safely(lambda: mod.ban(guild, interaction.user, user, member, reason, days))
        fresh_user, fresh_member = await load_target(bot, guild, user.id)  # after a kick/ban the member is gone
        await p.show(interaction, target=fresh_user or user, member=fresh_member, notice=notice_from(res))


class TimeoutModal(_PanelModal):
    def __init__(self, panel: PanelView) -> None:
        super().__init__(panel, title="Timeout member")
        self.duration = discord.ui.TextInput(label="Duration (max 28 days)", placeholder="10m, 2h, 1d, 1w", required=True, max_length=6)
        self.reason = discord.ui.TextInput(label="Reason", style=discord.TextStyle.paragraph, placeholder="Why is this member being timed out?", required=False, max_length=400)
        self.add_item(self.duration)
        self.add_item(self.reason)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        p, bot = self.panel, self.panel.bot
        user, member = await load_target(bot, p.guild, p.target.id) if p.target else (None, None)
        if user is None or member is None:
            await p.show(interaction, target=user, member=member, notice=("danger", "❌ That member is not in the server."))
            return
        if (bad := bot.moderation.check(p.guild, interaction.user, user.id, member, needs_member=True)):  # type: ignore[arg-type]
            await p.show(interaction, target=user, member=member, notice=("danger", f"❌ {bad}"))
            return
        seconds = parse_duration(self.duration.value)
        if not seconds or seconds > MAX_TIMEOUT_SECONDS:
            await p.show(interaction, target=user, member=member, notice=("danger", "❌ Invalid duration. Use e.g. `10m`, `2h`, `1d` (max `4w`)."))
            return
        reason = self.reason.value.strip() or "No reason provided"
        res = await safely(lambda: bot.moderation.timeout(p.guild, interaction.user, member, seconds, reason))
        fresh_user, fresh_member = await load_target(bot, p.guild, user.id)
        await p.show(interaction, target=fresh_user or user, member=fresh_member, notice=notice_from(res))


class UnbanModal(_PanelModal):
    def __init__(self, panel: PanelView) -> None:
        super().__init__(panel, title="Unban a user")
        self.user_id = discord.ui.TextInput(label="User ID", placeholder="123456789012345678", required=True, max_length=20)
        self.reason = discord.ui.TextInput(label="Reason", placeholder="Optional", required=False, max_length=200)
        self.add_item(self.user_id)
        self.add_item(self.reason)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        p = self.panel
        raw = self.user_id.value.strip()
        if not (raw.isdigit() and 15 <= len(raw) <= 22):
            await p.show(interaction, notice=("danger", "❌ That is not a valid user ID."))
            return
        res = await safely(lambda: p.bot.moderation.unban(p.guild, interaction.user, int(raw), self.reason.value.strip() or "No reason provided"))
        await p.show(interaction, notice=notice_from(res))


class ClearModal(_PanelModal):
    def __init__(self, panel: PanelView) -> None:
        super().__init__(panel, title="Clear messages")
        label = "How many messages from this member? (1-100)" if panel.target else "How many messages? (1-100)"
        self.amount = discord.ui.TextInput(label=label[:45], placeholder="10", required=True, max_length=3)
        self.add_item(self.amount)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        p, bot = self.panel, self.panel.bot
        target, member = p.target, p.member

        async def back(kind: str, text: str) -> None:
            await p.show(interaction, target=target, member=member, notice=(kind, text))

        raw = self.amount.value.strip()
        amount = int(raw) if raw.isdigit() else 0
        if not 1 <= amount <= 100:
            await back("danger", "❌ Enter a number between 1 and 100.")
            return
        channel = interaction.channel
        if channel is None or not hasattr(channel, "purge"):
            await back("danger", "❌ I can only clear messages in server text channels.")
            return
        perms = channel.permissions_for(p.guild.me)  # type: ignore[union-attr]
        if not (perms.manage_messages and perms.read_message_history and perms.view_channel):
            await back("danger", "❌ I need **Manage Messages** (plus View Channel and Read Message History) in this channel.")
            return

        remaining = amount

        def check(message: discord.Message) -> bool:
            nonlocal remaining
            if target is not None and message.author.id == target.id and remaining > 0:
                remaining -= 1
                return True
            return False

        try:
            # Discord can't bulk-delete messages older than 14 days, so only look at younger ones (fast, no 1-by-1 deletes).
            # oldest_first=False matters: with `after` set, discord.py would otherwise delete the OLDEST messages first.
            cutoff = discord.utils.utcnow() - timedelta(days=13, hours=23)
            deleted = await channel.purge(limit=100 if target else amount, check=check if target else None, after=cutoff, oldest_first=False, bulk=True)  # type: ignore[union-attr]
        except discord.HTTPException:
            log.exception("Clearing messages failed")
            await back("danger", "❌ Failed to delete messages. Check my permissions in this channel.")
            return

        count = len(deleted)
        await bot.modlog.log(
            "MESSAGES_CLEARED", moderator=f"<@{interaction.user.id}>", target=f"<@{target.id}> ({target})" if target else f"<#{channel.id}>",
            reason=f"Deleted {count} message(s)", details={"Channel": f"<#{channel.id}>", "Count": str(count)},
        )
        if count:
            await back("success", f"🧹 Deleted **{count}** message(s)" + (f" from **{target}**." if target else "."))
        else:
            await back("warning", "⚠️ Nothing deleted — messages older than 14 days can't be bulk deleted.")
