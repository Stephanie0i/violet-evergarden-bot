"""/roles — staff choose the one role members may ask for, and post the request portal."""
from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from ..evergarden.roles_ui import RoleSetupView


class RoleRequestsCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @app_commands.command(name="roles", description="Set up the role members can ask for, the staff review channel, and post the portal")
    @app_commands.default_permissions(manage_roles=True)
    @app_commands.guild_only()
    async def roles(self, interaction: discord.Interaction) -> None:
        view = RoleSetupView(self.bot, interaction.guild)  # type: ignore[arg-type]
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(RoleRequestsCog(bot))
