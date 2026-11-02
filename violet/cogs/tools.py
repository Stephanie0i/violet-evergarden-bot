"""/troubleshoot — a structured plan for a technical problem, with optional screenshot."""
from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from ..responder import Request
from ..views import AnswerView
from ..vision import pick_images

NO_MENTIONS = discord.AllowedMentions.none()


class ToolsCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @app_commands.command(name="troubleshoot", description="Describe a gaming, PC or phone problem (a screenshot helps) and get a careful plan")
    @app_commands.describe(
        subject="The device or game (e.g. 'RTX 3060 laptop', 'Elden Ring', 'Galaxy S21')",
        problem="What is happening? Include error messages and what you already tried",
        screenshot="Optional: a screenshot of the error or settings",
    )
    async def troubleshoot(
        self,
        interaction: discord.Interaction,
        subject: app_commands.Range[str, 2, 100],
        problem: app_commands.Range[str, 5, 800],
        screenshot: discord.Attachment | None = None,
    ) -> None:
        responder = self.bot.responder
        verdict = responder.begin(interaction.user.id)
        if not verdict.ok:
            await interaction.response.send_message(embed=responder.throttle_embed(verdict), ephemeral=True)
            return

        await interaction.response.defer(thinking=True)
        images = tuple(pick_images([screenshot])) if screenshot else ()
        request = Request(
            kind="troubleshoot",
            user_id=interaction.user.id,
            channel_id=interaction.channel_id or 0,
            prompt=f"Subject: {subject}\nProblem: {problem}",
            topic="pc",
            subject=str(subject),
            images=images,
        )
        reply = await responder.generate(request)

        async def redo(mode: str):
            return await responder.generate(request, mode=mode)

        view = (
            AnswerView(self.bot, redo, owner_id=interaction.user.id, owner_name=interaction.user.display_name)
            if reply.ok
            else discord.utils.MISSING
        )
        message = await interaction.followup.send(embed=reply.embed, view=view, wait=True, allowed_mentions=NO_MENTIONS)
        if reply.ok:
            view.message = message


async def setup(bot) -> None:
    await bot.add_cog(ToolsCog(bot))
