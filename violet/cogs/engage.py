"""/poll and /giveaway: simple, staff-run, and they survive restarts."""
from __future__ import annotations

import logging
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from ..evergarden.engage import split_options
from ..evergarden.engage_ui import announce_winners, finish_giveaway, finish_poll, giveaway_embed, giveaway_view, poll_embed, poll_view
from ..evergarden.ui import parse_duration
from ..utils import neutralize_mentions

log = logging.getLogger("violet.engage")
MIN_SECONDS, MAX_SECONDS = 60, 14 * 86400


class EngageCog(commands.Cog):
    poll = app_commands.Group(name="poll", description="Quick polls with buttons", default_permissions=discord.Permissions(manage_messages=True), guild_only=True)
    giveaway = app_commands.Group(name="giveaway", description="Giveaways with an Enter button", default_permissions=discord.Permissions(manage_guild=True), guild_only=True)

    def __init__(self, bot) -> None:
        self.bot = bot
        self._ticks = 0

    async def cog_load(self) -> None:
        self.tick.start()

    async def cog_unload(self) -> None:
        self.tick.cancel()

    @staticmethod
    def _seconds(text: str) -> int | None:
        seconds = parse_duration(text)
        return seconds if seconds and MIN_SECONDS <= seconds <= MAX_SECONDS else None

    async def _complain(self, interaction: discord.Interaction, text: str) -> None:
        await interaction.response.send_message(embed=self.bot.theme.embed("danger", description=f"❌ {text}"), ephemeral=True)

    # ------------------------------------------------------------------ polls
    @poll.command(name="start", description="Start a poll with 2 to 5 choices")
    @app_commands.describe(question="What do you want to ask?", options="2 to 5 choices separated by ;  for example: Pizza; Burgers; Sushi", duration="How long it stays open, e.g. 2h or 1d (default 1 day)")
    async def poll_start(self, interaction: discord.Interaction, question: app_commands.Range[str, 3, 200], options: app_commands.Range[str, 3, 400], duration: str = "1d") -> None:
        choices = [neutralize_mentions(o) for o in split_options(options)]
        if not 2 <= len(choices) <= 5:
            await self._complain(interaction, "Give me **2 to 5** choices separated by `;`, for example `Pizza; Burgers; Sushi`.")
            return
        seconds = self._seconds(duration)
        if seconds is None:
            await self._complain(interaction, "The duration must be between **1 minute** and **14 days**, for example `30m`, `2h` or `1d`.")
            return
        poll = self.bot.polls.create(neutralize_mentions(question), choices, channel_id=interaction.channel_id or 0, author_id=interaction.user.id, ends_at=time.time() + seconds)
        await interaction.response.send_message(embed=poll_embed(self.bot, poll, [0] * len(choices)), view=poll_view(poll))
        self.bot.polls.attach_message(poll["id"], (await interaction.original_response()).id)

    # ------------------------------------------------------------------ giveaways
    @giveaway.command(name="start", description="Start a giveaway")
    @app_commands.describe(prize="What can be won?", duration="How long it stays open, e.g. 1d or 3h", winners="How many winners (1-10)")
    async def giveaway_start(self, interaction: discord.Interaction, prize: app_commands.Range[str, 2, 150], duration: str = "1d", winners: app_commands.Range[int, 1, 10] = 1) -> None:
        seconds = self._seconds(duration)
        if seconds is None:
            await self._complain(interaction, "The duration must be between **1 minute** and **14 days**, for example `30m`, `2h` or `1d`.")
            return
        gv = self.bot.giveaways.create(neutralize_mentions(prize), winners, channel_id=interaction.channel_id or 0, author_id=interaction.user.id, ends_at=time.time() + seconds)
        await interaction.response.send_message(embed=giveaway_embed(self.bot, gv), view=giveaway_view(gv))
        self.bot.giveaways.attach_message(gv["id"], (await interaction.original_response()).id)

    @giveaway.command(name="reroll", description="Pick a new winner for a finished giveaway")
    @app_commands.describe(giveaway_id="The ID shown on the giveaway card")
    async def giveaway_reroll(self, interaction: discord.Interaction, giveaway_id: str) -> None:
        gv = self.bot.giveaways.get(giveaway_id.strip().lower())
        if gv is None or not gv["closed"]:
            await self._complain(interaction, "I can only reroll a giveaway that has already ended. Check the ID on its card.")
            return
        await interaction.response.defer(ephemeral=True)
        fresh: list[int] = []
        for _ in range(20):  # skip people who have left the server
            drawn = self.bot.giveaways.reroll(gv["id"], 1)
            if not drawn:
                break
            if await self._present(interaction.guild, drawn[0]):
                fresh = drawn
                break
        if not fresh:
            await interaction.edit_original_response(embed=self.bot.theme.embed("warning", description="⚠️ There is nobody left to pick: everyone who entered has already won, or left."))
            return
        await announce_winners(self.bot, gv, fresh, interaction.channel)
        await interaction.edit_original_response(embed=self.bot.theme.embed("success", description=f"✅ New winner: <@{fresh[0]}>"))

    @staticmethod
    async def _present(guild: discord.Guild | None, user_id: int) -> bool:
        try:
            if guild is not None:
                await guild.fetch_member(user_id)
            return True
        except discord.NotFound:
            return False
        except discord.HTTPException:
            return True

    # ------------------------------------------------------------------ closing what is finished
    @tasks.loop(seconds=30)
    async def tick(self) -> None:
        for poll in self.bot.polls.due():
            try:
                await finish_poll(self.bot, poll)
            except Exception:
                log.exception("Could not finish poll %s", poll.get("id"))
        for gv in self.bot.giveaways.due():
            try:
                await finish_giveaway(self.bot, gv)
            except Exception:
                log.exception("Could not finish giveaway %s", gv.get("id"))
        self._ticks += 1
        if self._ticks % 240 == 0:  # about every two hours
            self.bot.polls.prune()
            self.bot.giveaways.prune()

    @tick.before_loop
    async def _before_tick(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot) -> None:
    await bot.add_cog(EngageCog(bot))
