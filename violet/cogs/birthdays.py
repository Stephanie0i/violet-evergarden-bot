"""/birthday — members opt in with a day and a month; once a day I wish the celebrants a happy birthday."""
from __future__ import annotations

import logging
import random
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from ..persona import BIRTHDAY_AR, BIRTHDAY_EN

log = logging.getLogger("violet.birthdays")
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def pretty(day: int, month: int) -> str:
    return f"{day} {MONTHS[month - 1]}"


class BirthdayCog(commands.Cog):
    birthday = app_commands.Group(name="birthday", description="Let me wish you a happy birthday", guild_only=True)

    def __init__(self, bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.daily.start()

    async def cog_unload(self) -> None:
        self.daily.cancel()

    # ------------------------------------------------------------------ commands
    @birthday.command(name="set", description="Tell me your birthday (day and month only, never the year)")
    @app_commands.describe(day="Day of the month", month="Month")
    @app_commands.choices(month=[app_commands.Choice(name=name, value=i + 1) for i, name in enumerate(MONTHS)])
    async def birthday_set(self, interaction: discord.Interaction, day: app_commands.Range[int, 1, 31], month: app_commands.Choice[int]) -> None:
        theme, store = self.bot.theme, self.bot.birthdays
        if not store.set(interaction.user.id, day, month.value):
            await interaction.response.send_message(embed=theme.embed("danger", description=f"❌ {day} {month.name} is not a real date. Try again?"), ephemeral=True)
            return
        server = self.bot.server_settings(interaction.guild.id) if interaction.guild else self.bot.settings.server
        channel = server.birthday_channel_id
        where = f"in <#{channel}>, where everyone can see it" if channel else "in the server (staff have not chosen a birthday channel yet, so I will keep it safe until they do)"
        await interaction.response.send_message(
            embed=theme.embed("success", title="🎂  Written down", description=f"I will wish you a happy birthday on **{pretty(day, month.value)}** {where}.\nI only keep the day and the month. Change it any time with this command, or erase it with `/birthday remove`."),
            ephemeral=True,
        )

    @birthday.command(name="remove", description="Forget my birthday")
    async def birthday_remove(self, interaction: discord.Interaction) -> None:
        done = self.bot.birthdays.remove(interaction.user.id)
        text = "🕊️ Done. I have forgotten your birthday." if done else "I did not have a birthday for you."
        await interaction.response.send_message(embed=self.bot.theme.embed("success" if done else "info", description=text), ephemeral=True)

    @birthday.command(name="upcoming", description="Whose birthday is next?")
    async def birthday_upcoming(self, interaction: discord.Interaction) -> None:
        rows = self.bot.birthdays.upcoming(self._today(), 8)
        if not rows:
            text = "Nobody has told me their birthday yet. Be the first with `/birthday set`!"
        else:
            text = "\n".join(f"🎂 **{pretty(d.day, d.month)}** — <@{uid}>" for d, uid in rows)
        await interaction.response.send_message(embed=self.bot.theme.embed("primary", title="🎂  Coming up", description=text), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    # ------------------------------------------------------------------ the daily wish
    def _now_local(self) -> datetime:
        return datetime.now(timezone.utc) + timedelta(hours=self.bot.settings.server.birthday_utc_offset)

    def _today(self):
        return self._now_local().date()

    @tasks.loop(minutes=10)
    async def daily(self) -> None:
        try:
            await self.wish(self._now_local())
        except Exception:
            log.exception("The birthday wishes failed")

    @daily.before_loop
    async def _before_daily(self) -> None:
        await self.bot.wait_until_ready()

    async def wish(self, now_local: datetime) -> bool:
        """Post today's wishes once, after the chosen hour. Returns whether something was posted."""
        configured_guild_id = self.bot.settings.guild_id
        guild = self.bot.get_guild(configured_guild_id) if configured_guild_id else (self.bot.guilds[0] if self.bot.guilds else None)
        s = self.bot.server_settings(guild.id) if guild is not None else self.bot.settings.server
        today = now_local.date()
        if now_local.hour < min(23, s.birthday_hour) or self.bot.birthdays.last_posted == today.isoformat():
            return False
        self.bot.birthdays.mark_posted(today)  # first: a crash must never cause a second round of wishes
        celebrants = self.bot.birthdays.due_on(today)
        if not celebrants or not s.birthday_channel_id:
            return False
        channel = self.bot.get_channel(s.birthday_channel_id) or await self.bot.fetch_channel(s.birthday_channel_id)
        present = []
        for uid in celebrants:
            try:
                await channel.guild.fetch_member(uid)
                present.append(uid)
            except discord.NotFound:
                continue  # left the server
            except discord.HTTPException:
                present.append(uid)
        if not present:
            return False
        rng = random.Random(today.toordinal())  # same wording all day, different tomorrow
        mentions = " ".join(f"<@{u}>" for u in present)
        embed = self.bot.theme.embed(
            "success", title="🎂  Happy birthday!",
            description=f"{rng.choice(BIRTHDAY_EN).format(mention=mentions)}\n\n{rng.choice(BIRTHDAY_AR).format(mention=mentions)}",
        )
        await channel.send(content=mentions, embed=embed, allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=u) for u in present]))
        return True


async def setup(bot) -> None:
    await bot.add_cog(BirthdayCog(bot))
