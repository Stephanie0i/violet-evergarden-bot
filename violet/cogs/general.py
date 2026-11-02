"""/help (with the Server care page) and the rotating status."""
from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands, tasks

from ..persona import STATUSES
from ..theme import Palette, add_field, new_embed

log = logging.getLogger("violet.general")


def _themed_help(theme, page: str, avatar_url: str | None, name: str) -> discord.Embed:
    """The help page, wearing the server's theme (brand footer everywhere; banner and logo on the cover)."""
    embed = _help_embed(page, avatar_url, name)
    t = theme.current
    embed.set_footer(text=t.footer_line)
    if page == "overview":
        if t.logo_url:
            embed.set_thumbnail(url=t.logo_url)
        theme.with_banner(embed)
    return embed


def _help_embed(page: str, avatar_url: str | None, name: str) -> discord.Embed:
    if page == "talk":
        embed = new_embed(title="💬 Talking to me", color=Palette.INDIGO, avatar_url=avatar_url)
        embed.description = (
            f"No commands needed. Just speak to me like to any member:\n"
            f"◈ **Say my name:** “{name}, why does my game stutter?”\n"
            f"◈ **Tag me** or **reply to one of my messages**.\n"
            f"◈ After I answer, you can keep talking — I will follow the conversation until someone else joins in.\n"
            f"◈ **Attach a screenshot** of an error or a settings page and I will read it.\n\n"
            f"◈ I try to notice what you actually want: venting, good news, boredom, a decision to make. Just say it as it is.\n"
            f"◈ Arabic, French, English or a mix, even Arabic written in Latin letters: write however you like.\n\n"
            f"I answer in plain words, and use a card only when it truly helps (steps, comparisons, recommendations, fact sheets).\n"
            f"I look up current prices, requirements and release news when I am unsure. Say “{name}, remember that I play on PC” and I will keep a note — see `/memory`."
        )
        return embed
    if page == "letters":
        embed = new_embed(title="✒️ Letters — my true craft", color=Palette.LILAC, avatar_url=avatar_url)
        embed.description = (
            "Tell me who it is for and what you wish to say, in your own words. I shape them into a letter and show it to you first.\n\n"
            "◈ **Tone:** heartfelt, playful, formal, poetic, or short & sweet.\n"
            "◈ **Edit by hand, rewrite, or send anonymously.**\n"
            "◈ **Delivery:** an envelope in the channel (only they can open it) or a private message.\n"
            "◈ They can **write back**, **keep** it in their letterbox, **burn** it, or report it.\n\n"
            "Use `/letter` to write and `/letterbox` to read what you received or take back an unopened letter. "
            "Letters nobody keeps are burned after a while, and I never invent memories you did not give me."
        )
        return embed
    if page == "tools":
        embed = new_embed(title="🧰 Little helpers", color=Palette.SKY, avatar_url=avatar_url)
        add_field(embed, "🩺 /troubleshoot", "A careful plan for a game, PC or phone problem. Add a screenshot if you have one.")
        add_field(embed, "🎮 /gamenight", "A sign-up card with Join / Maybe / Leave, a waitlist, and a ping when it starts.")
        add_field(embed, "⏳ /remind add · list", "I will write to you later — a reminder delivered as a letter to your future self. You can also say “remind me in 2h to …”.")
        add_field(embed, "📔 /memory — yours, private", "See, edit or erase everything I remember about **you**.")
        add_field(embed, "📓 /notebook — the community's dictionary", "Teach me what a word means here (“Violet, learn that gg means good game”). I will use it when it comes up.")
        add_field(embed, "📖 /memorybook — the community's keepsakes", "React with ⭐ to any message and I keep the moment. Once a week I write a page about them.")
        add_field(embed, "🎂 /birthday", "Tell me your day and month (never the year) and I will wish you a happy birthday in front of everyone.")
        return embed
    if page == "care":
        embed = new_embed(title="🛡️ Looking after the server", color=Palette.LILAC, avatar_url=avatar_url)
        add_field(embed, "🌸 Everyone", "Write your **letter of introduction** with the button in the verification channel, and ask for the special role from the **role portal**. Staff read both and answer.")
        add_field(embed, "🛡️ Staff", "`/admin` — warn, timeout, kick, ban, clear messages, unban\n`/roles` — choose the one role members can ask for, post the portal\n`/verify-setup` — post the verification portal\n`/poll` · `/giveaway` — polls and giveaways with buttons\n`/theme` — colors, banner, logo, texts, status messages\n`/setup-check` — am I set up correctly?\n`/backup` · `/usage` · `/health` — copies, which commands are used, how I am doing\n`/join-vc` — reconnect the 24/7 voice channel")
        add_field(embed, "🤖 Automatic", "Welcome cards • verification review • role requests • invite & word filter • spam, mass-ping and raid protection • warnings that escalate • 24/7 voice • daily backups • staff log")
        return embed
    if page == "limits":
        embed = new_embed(title="🕯️ Good manners & limits", color=Palette.GOLD, avatar_url=avatar_url)
        embed.description = (
            "◈ A short pause between questions keeps her available for everyone.\n"
            "◈ I cannot help with piracy, cheats, hacking, or harming others.\n"
            "◈ I can be wrong, especially about very recent things. For purchases and risky repairs, confirm with official sources.\n"
            "◈ I remember our recent chat for a few minutes only. Anything longer-term is what *you* chose to tell me in `/memory`."
        )
        return embed

    embed = new_embed(
        title="✒️ Violet Evergarden — Auto Memory Doll",
        description=(
            "Hi, I'm Violet: an AI who lives in this server. I know a fair bit about **games, hardware, phones and stories**, "
            "I write letters for people who find the words hard, and I like keeping people company. Talk to me like a member: "
            "tell me about your day, ask for help, or ask me for something fun."
        ),
        color=Palette.INDIGO,
        avatar_url=avatar_url,
    )
    add_field(embed, "💬 Talk", f"Say “{name}, …”, tag me, or reply to me.", inline=True)
    add_field(embed, "✒️ Write", "`/letter` — I ghostwrite it, you send it.", inline=True)
    add_field(embed, "🎮 Gather", "`/gamenight` · `/remind` · `/troubleshoot` · `/birthday`", inline=True)
    add_field(embed, "🛡️ Server care", "Verification, role requests, moderation and the 24/7 lounge — see the **Server care** page.", inline=False)
    return embed


class HelpView(discord.ui.View):
    def __init__(self, avatar_url: str | None, name: str, theme) -> None:
        super().__init__(timeout=300)
        self.avatar_url, self.name, self.theme = avatar_url, name, theme
        self.message: discord.Message | discord.WebhookMessage | None = None

    @discord.ui.select(
        placeholder="Browse the pages…",
        options=[
            discord.SelectOption(label="Overview", value="overview", emoji="✒️", description="Who I am"),
            discord.SelectOption(label="Talking to me", value="talk", emoji="💬", description="Say my name, tag me, share screenshots"),
            discord.SelectOption(label="Letters", value="letters", emoji="💌", description="My true craft"),
            discord.SelectOption(label="Little helpers", value="tools", emoji="🧰", description="Game nights, reminders, troubleshooting"),
            discord.SelectOption(label="Server care", value="care", emoji="🛡️", description="Verification, roles, moderation, voice"),
            discord.SelectOption(label="Good manners & limits", value="limits", emoji="🕯️", description="What to expect"),
        ],
    )
    async def pick(self, interaction: discord.Interaction, select: discord.ui.Select) -> None:
        await interaction.response.edit_message(embed=_themed_help(self.theme, select.values[0], self.avatar_url, self.name), view=self)

    async def on_timeout(self) -> None:
        if self.message is not None:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass


class GeneralCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._index = 0
        self.rotate_status.change_interval(minutes=bot.theme.current.status_interval_min)

    async def cog_load(self) -> None:
        self.rotate_status.start()

    async def cog_unload(self) -> None:
        self.rotate_status.cancel()

    def _phrases(self) -> list[str]:
        """Violet's own lines first, then the ones saved in the theme (no duplicates)."""
        theme_lines = [t for t in self.bot.theme.current.statuses if t not in STATUSES]
        return [*STATUSES, *theme_lines]

    @tasks.loop(minutes=5)
    async def rotate_status(self) -> None:
        try:
            phrases = self._phrases()
            text = phrases[self._index % len(phrases)]
            self._index = (self._index + 1) % len(phrases)
            members = sum(g.member_count or 0 for g in self.bot.guilds)
            text = text.replace("{letters}", str(self.bot.letters.total_written)).replace("{members}", str(members))
            await self.bot.change_presence(activity=discord.CustomActivity(name=text))
            self.rotate_status.change_interval(minutes=max(1, self.bot.theme.current.status_interval_min))  # follows theme edits
        except Exception as exc:  # never let a cosmetic task raise (usually the gateway is just reconnecting)
            log.info("Skipped a status update: %s: %s", type(exc).__name__, exc)

    @rotate_status.before_loop
    async def _before_rotate(self) -> None:
        await self.bot.wait_until_ready()

    @app_commands.command(name="help", description="Meet Violet and learn how to talk to her")
    async def help(self, interaction: discord.Interaction) -> None:
        name = self.bot.settings.name_aliases[0] if self.bot.settings.name_aliases else "Violet"
        av = self.bot.responder.avatar_url
        view = HelpView(av, name, self.bot.theme)
        await interaction.response.send_message(embed=_themed_help(self.bot.theme, "overview", av, name), view=view, ephemeral=True)
        view.message = await interaction.original_response()


async def setup(bot) -> None:
    await bot.add_cog(GeneralCog(bot))
