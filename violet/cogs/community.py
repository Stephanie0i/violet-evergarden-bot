"""Community tools: /gamenight, /remind, reminders delivered as letters, and the weekly letter."""
from __future__ import annotations

import logging
import random
import time
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from ..gamenights import GameNight
from ..persona import WEEKLY_FALLBACKS, WEEKLY_PROMPT, theme_for_week
from ..reminders import MAX_PER_USER, MAX_SECONDS, MIN_SECONDS, Reminder
from ..theme import Palette, new_embed
from ..timeparse import parse_duration
from ..utils import neutralize_mentions, truncate

log = logging.getLogger("violet.community")
NO_MENTIONS = discord.AllowedMentions.none()


# ============================================================================ game night card
def gamenight_embed(g: GameNight, avatar_url: str | None = None) -> discord.Embed:
    state_note = {"cancelled": " (cancelled)", "closed": " (finished)"}.get(g.state, "")
    color = Palette.INDIGO if g.state == "open" else Palette.SLATE
    when = f"<t:{int(g.starts_at)}:F> · <t:{int(g.starts_at)}:R>" if g.starts_at else g.when_text
    lines = [f"**Host:** <@{g.host_id}>", f"**When:** {when}"]
    if g.starts_at and g.when_text:
        lines.append(f"*{neutralize_mentions(g.when_text)}*")
    if g.note:
        lines += ["", f"> {neutralize_mentions(g.note)}"]
    embed = new_embed(
        title=f"🎮  Game night — {g.game}{state_note}",
        description="\n".join(lines),
        color=color,
        avatar_url=avatar_url,
        footer_extra="Press a button to answer" if g.state == "open" else None,
    )
    players = "\n".join(f"`{i}` <@{u}>" for i, u in enumerate(g.players, 1)) or "_Be the first to join!_"
    embed.add_field(name=f"✅ Players ({len(g.players)}/{g.slots})", value=truncate(players, 1000), inline=True)
    if g.maybe:
        embed.add_field(name="🤔 Maybe", value=truncate("\n".join(f"<@{u}>" for u in g.maybe), 1000), inline=True)
    if g.waitlist:
        embed.add_field(name="🕒 Waitlist", value=truncate("\n".join(f"`{i}` <@{u}>" for i, u in enumerate(g.waitlist, 1)), 1000), inline=True)
    return embed


class _NightButton(discord.ui.DynamicItem[discord.ui.Button], template=r"gn:never:(?P<id>[0-9a-f]+)"):
    action, label, emoji, style = "never", "", "", discord.ButtonStyle.secondary

    def __init__(self, night_id: str) -> None:
        super().__init__(discord.ui.Button(label=self.label, emoji=self.emoji, style=self.style, custom_id=f"gn:{self.action}:{night_id}"))
        self.night_id = night_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["id"])

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Error in game night button", exc_info=error)
        from ..views import safe_notice
        await safe_notice(interaction, interaction.client)  # type: ignore[arg-type]

    async def _refresh(self, interaction: discord.Interaction, g: GameNight, *, note: str | None = None) -> None:
        bot = interaction.client
        await interaction.response.edit_message(embed=gamenight_embed(g, bot.responder.avatar_url), view=night_view(g))  # type: ignore[attr-defined]
        if note:
            await interaction.followup.send(note, ephemeral=True)


class NightJoin(_NightButton, template=r"gn:join:(?P<id>[0-9a-f]+)"):
    action, label, emoji, style = "join", "Join", "✅", discord.ButtonStyle.success

    async def callback(self, interaction: discord.Interaction) -> None:
        svc = interaction.client.gamenights  # type: ignore[attr-defined]
        status = svc.join(self.night_id, interaction.user.id)
        g = svc.get(self.night_id)
        if g is None or status in ("missing", "closed"):
            await interaction.response.send_message("This game night is over.", ephemeral=True)
            return
        note = {"waitlisted": "The night is full, so you are on the waitlist. You will move up if someone leaves.", "already": "You are already on the list."}.get(status)
        await self._refresh(interaction, g, note=note)


class NightMaybe(_NightButton, template=r"gn:maybe:(?P<id>[0-9a-f]+)"):
    action, label, emoji = "maybe", "Maybe", "🤔"

    async def callback(self, interaction: discord.Interaction) -> None:
        svc = interaction.client.gamenights  # type: ignore[attr-defined]
        status = svc.mark_maybe(self.night_id, interaction.user.id)
        g = svc.get(self.night_id)
        if g is None or status in ("missing", "closed"):
            await interaction.response.send_message("This game night is over.", ephemeral=True)
            return
        await self._refresh(interaction, g)


class NightLeave(_NightButton, template=r"gn:leave:(?P<id>[0-9a-f]+)"):
    action, label, emoji = "leave", "Leave", "❌"

    async def callback(self, interaction: discord.Interaction) -> None:
        svc = interaction.client.gamenights  # type: ignore[attr-defined]
        status, promoted = svc.leave(self.night_id, interaction.user.id)
        g = svc.get(self.night_id)
        if g is None or status in ("missing", "closed"):
            await interaction.response.send_message("This game night is over.", ephemeral=True)
            return
        await self._refresh(interaction, g)
        if promoted and interaction.channel is not None:
            try:
                await interaction.channel.send(  # type: ignore[union-attr]
                    f"🕒 <@{promoted}>, a seat opened up — you are in for **{g.game}**!",
                    allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=promoted)]),
                )
            except discord.HTTPException:
                pass


class NightCancel(_NightButton, template=r"gn:cancel:(?P<id>[0-9a-f]+)"):
    action, label, emoji, style = "cancel", "Cancel night", "🗑️", discord.ButtonStyle.danger

    async def callback(self, interaction: discord.Interaction) -> None:
        svc = interaction.client.gamenights  # type: ignore[attr-defined]
        g = svc.get(self.night_id)
        perms = getattr(interaction, "permissions", None)
        if g is None or g.state != "open":
            await interaction.response.send_message("This game night is already over.", ephemeral=True)
            return
        if interaction.user.id != g.host_id and not (perms is not None and perms.manage_messages):
            await interaction.response.send_message("Only the host (or a moderator) can cancel it.", ephemeral=True)
            return
        svc.cancel(self.night_id)
        await interaction.response.edit_message(embed=gamenight_embed(g, interaction.client.responder.avatar_url), view=None)  # type: ignore[attr-defined]


NIGHT_ITEMS = (NightJoin, NightMaybe, NightLeave, NightCancel)


def night_view(g: GameNight) -> discord.ui.View | None:
    if g.state != "open":
        return None
    view = discord.ui.View(timeout=None)
    for cls in NIGHT_ITEMS:
        view.add_item(cls(g.id))
    return view


# ============================================================================ the cog
class RemindList(discord.ui.View):
    def __init__(self, bot, user_id: int) -> None:
        super().__init__(timeout=300)
        self.bot, self.user_id = bot, user_id
        items = bot.reminders.list_for(user_id)
        if items:
            select = discord.ui.Select(
                placeholder="Choose one to cancel…",
                options=[discord.SelectOption(label=truncate(r.text, 90), value=r.id, description=datetime.fromtimestamp(r.due, timezone.utc).strftime("%d %b %H:%M UTC")) for r in items[:25]],
            )
            select.callback = self._cancel
            self.add_item(select)

    def embed(self) -> discord.Embed:
        items = self.bot.reminders.list_for(self.user_id)
        body = "\n".join(f"`{i}` <t:{int(r.due)}:R> — {truncate(neutralize_mentions(r.text), 100)}" for i, r in enumerate(items, 1)) or "_No letters are waiting for the future._"
        return new_embed(title="⏳  Letters to your future self", description=body, color=Palette.LILAC, avatar_url=self.bot.responder.avatar_url)

    async def _cancel(self, interaction: discord.Interaction) -> None:
        self.bot.reminders.cancel(self.user_id, interaction.data["values"][0])  # type: ignore[index]
        fresh = RemindList(self.bot, self.user_id)
        await interaction.response.edit_message(embed=fresh.embed(), view=fresh if fresh.children else None)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id


class CommunityCog(commands.Cog):
    remind = app_commands.Group(name="remind", description="Letters to your future self")

    def __init__(self, bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.deliver_reminders.start()
        self.run_game_nights.start()
        self.weekly_letter.start()

    async def cog_unload(self) -> None:
        for task in (self.deliver_reminders, self.run_game_nights, self.weekly_letter):
            task.cancel()

    # ------------------------------------------------------------------ /remind
    @remind.command(name="add", description="Violet will write to you later — in a DM, or here if DMs are closed")
    @app_commands.describe(when="How long from now? e.g. 30m, 2h, 1d, 1h30m", what="What should the letter say?")
    async def remind_add(self, interaction: discord.Interaction, when: app_commands.Range[str, 2, 40], what: app_commands.Range[str, 2, 300]) -> None:
        seconds = parse_duration(str(when))
        if seconds is None or seconds < MIN_SECONDS or seconds > MAX_SECONDS:
            await interaction.response.send_message("I could not read that time. Try `30m`, `2h`, `1d` or `1h 30m` (between 10 seconds and 30 days).", ephemeral=True)
            return
        r = self.bot.reminders.add(user_id=interaction.user.id, channel_id=interaction.channel_id or 0, text=str(what), seconds=seconds)
        if r is None:
            await interaction.response.send_message(f"You already have {MAX_PER_USER} letters waiting. See `/remind list` to tidy them.", ephemeral=True)
            return
        embed = new_embed(
            title="⏳  It is written",
            description=f"I will deliver this to you {self.bot.reminders.when_phrase(r)}:\n> {neutralize_mentions(r.text)}",
            color=Palette.MINT, avatar_url=self.bot.responder.avatar_url,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @remind.command(name="list", description="See and cancel your waiting reminders")
    async def remind_list(self, interaction: discord.Interaction) -> None:
        view = RemindList(self.bot, interaction.user.id)
        await interaction.response.send_message(embed=view.embed(), view=view if view.children else discord.utils.MISSING, ephemeral=True)

    @tasks.loop(seconds=15)
    async def deliver_reminders(self) -> None:
        for r in self.bot.reminders.due():
            try:
                await self._deliver_reminder(r)
            except Exception:
                log.exception("Could not deliver reminder %s", r.id)
            finally:
                self.bot.reminders.complete(r.id)

    @deliver_reminders.before_loop
    async def _before_reminders(self) -> None:
        await self.bot.wait_until_ready()

    async def _deliver_reminder(self, r: Reminder) -> None:
        embed = new_embed(
            title="📬  A letter from your past self",
            description=f"You asked me to remind you <t:{int(r.created)}:R>:\n\n> {neutralize_mentions(r.text)}",
            color=Palette.LILAC, avatar_url=self.bot.responder.avatar_url,
        )
        try:
            user = await self.bot.fetch_user(r.user_id)
            await user.send(embed=embed)
            return
        except discord.HTTPException:
            pass  # DMs closed: try the channel it was written in
        channel = self.bot.get_channel(r.channel_id)
        if channel is not None and hasattr(channel, "send"):
            await channel.send(content=f"<@{r.user_id}>", embed=embed, allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=r.user_id)]))  # type: ignore[union-attr]

    # ------------------------------------------------------------------ /gamenight
    @app_commands.command(name="gamenight", description="Organise a game night with a sign-up card, waitlist and a ping at start time")
    @app_commands.guild_only()
    @app_commands.describe(
        game="What are you playing?", when="When, in your own words (e.g. 'tonight 9 PM')",
        slots="How many players? (2-25)", starts_in="Optional: how long from now, e.g. 2h — adds a countdown and a ping at start",
        note="Optional: rules, platform, voice channel…",
    )
    async def gamenight(
        self, interaction: discord.Interaction, game: app_commands.Range[str, 2, 60], when: app_commands.Range[str, 2, 60],
        slots: app_commands.Range[int, 2, 25] = 5, starts_in: app_commands.Range[str, 0, 20] = "", note: app_commands.Range[str, 0, 200] = "",
    ) -> None:
        starts_at = 0.0
        if starts_in:
            seconds = parse_duration(str(starts_in))
            if seconds is None or seconds < 60 or seconds > 14 * 86400:
                await interaction.response.send_message("I could not read `starts_in`. Try `45m`, `2h` or `1d` (1 minute to 14 days).", ephemeral=True)
                return
            starts_at = time.time() + seconds
        night = self.bot.gamenights.create(
            host_id=interaction.user.id, host_name=interaction.user.display_name, game=str(game), when_text=str(when),
            slots=int(slots), note=str(note), channel_id=interaction.channel_id or 0, starts_at=starts_at,
        )
        if night is None:
            await interaction.response.send_message("You already host 3 open game nights. Let one finish (or cancel it) first.", ephemeral=True)
            return
        await interaction.response.send_message(embed=gamenight_embed(night, self.bot.responder.avatar_url), view=night_view(night), allowed_mentions=NO_MENTIONS)
        message = await interaction.original_response()
        self.bot.gamenights.set_message(night.id, message.id)

    @tasks.loop(seconds=30)
    async def run_game_nights(self) -> None:
        starting, closing = self.bot.gamenights.tick()
        for g in starting:
            channel = self.bot.get_channel(g.channel_id)
            if channel is None or not g.players:
                continue
            mentions = " ".join(f"<@{u}>" for u in g.players)
            try:
                await channel.send(  # type: ignore[union-attr]
                    f"🎮 **{g.game}** is starting now!\n{mentions}",
                    allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=u) for u in g.players]),
                )
            except discord.HTTPException:
                log.info("Could not announce game night %s", g.id)
        for g in closing:
            await self._edit_night_message(g)

    async def _edit_night_message(self, g: GameNight) -> None:
        channel = self.bot.get_channel(g.channel_id)
        if channel is None or not g.message_id:
            return
        try:
            message = await channel.fetch_message(g.message_id)  # type: ignore[union-attr]
            await message.edit(embed=gamenight_embed(g, self.bot.responder.avatar_url), view=None)
        except discord.HTTPException:
            pass

    @run_game_nights.before_loop
    async def _before_nights(self) -> None:
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------------ weekly letter
    @tasks.loop(minutes=10)
    async def weekly_letter(self) -> None:
        try:
            await self.maybe_post_weekly()
        except Exception:
            log.exception("The weekly letter failed")

    @weekly_letter.before_loop
    async def _before_weekly(self) -> None:
        await self.bot.wait_until_ready()

    async def maybe_post_weekly(self, *, now: datetime | None = None, force: bool = False) -> bool:
        rt = self.bot.runtime
        channel_id = int(rt.get("digest_channel_id") or 0)
        if not channel_id:
            return False
        now = now or datetime.now(timezone.utc)
        week = f"{now.isocalendar().year}-W{now.isocalendar().week:02d}"
        if not force and (now.weekday() != int(rt.get("digest_weekday")) or now.hour < int(rt.get("digest_hour")) or rt.get("last_digest_week") == week):
            return False
        channel = self.bot.get_channel(channel_id)
        if channel is None or not hasattr(channel, "send"):
            return False

        since = now.timestamp() - 7 * 86400
        letters = self.bot.letters.delivered_since(since)
        nights = self.bot.gamenights.hosted_since(since)
        stats = f"This week's theme: {theme_for_week(now.isocalendar().week)}. Letters delivered this week: {letters}. Game nights hosted this week: {nights}."
        text = await self.bot.responder.write(WEEKLY_PROMPT, stats, max_tokens=300) or random.choice(WEEKLY_FALLBACKS)
        embed = new_embed(
            title="💌  The Weekly Letter",
            description=truncate(neutralize_mentions(text), 700),
            color=Palette.LILAC, avatar_url=self.bot.responder.avatar_url,
            footer_extra=f"Week {now.isocalendar().week}",
        )
        embed.add_field(name="✉️ Letters delivered", value=f"`{letters}`", inline=True)
        embed.add_field(name="🎮 Game nights", value=f"`{nights}`", inline=True)
        await channel.send(embed=embed, allowed_mentions=NO_MENTIONS)  # type: ignore[union-attr]
        rt.set("last_digest_week", week)
        book = self.bot.get_cog("MemoryBookCog")
        if book is not None:  # the Memory Book page follows the letter; its failure must never undo the letter
            try:
                await book.post_weekly_page(channel, now)  # type: ignore[attr-defined]
            except Exception:
                log.exception("The Memory Book page failed")
        return True


async def setup(bot) -> None:
    await bot.add_cog(CommunityCog(bot))
