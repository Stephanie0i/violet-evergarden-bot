"""/letter (the signature feature) and /letterbox."""
from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands, tasks

from ..letters import OCCASIONS, TONES
from ..letters_ui import DraftState, DraftView, LetterboxView, plain_notice, write_letter

log = logging.getLogger("violet.letters")

OCCASION_CHOICES = [app_commands.Choice(name=f"{emoji} {label}", value=key) for key, (label, emoji, _c, _p) in OCCASIONS.items() if key != "reply"]
TONE_CHOICES = [app_commands.Choice(name=name, value=key) for key, (name, _d) in TONES.items()]


class LettersCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.purge.start()

    async def cog_unload(self) -> None:
        self.purge.cancel()

    @tasks.loop(hours=6)
    async def purge(self) -> None:
        try:
            gone = self.bot.letters.purge_expired(self.bot.settings.letter_retention_days)
            if gone:
                log.info("Burned %d expired letter(s)", len(gone))
        except Exception:
            log.exception("Letter housekeeping failed")

    @purge.before_loop
    async def _before_purge(self) -> None:
        await self.bot.wait_until_ready()

    @app_commands.command(name="letter", description="Violet ghostwrites a heartfelt letter, seals it in an envelope and delivers it")
    @app_commands.guild_only()
    @app_commands.describe(
        to="Who is the letter for?",
        occasion="What is it about?",
        in_your_words="Optional: say it your way — Violet shapes your words, she never replaces them",
        tone="Optional: the style of the letter",
    )
    @app_commands.choices(occasion=OCCASION_CHOICES, tone=TONE_CHOICES)
    async def letter(
        self,
        interaction: discord.Interaction,
        to: discord.Member,
        occasion: app_commands.Choice[str],
        in_your_words: app_commands.Range[str, 0, 500] = "",
        tone: app_commands.Choice[str] | None = None,
    ) -> None:
        bot = self.bot
        if to.bot:
            await interaction.response.send_message(embed=plain_notice("Bots cannot read letters — choose a person.", bot=bot), ephemeral=True)
            return
        if bot.letters.sent_today(interaction.user.id) >= bot.settings.letters_per_day:
            await interaction.response.send_message(
                embed=plain_notice(f"You have already sent {bot.settings.letters_per_day} letters today. The post office will open again for you tomorrow.", bot=bot), ephemeral=True
            )
            return
        verdict = bot.responder.begin(interaction.user.id)
        if not verdict.ok:
            await interaction.response.send_message(embed=bot.responder.throttle_embed(verdict), ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        draft = DraftState(
            sender_id=interaction.user.id,
            sender_name=interaction.user.display_name,
            recipient_id=to.id,
            recipient_name=to.display_name,
            occasion=occasion.value,
            tone=tone.value if tone else "heartfelt",
            details=str(in_your_words).strip(),
            channel_id=interaction.channel_id or 0,
            guild_id=interaction.guild_id or 0,
        )
        if not await write_letter(bot, draft):
            bot.responder.guard.refund(interaction.user.id)
        view = DraftView(bot, draft)
        view.channel = interaction.channel
        await interaction.followup.send(**view.payload(), ephemeral=True)

    @app_commands.command(name="letterbox", description="Read the letters you received, and manage the ones you sent")
    async def letterbox(self, interaction: discord.Interaction) -> None:
        view = LetterboxView(self.bot, interaction.user.id)
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)
        view.message = await interaction.original_response()


async def setup(bot) -> None:
    await bot.add_cog(LettersCog(bot))
