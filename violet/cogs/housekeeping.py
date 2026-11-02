"""Backups of the data folder, and the command-usage counters (/backup, /usage)."""
from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands, tasks

from ..evergarden.backup import list_backups, make_backup
from ..store import data_dir

log = logging.getLogger("violet.housekeeping")


class HousekeepingCog(commands.Cog):
    backup = app_commands.Group(name="backup", description="Copies of everything I have saved", default_permissions=discord.Permissions(manage_guild=True), guild_only=True)

    def __init__(self, bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        hours = self.bot.settings.server.backup_hours
        if hours > 0:
            self.auto_backup.change_interval(hours=hours)
            self.auto_backup.start()

    async def cog_unload(self) -> None:
        self.auto_backup.cancel()

    # ------------------------------------------------------------------ counting
    @commands.Cog.listener()
    async def on_app_command_completion(self, interaction: discord.Interaction, command) -> None:
        try:
            self.bot.usage.record(command.qualified_name)
        except Exception:  # a counter must never break a command
            log.debug("Could not count a command", exc_info=True)

    @app_commands.command(name="usage", description="Staff: which commands are used, and which nobody touches")
    @app_commands.describe(days="Look back this many days (default 30)")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def usage(self, interaction: discord.Interaction, days: app_commands.Range[int, 1, 60] = 30) -> None:
        bot = self.bot
        stats = bot.usage
        known = sorted({c.qualified_name for c in bot.tree.walk_commands() if isinstance(c, app_commands.Command)})
        top = stats.top(days, 12)
        quiet = stats.quiet(known, days)
        embed = bot.theme.embed("info", title=f"📈  Usage — last {days} days")
        def label(name: str) -> str:
            return f"💬 {name.removeprefix('chat:')} replies" if name.startswith("chat:") else f"/{name}"

        embed.description = "\n".join(f"`{n:>4}`  {label(name)}" for name, n in top) or "_Nothing counted yet. Counting started when this version began running._"
        embed.add_field(name=f"😴 Not used in {days} days ({len(quiet)} of {len(known)} commands)", value=(", ".join(f"`/{q}`" for q in quiet) or "None: everything was used")[:1000], inline=False)
        embed.add_field(name="How to read this", value="A quiet command is a **candidate** for removal or a rename, not a verdict: a staff tool may simply be rarely needed. Wait at least two weeks before deciding.", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ------------------------------------------------------------------ backups
    @tasks.loop(hours=24)
    async def auto_backup(self) -> None:
        try:
            path = await asyncio.to_thread(make_backup, data_dir(), keep=self.bot.settings.server.backup_keep)
            if path:
                log.info("💾 Backup written: %s", path.name)
        except Exception:
            log.exception("The automatic backup failed")

    @auto_backup.before_loop
    async def _before_backup(self) -> None:
        await self.bot.wait_until_ready()
        await asyncio.sleep(120)  # let the bot settle first

    @backup.command(name="now", description="Make a backup right now")
    async def backup_now(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        path = await asyncio.to_thread(make_backup, data_dir(), keep=self.bot.settings.server.backup_keep)
        kept = list_backups(data_dir())
        if path is None:
            await interaction.edit_original_response(embed=self.bot.theme.embed("info", description="There is nothing to back up yet."))
            return
        await self.bot.modlog.log("BACKUP", moderator=f"<@{interaction.user.id}>", target="Data folder", reason=f"Manual backup `{path.name}`")
        await interaction.edit_original_response(embed=self.bot.theme.embed(
            "success", title="💾  Backup saved",
            description=f"`{path.name}`\nI keep the newest **{self.bot.settings.server.backup_keep}** ({len(kept)} stored now).\n\n"
            "These copies live next to the data on the same host. To keep one safely elsewhere, use `/backup download`.",
        ))

    @backup.command(name="download", description="Make a fresh backup and send it to you privately")
    async def backup_download(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        path = await asyncio.to_thread(make_backup, data_dir(), keep=self.bot.settings.server.backup_keep)
        if path is None:
            await interaction.edit_original_response(embed=self.bot.theme.embed("info", description="There is nothing to back up yet."))
            return
        await self.bot.modlog.log("BACKUP", moderator=f"<@{interaction.user.id}>", target="Data folder", reason=f"Backup `{path.name}` downloaded")
        await interaction.edit_original_response(
            embed=self.bot.theme.embed("success", title="💾  Your backup", description="Only you can see this message. The file holds members' letters and settings: **keep it private**."),
            attachments=[discord.File(path)],
        )


async def setup(bot) -> None:
    await bot.add_cog(HousekeepingCog(bot))
