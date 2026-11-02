"""Polls and giveaways: the cards, the buttons (they keep working after a restart) and how a finished one is closed."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import discord

from ..utils import truncate
from .engage import bar
from .verification_ui import get_channel, reply

if TYPE_CHECKING:
    from ..bot import VioletBot

log = logging.getLogger("violet.engage")
LETTERS = "ABCDE"


def _ts(seconds: float) -> str:
    return f"<t:{int(seconds)}:R>"


# ============================================================================ polls
def poll_embed(bot: "VioletBot", poll: dict[str, Any], counts: list[int]) -> discord.Embed:
    total = sum(counts)
    closed = bool(poll["closed"])
    lines = []
    for i, option in enumerate(poll["opts"]):
        pct = round(100 * counts[i] / total) if total else 0
        crown = " 🏆" if closed and total and counts[i] == max(counts) else ""
        lines.append(f"**{LETTERS[i]}**  {option}{crown}\n`{bar(counts[i], total)}`  **{counts[i]}** · {pct}%")
    embed = bot.theme.embed("info" if closed else "primary", title=truncate(f"📊  {poll['q']}", 250), description="\n\n".join(lines))
    embed.add_field(name="\u200b", value=(f"🔒 Closed · **{total}** vote(s)" if closed else f"⏳ Ends {_ts(poll['ends'])} · **{total}** vote(s) · you can change your vote"), inline=False)
    embed.add_field(name="Started by", value=f"<@{poll['author']}>", inline=True)
    return embed


def poll_view(poll: dict[str, Any]) -> discord.ui.View | None:
    if poll["closed"]:
        return None
    view = discord.ui.View(timeout=None)
    for i, option in enumerate(poll["opts"]):
        view.add_item(PollVote(poll["id"], i, f"{LETTERS[i]}  {option}"))
    view.add_item(PollEnd(poll["id"]))
    return view


class PollVote(discord.ui.DynamicItem[discord.ui.Button], template=r"poll:v:(?P<id>[0-9a-f]+):(?P<i>\d)"):
    def __init__(self, poll_id: str, index: int, label: str = "Vote") -> None:
        super().__init__(discord.ui.Button(label=truncate(label, 80), style=discord.ButtonStyle.secondary, custom_id=f"poll:v:{poll_id}:{index}", row=0))
        self.poll_id, self.index = poll_id, index

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["id"], int(match["i"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        outcome = bot.polls.vote(self.poll_id, interaction.user.id, self.index)
        poll = bot.polls.get(self.poll_id)
        if outcome == "missing" or poll is None:
            await reply(interaction, bot.theme.embed("danger", description="❌ This poll is not available any more."))
        elif outcome == "closed":
            await reply(interaction, bot.theme.embed("warning", description="🔒 This poll has closed."))
        elif outcome == "same":
            await reply(interaction, bot.theme.embed("info", description="You already picked that one. Pick another letter to change your vote."))
        else:
            await interaction.response.edit_message(embed=poll_embed(bot, poll, bot.polls.tally(self.poll_id)), view=poll_view(poll))
            await interaction.followup.send(embed=bot.theme.embed("success", description=f"{'🔄 Vote changed to' if outcome == 'changed' else '✅ Voted for'} **{LETTERS[self.index]}**."), ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Poll vote failed", exc_info=error)


class PollEnd(discord.ui.DynamicItem[discord.ui.Button], template=r"poll:end:(?P<id>[0-9a-f]+)"):
    def __init__(self, poll_id: str) -> None:
        super().__init__(discord.ui.Button(label="End poll", emoji="🔒", style=discord.ButtonStyle.danger, custom_id=f"poll:end:{poll_id}", row=1))
        self.poll_id = poll_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["id"])

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        poll = bot.polls.get(self.poll_id)
        if poll is None:
            await reply(interaction, bot.theme.embed("danger", description="❌ This poll is not available any more."))
            return
        if interaction.user.id != poll["author"] and not interaction.permissions.manage_messages:
            await reply(interaction, bot.theme.embed("danger", description="❌ Only the person who started the poll, or staff, can end it."))
            return
        bot.polls.close(self.poll_id)
        poll = bot.polls.get(self.poll_id)
        await interaction.response.edit_message(embed=poll_embed(bot, poll, bot.polls.tally(self.poll_id)), view=None)


async def finish_poll(bot: "VioletBot", poll: dict[str, Any]) -> None:
    """Close a poll whose time is up and show the final result on its message."""
    bot.polls.close(poll["id"])
    final = bot.polls.get(poll["id"])
    channel = await get_channel(bot, poll["channel"])
    if channel is None or not poll.get("message"):
        return
    try:
        message = await channel.fetch_message(poll["message"])
        await message.edit(embed=poll_embed(bot, final, bot.polls.tally(poll["id"])), view=None)
    except discord.HTTPException:
        log.info("Could not update the finished poll %s (message deleted?)", poll["id"])


# ============================================================================ giveaways
def giveaway_embed(bot: "VioletBot", gv: dict[str, Any], winners: list[int] | None = None) -> discord.Embed:
    ended = bool(gv["closed"])
    if ended:
        text = (f"🏆 **Winner{'s' if len(winners or []) != 1 else ''}:** " + " ".join(f"<@{w}>" for w in winners)) if winners else "😔 Nobody could be picked: there were no valid entries."
        embed = bot.theme.embed("success" if winners else "info", title=truncate(f"🎉  {gv['prize']}", 250), description=text)
        embed.add_field(name="Entries", value=f"**{len(gv['entries'])}**", inline=True)
    else:
        embed = bot.theme.embed("primary", title=truncate(f"🎉  {gv['prize']}", 250), description="Press **Enter** below for a chance to win!")
        embed.add_field(name="Winners", value=f"**{gv['winners']}**", inline=True)
        embed.add_field(name="Entries", value=f"**{len(gv['entries'])}**", inline=True)
        embed.add_field(name="Ends", value=_ts(gv["ends"]), inline=True)
    embed.add_field(name="Hosted by", value=f"<@{gv['author']}>", inline=True)
    embed.add_field(name="ID", value=f"`{gv['id']}`", inline=True)
    return embed


def giveaway_view(gv: dict[str, Any]) -> discord.ui.View | None:
    if gv["closed"]:
        return None
    view = discord.ui.View(timeout=None)
    for item in (GiveawayEnter(gv["id"]), GiveawayLeave(gv["id"]), GiveawayEnd(gv["id"])):
        view.add_item(item)
    return view


class _GvButton(discord.ui.DynamicItem[discord.ui.Button], template=r"gv:never:(?P<id>[0-9a-f]+)"):
    action, label, emoji, style = "never", "", "", discord.ButtonStyle.secondary

    def __init__(self, gv_id: str) -> None:
        super().__init__(discord.ui.Button(label=self.label, emoji=self.emoji, style=self.style, custom_id=f"gv:{self.action}:{gv_id}"))
        self.gv_id = gv_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["id"])

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Giveaway button failed", exc_info=error)


class GiveawayEnter(_GvButton, template=r"gv:enter:(?P<id>[0-9a-f]+)"):
    action, label, emoji, style = "enter", "Enter", "🎉", discord.ButtonStyle.success

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        outcome = bot.giveaways.enter(self.gv_id, interaction.user.id)
        gv = bot.giveaways.get(self.gv_id)
        if outcome == "missing" or gv is None:
            await reply(interaction, bot.theme.embed("danger", description="❌ This giveaway is not available any more."))
        elif outcome == "closed":
            await reply(interaction, bot.theme.embed("warning", description="🔒 This giveaway has ended."))
        elif outcome == "already":
            await reply(interaction, bot.theme.embed("info", description="🎟️ You are already in. Good luck!"))
        else:
            await interaction.response.edit_message(embed=giveaway_embed(bot, gv), view=giveaway_view(gv))
            await interaction.followup.send(embed=bot.theme.embed("success", description="🎟️ You are in! Good luck!"), ephemeral=True)


class GiveawayLeave(_GvButton, template=r"gv:leave:(?P<id>[0-9a-f]+)"):
    action, label, emoji, style = "leave", "Leave", "🚪", discord.ButtonStyle.secondary

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        gv = bot.giveaways.get(self.gv_id)
        if gv is None or not bot.giveaways.leave(self.gv_id, interaction.user.id):
            await reply(interaction, bot.theme.embed("info", description="You are not in this giveaway."))
            return
        await interaction.response.edit_message(embed=giveaway_embed(bot, gv), view=giveaway_view(gv))
        await interaction.followup.send(embed=bot.theme.embed("info", description="🚪 You left the giveaway."), ephemeral=True)


class GiveawayEnd(_GvButton, template=r"gv:end:(?P<id>[0-9a-f]+)"):
    action, label, emoji, style = "end", "End now", "🔒", discord.ButtonStyle.danger

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        gv = bot.giveaways.get(self.gv_id)
        if gv is None:
            await reply(interaction, bot.theme.embed("danger", description="❌ This giveaway is not available any more."))
            return
        if interaction.user.id != gv["author"] and not interaction.permissions.manage_guild:
            await reply(interaction, bot.theme.embed("danger", description="❌ Only the host, or staff, can end it."))
            return
        await interaction.response.defer()
        await finish_giveaway(bot, gv, interaction=interaction)


async def _still_here(guild: discord.Guild | None, user_id: int) -> bool:
    if guild is None:
        return True
    try:
        await guild.fetch_member(user_id)
        return True
    except discord.NotFound:
        return False
    except discord.HTTPException:
        return True  # when unsure, do not drop a winner


async def draw_valid_winners(bot: "VioletBot", gv_id: str, guild: discord.Guild | None) -> list[int]:
    """Draw, then replace anyone who left the server (a few tries, so it can never loop forever)."""
    gv = bot.giveaways.get(gv_id)
    wanted = gv["winners"] if gv else 1
    valid = [w for w in bot.giveaways.end(gv_id) if await _still_here(guild, w)]
    for _ in range(20):
        if len(valid) >= wanted:
            break
        extra = bot.giveaways.reroll(gv_id, 1)
        if not extra:
            break
        if await _still_here(guild, extra[0]):
            valid.append(extra[0])
    return valid[:wanted]


async def finish_giveaway(bot: "VioletBot", gv: dict[str, Any], *, interaction: discord.Interaction | None = None) -> None:
    channel = await get_channel(bot, gv["channel"])
    guild = getattr(channel, "guild", None)
    winners = await draw_valid_winners(bot, gv["id"], guild)
    final = bot.giveaways.get(gv["id"])
    embed = giveaway_embed(bot, final, winners)
    try:
        if interaction is not None:
            await interaction.edit_original_response(embed=embed, view=None)
        elif channel is not None and gv.get("message"):
            await (await channel.fetch_message(gv["message"])).edit(embed=embed, view=None)
    except discord.HTTPException:
        log.info("Could not update the finished giveaway %s", gv["id"])
    await announce_winners(bot, final, winners, channel)


async def announce_winners(bot: "VioletBot", gv: dict[str, Any], winners: list[int], channel) -> None:
    if channel is None or not winners:
        return
    text = f"🎉 Congratulations {' '.join(f'<@{w}>' for w in winners)}! You won **{truncate(gv['prize'], 200)}**!"
    try:
        target = channel.get_partial_message(gv["message"]) if gv.get("message") else None
        mentions = discord.AllowedMentions(users=[discord.Object(id=w) for w in winners])
        if target is not None:
            await target.reply(text, allowed_mentions=mentions)
        else:
            await channel.send(text, allowed_mentions=mentions)
    except discord.HTTPException:
        log.info("Could not announce the giveaway winners")


DYNAMIC_ITEMS = (PollVote, PollEnd, GiveawayEnter, GiveawayLeave, GiveawayEnd)
