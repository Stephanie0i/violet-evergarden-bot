"""/violet — the staff panel: health of every language service, quotas, and live settings."""
from __future__ import annotations

import logging
import time

import discord
from discord import app_commands
from discord.ext import commands

from ..runtime import STYLES
from ..theme import Palette, add_field, new_embed
from ..utils import format_duration, read_rss_mb, truncate

log = logging.getLogger("violet.admin")
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def parse_weekday(text: str) -> int | None:
    t = text.strip().lower()
    if t.isdigit():
        return int(t) if 0 <= int(t) <= 6 else None
    for i, d in enumerate(DAYS):
        if d.lower().startswith(t[:3]) and len(t) >= 3:
            return i
    return None


class ScheduleModal(discord.ui.Modal, title="Weekly letter schedule"):
    def __init__(self, view: "AdminView") -> None:
        super().__init__()
        self.view = view
        rt = view.bot.runtime
        self.day = discord.ui.TextInput(label="Day of the week", default=DAYS[int(rt.get("digest_weekday"))], max_length=12)
        self.hour = discord.ui.TextInput(label="Hour (0-23, UTC)", default=str(rt.get("digest_hour")), max_length=2)
        self.add_item(self.day)
        self.add_item(self.hour)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        day = parse_weekday(self.day.value)
        hour = int(self.hour.value) if self.hour.value.strip().isdigit() else -1
        if day is None or not 0 <= hour <= 23:
            self.view.notice = "❌ I could not read that schedule. Use a day name (e.g. Sunday) and an hour from 0 to 23."
        else:
            self.view.bot.runtime.set("digest_weekday", day)
            self.view.bot.runtime.set("digest_hour", hour)
            self.view.notice = f"✅ The weekly letter is now sent on **{DAYS[day]}** at **{hour:02d}:00 UTC**."
        self.view.rebuild()
        await interaction.response.edit_message(embed=self.view.embed(), view=self.view)


class AdminView(discord.ui.View):
    def __init__(self, bot) -> None:
        super().__init__(timeout=600)
        self.bot = bot
        self.notice = ""
        self.results: dict[str, str] = {}
        self.rebuild()

    # ------------------------------------------------------------------ rendering
    def embed(self) -> discord.Embed:
        bot, rt, s = self.bot, self.bot.runtime, self.bot.settings
        chain = bot.responder.chain
        embed = new_embed(title="🛠️  Violet — control room", color=Palette.INDIGO, avatar_url=bot.responder.avatar_url)
        warnings = []
        if not s.enable_message_content:
            warnings.append("Saying my name needs **ENABLE_MESSAGE_CONTENT=true** (and the Message Content Intent in the Developer Portal). Mentions and replies still work.")
        if not chain.configured:
            warnings.append("No language service is configured.")
        embed.description = "\n".join(filter(None, [self.notice, *[f"⚠️ {w}" for w in warnings]])) or None

        if chain.clients:
            lines = []
            for c in chain.clients:
                icon = "🟠" if c.resting else "⚪" if c.health is None else "🟢" if c.health.ok else "🔴" if c.health.ok is False else "⚪"
                detail = f" — {truncate(c.health.detail, 60)}" if c.health and c.health.ok is not True else ""
                vision = " 👁️" if c.spec.supports_vision else ""
                served = chain.stats.served.get(c.name, 0)
                lines.append(f"{icon} **{c.name}** `{truncate(c.spec.model, 34)}`{vision} · {served} answers{detail}")
            add_field(embed, "🖋️ Language services (in order)", "\n".join(lines))
        add_field(embed, "📨 Today", f"`{bot.guard.daily_used}/{bot.guard.daily_limit}` requests\n`{bot.letters.total_written}` letters written ever", inline=True)
        rss = read_rss_mb()
        add_field(embed, "🩺 Condition", f"`{round(bot.latency * 1000)} ms` · up `{format_duration(time.monotonic() - bot.started_at)}`" + (f"\n`{rss:.0f} MB` memory" if rss else ""), inline=True)

        def tick(v: object) -> str:
            return "✅" if v else "❌"

        sources = ", ".join(bot.responder.lookups.sources)
        add_field(
            embed, "⚙️ Behaviour",
            f"{tick(rt.get('name_detection'))} answers to her name · {tick(rt.get('followups'))} follow-ups\n"
            f"{tick(rt.get('vision'))} reads screenshots · {tick(rt.get('lookups'))} live lookups (`{sources}`)\n{tick(rt.get('memory_book'))} Memory Book (⭐ saves a moment) · Reply style: **{rt.reply_style}**",
        )
        channels = " ".join(f"<#{c}>" for c in sorted(rt.chat_channels)) or "everywhere"
        add_field(embed, "💬 Where she chats", truncate(channels, 900), inline=True)
        digest = int(rt.get("digest_channel_id") or 0)
        add_field(
            embed, "💌 Weekly letter",
            (f"<#{digest}>\n{DAYS[int(rt.get('digest_weekday'))]} {int(rt.get('digest_hour')):02d}:00 UTC" if digest else "_off — pick a channel below_"),
            inline=True,
        )
        if chain.last_error:
            add_field(embed, "🧾 Last error", f"```{truncate(chain.last_error.replace('`', chr(39)), 300)}```")
        if self.results:
            add_field(embed, "🧪 Test results", truncate("\n".join(f"**{n}:** {t}" for n, t in self.results.items()), 1000))
        return embed

    def rebuild(self) -> None:
        self.clear_items()
        rt = self.bot.runtime

        chat = discord.ui.ChannelSelect(
            placeholder="💬 Where may I chat? (none selected = everywhere)", channel_types=[discord.ChannelType.text],
            min_values=0, max_values=25, row=0,
            default_values=[discord.SelectDefaultValue(id=c, type=discord.SelectDefaultValueType.channel) for c in sorted(rt.chat_channels)][:25],
        )
        chat.callback = self._on_chat_channels
        digest = discord.ui.ChannelSelect(
            placeholder="💌 Weekly letter channel", channel_types=[discord.ChannelType.text], min_values=0, max_values=1, row=1,
            default_values=[discord.SelectDefaultValue(id=int(rt.get("digest_channel_id")), type=discord.SelectDefaultValueType.channel)] if rt.get("digest_channel_id") else [],
        )
        digest.callback = self._on_digest_channel
        style = discord.ui.Select(
            placeholder="🎭 Reply style", row=2,
            options=[
                discord.SelectOption(label="Auto — plain chat, cards when they help", value="auto", default=rt.reply_style == "auto"),
                discord.SelectOption(label="Plain — never use cards", value="plain", default=rt.reply_style == "plain"),
                discord.SelectOption(label="Cards — always use cards", value="cards", default=rt.reply_style == "cards"),
            ],
        )
        style.callback = self._on_style
        for item in (chat, digest, style):
            self.add_item(item)

        for key, label in (("name_detection", "Her name"), ("followups", "Follow-ups"), ("vision", "Screenshots"), ("lookups", "Live lookups"), ("memory_book", "Memory Book")):
            on = bool(rt.get(key))
            button = discord.ui.Button(label=f"{label}: {'on' if on else 'off'}", style=discord.ButtonStyle.success if on else discord.ButtonStyle.secondary, row=3)
            button.callback = self._toggle(key)
            self.add_item(button)

        for label, emoji, callback in (
            ("Test services", "🧪", self._on_test), ("Schedule", "🗓️", self._on_schedule), ("Letter now", "💌", self._on_weekly_now), ("Close", "✖️", self._on_close),
        ):
            button = discord.ui.Button(label=label, emoji=emoji, style=discord.ButtonStyle.secondary, row=4)
            button.callback = callback
            self.add_item(button)

    async def _refresh(self, interaction: discord.Interaction) -> None:
        self.rebuild()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    # ------------------------------------------------------------------ callbacks
    async def _on_chat_channels(self, interaction: discord.Interaction) -> None:
        ids = [int(v) for v in interaction.data.get("values", [])]  # type: ignore[union-attr]
        self.bot.runtime.set("chat_channels", ids)
        self.notice = "✅ I will chat in " + (" ".join(f"<#{i}>" for i in ids) if ids else "every channel I can see") + "."
        await self._refresh(interaction)

    async def _on_digest_channel(self, interaction: discord.Interaction) -> None:
        ids = [int(v) for v in interaction.data.get("values", [])]  # type: ignore[union-attr]
        self.bot.runtime.set("digest_channel_id", ids[0] if ids else 0)
        self.notice = f"✅ The weekly letter will appear in <#{ids[0]}>." if ids else "✅ The weekly letter is turned off."
        await self._refresh(interaction)

    async def _on_style(self, interaction: discord.Interaction) -> None:
        value = interaction.data["values"][0]  # type: ignore[index]
        if value in STYLES:
            self.bot.runtime.set("reply_style", value)
            self.notice = f"✅ Reply style: **{value}**."
        await self._refresh(interaction)

    def _toggle(self, key: str):
        async def callback(interaction: discord.Interaction) -> None:
            on = self.bot.runtime.toggle(key)
            self.notice = f"✅ `{key}` is now **{'on' if on else 'off'}**."
            await self._refresh(interaction)
        return callback

    async def _on_schedule(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(ScheduleModal(self))

    async def _on_weekly_now(self, interaction: discord.Interaction) -> None:
        cog = self.bot.get_cog("CommunityCog")
        if cog is None or not int(self.bot.runtime.get("digest_channel_id") or 0):
            self.notice = "❌ Pick a weekly-letter channel first."
        else:
            await interaction.response.defer()
            sent = await cog.maybe_post_weekly(force=True)  # type: ignore[attr-defined]
            self.notice = "✅ The weekly letter was sent." if sent else "❌ I could not post there. Check my permissions in that channel."
            self.rebuild()
            await interaction.edit_original_response(embed=self.embed(), view=self)
            return
        await self._refresh(interaction)

    async def _on_test(self, interaction: discord.Interaction) -> None:
        chain = self.bot.responder.chain
        if not chain.clients:
            self.notice = "❌ No language service is configured."
            await self._refresh(interaction)
            return
        await interaction.response.defer()
        listing, live = await chain.check_all(), await chain.live_test_all()
        self.results = {
            name: f"list {'✅' if listing[name].ok else '❌' if listing[name].ok is False else '❔'} {truncate(listing[name].detail, 50)} · "
                  f"answer {'✅' if live[name].ok else '❌'} {live[name].latency_ms or ''}{'ms' if live[name].latency_ms else truncate(live[name].detail, 60)}"
            for name in listing
        }
        self.notice = "🧪 Test finished."
        self.rebuild()
        await interaction.edit_original_response(embed=self.embed(), view=self)

    async def _on_close(self, interaction: discord.Interaction) -> None:
        self.stop()
        await interaction.response.edit_message(embed=new_embed(description="🛠️ Closed. Use `/violet` to open it again.", color=Palette.SLATE), view=None)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        perms = getattr(interaction, "permissions", None)
        if perms is not None and perms.manage_guild:
            return True
        await interaction.response.send_message("Only members with **Manage Server** may use this.", ephemeral=True)
        return False


class AdminCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @app_commands.command(name="violet", description="Staff: Violet's control room (services, limits, behaviour)")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def violet(self, interaction: discord.Interaction) -> None:
        view = AdminView(self.bot)
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(AdminCog(bot))

