"""/theme — the Theme Studio (colors, banner, logo, welcome and portal texts, status messages)."""
from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from ..evergarden.theme_ui import ThemeView


class ThemeCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @app_commands.command(name="theme", description="Customize the bot's look: colors, banner, logo and texts")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def theme(self, interaction: discord.Interaction) -> None:
        view = ThemeView(self.bot, interaction.user.id)
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(ThemeCog(bot))
