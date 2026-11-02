"""/notebook — words this community taught Violet. She quotes them back, in her own literal way."""
from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from ..notebook import teach_reply
from ..theme import Palette, new_embed
from ..utils import truncate


def _is_staff(user: discord.abc.User) -> bool:
    return isinstance(user, discord.Member) and user.guild_permissions.manage_guild


class NotebookCog(commands.Cog):
    notebook = app_commands.Group(name="notebook", description="The community's dictionary: words and slang Violet was taught")

    def __init__(self, bot) -> None:
        self.bot = bot

    async def _terms(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        needle = (current or "").casefold()
        entries = [e for e in self.bot.notebook.all() if needle in e.term.casefold()]
        return [app_commands.Choice(name=truncate(e.term, 100), value=e.term) for e in entries[:25]]

    @notebook.command(name="teach", description="Teach Violet what a word or phrase means in this community")
    @app_commands.describe(term="The word or phrase, e.g. gg", meaning="What it means to you, e.g. good game")
    async def teach(self, interaction: discord.Interaction, term: app_commands.Range[str, 2, 40], meaning: app_commands.Range[str, 3, 200]) -> None:
        outcome, entry = self.bot.notebook.add(str(term), str(meaning), interaction.user.id, interaction.user.display_name, is_staff=_is_staff(interaction.user))
        await interaction.response.send_message(teach_reply(outcome, entry), ephemeral=outcome not in ("added", "updated"))

    @notebook.command(name="look", description="See what Violet wrote down about a word")
    @app_commands.describe(term="The word or phrase")
    @app_commands.autocomplete(term=_terms)
    async def look(self, interaction: discord.Interaction, term: app_commands.Range[str, 1, 40]) -> None:
        entry = self.bot.notebook.get(str(term))
        if entry is None:
            await interaction.response.send_message(f"I do not have “{truncate(str(term), 40)}” in my notebook yet. You can teach me with `/notebook teach`.", ephemeral=True)
            return
        embed = new_embed(title=f"📓  {entry.term}", description=entry.meaning, color=Palette.LILAC, avatar_url=self.bot.responder.avatar_url,
                          footer_extra=f"Taught by {entry.by_name or 'a member'}")
        await interaction.response.send_message(embed=embed)

    @notebook.command(name="list", description="Everything Violet has learned from this community")
    async def list_(self, interaction: discord.Interaction) -> None:
        entries = self.bot.notebook.all()
        if not entries:
            await interaction.response.send_message("My notebook is empty. Teach me something with `/notebook teach`, or say “Violet, learn that gg means good game”.", ephemeral=True)
            return
        lines, used = [], 0
        for e in entries:
            line = f"**{truncate(e.term, 40)}** — {truncate(e.meaning, 90)}"
            if used + len(line) > 3600:
                break
            lines.append(line)
            used += len(line) + 1
        more = len(entries) - len(lines)
        body = "\n".join(lines) + (f"\n-# …and {more} more. Use `/notebook look` for a single word." if more > 0 else "")
        embed = new_embed(title="📓  Violet's notebook", description=body, color=Palette.LILAC, avatar_url=self.bot.responder.avatar_url,
                          footer_extra=f"{len(entries)} entries")
        await interaction.response.send_message(embed=embed)

    @notebook.command(name="forget", description="Remove an entry you taught (moderators can remove any)")
    @app_commands.describe(term="The word or phrase to remove")
    @app_commands.autocomplete(term=_terms)
    async def forget(self, interaction: discord.Interaction, term: app_commands.Range[str, 1, 40]) -> None:
        outcome = self.bot.notebook.forget(str(term), interaction.user.id, is_staff=_is_staff(interaction.user))
        message = {
            "removed": f"I crossed out “{truncate(str(term), 40)}”.",
            "missing": "I do not have that word in my notebook.",
            "denied": "Only the member who taught me that word, or a moderator, can remove it.",
        }[outcome]
        await interaction.response.send_message(message, ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(NotebookCog(bot))
