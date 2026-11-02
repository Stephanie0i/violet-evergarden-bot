"""The Memory Book: react with ⭐ to any message and Violet keeps the moment. Once a week she writes a page about them.

Privacy: only a short excerpt is kept; it disappears when the original message is deleted, when every ⭐ is taken
away, or when its author (or a moderator) removes it with /memorybook forget. Staff can switch the feature off."""
from __future__ import annotations

import logging
import random
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from ..memorybook import moment_field
from ..persona import BOOK_FALLBACKS, BOOK_PROMPT
from ..theme import Palette, new_embed
from ..utils import neutralize_mentions, truncate

log = logging.getLogger("violet.memorybook")
NO_MENTIONS = discord.AllowedMentions.none()
STAR = "⭐"
MARK = "📖"  # Violet's own reaction: "I wrote that down"


def _is_staff(user: discord.abc.User) -> bool:
    return isinstance(user, discord.Member) and user.guild_permissions.manage_guild


def _is_nsfw(channel) -> bool:
    check = getattr(channel, "is_nsfw", None)
    return bool(check()) if callable(check) else False


class MemoryBookCog(commands.Cog):
    memorybook = app_commands.Group(name="memorybook", description="The community's keepsakes: moments saved with a ⭐")

    def __init__(self, bot) -> None:
        self.bot = bot

    def _enabled(self) -> bool:
        return bool(self.bot.runtime.get("memory_book"))

    async def _channel(self, channel_id: int):
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                return None
        return channel

    # ------------------------------------------------------------------ the ⭐ reaction
    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        try:
            await self._on_star(payload)
        except Exception:  # a listener must never crash the bot
            log.exception("Could not save a moment")

    async def _on_star(self, payload: discord.RawReactionActionEvent) -> None:
        if str(payload.emoji) != STAR or payload.guild_id is None or not self._enabled():
            return
        me = self.bot.user
        if me is None or payload.user_id == me.id or (payload.member is not None and payload.member.bot):
            return
        channel = await self._channel(payload.channel_id)
        if channel is None or _is_nsfw(channel):
            return
        try:
            message = await channel.fetch_message(payload.message_id)
        except discord.HTTPException:
            return
        if message.author.bot:
            return
        outcome, moment = self.bot.memorybook.save(
            guild_id=payload.guild_id, channel_id=payload.channel_id, message_id=message.id,
            author_id=message.author.id, author_name=message.author.display_name,
            text=message.clean_content, has_media=bool(message.attachments), saver_id=payload.user_id,
        )
        if outcome == "saved":
            try:
                await message.add_reaction(MARK)
            except discord.HTTPException:
                pass  # no permission to react: the moment is still saved

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent) -> None:
        try:
            if str(payload.emoji) != STAR or payload.guild_id is None:
                return
            if self.bot.memorybook.unsave(payload.message_id, payload.user_id) == "removed":
                channel = await self._channel(payload.channel_id)
                me = self.bot.user
                if channel is not None and me is not None:
                    try:
                        await channel.get_partial_message(payload.message_id).remove_reaction(MARK, me)
                    except discord.HTTPException:
                        pass
        except Exception:
            log.exception("Could not update a moment")

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        try:
            self.bot.memorybook.remove_by_message(payload.message_id)  # deleted message: the memory goes with it
        except Exception:
            log.exception("Could not remove a moment")

    # ------------------------------------------------------------------ commands
    def _page_embed(self, title: str, moments, description: str = "", footer: str = "") -> discord.Embed:
        embed = new_embed(title=title, description=description or None, color=Palette.LILAC,
                          avatar_url=self.bot.responder.avatar_url, footer_extra=footer or None)
        for moment in moments:
            name, value = moment_field(moment)
            embed.add_field(name=name, value=value, inline=False)
        return embed

    @memorybook.command(name="recent", description="The latest moments this community saved with a ⭐")
    async def recent(self, interaction: discord.Interaction) -> None:
        moments = self.bot.memorybook.recent(6, interaction.guild_id)
        if not moments:
            await interaction.response.send_message(f"The book is empty. React with {STAR} to a message you want me to keep.", ephemeral=True)
            return
        await interaction.response.send_message(embed=self._page_embed("📖  The Memory Book", moments, footer=f"{len(self.bot.memorybook)} moments kept"))

    @memorybook.command(name="random", description="Open the book at a random page")
    async def random_(self, interaction: discord.Interaction) -> None:
        pool = self.bot.memorybook.recent(300, interaction.guild_id)
        if not pool:
            await interaction.response.send_message(f"The book is empty. React with {STAR} to a message you want me to keep.", ephemeral=True)
            return
        await interaction.response.send_message(embed=self._page_embed("📖  A page from the book", [random.choice(pool)]))

    @memorybook.command(name="forget", description="Remove a moment from the book (its author, whoever saved it, or a moderator)")
    @app_commands.describe(moment_id="The code shown under the moment, e.g. a1b2c3")
    async def forget(self, interaction: discord.Interaction, moment_id: app_commands.Range[str, 3, 12]) -> None:
        outcome = self.bot.memorybook.remove(str(moment_id), interaction.user.id, is_staff=_is_staff(interaction.user))
        await interaction.response.send_message(
            {"removed": "It is out of the book.", "missing": "I could not find a moment with that code.",
             "denied": "Only the person who wrote it, whoever saved it, or a moderator can remove it."}[outcome],
            ephemeral=True,
        )

    # ------------------------------------------------------------------ the weekly page
    async def post_weekly_page(self, channel, now: datetime | None = None) -> bool:
        """Called right after the weekly letter. Posts nothing if no moment was saved this week."""
        if not self._enabled():
            return False
        now = now or datetime.now(timezone.utc)
        guild_id = getattr(getattr(channel, "guild", None), "id", None)
        moments = self.bot.memorybook.since(now.timestamp() - 7 * 86400, guild_id)
        if not moments:
            return False
        newest = list(reversed(moments))[:5]
        quotes = "\n".join(f"- {m.author_name}: “{truncate(m.text, 140)}”" for m in newest)
        text = await self.bot.responder.write(BOOK_PROMPT, quotes, max_tokens=250) or random.choice(BOOK_FALLBACKS)
        embed = self._page_embed("📖  The Memory Book — this week", newest, description=truncate(neutralize_mentions(text), 600),
                                 footer=f"{len(moments)} moment{'s' if len(moments) != 1 else ''} saved this week")
        await channel.send(embed=embed, allowed_mentions=NO_MENTIONS)
        return True


async def setup(bot) -> None:
    await bot.add_cog(MemoryBookCog(bot))
