"""The 24/7 voice channel (/join-vc to reconnect) and /health (how the bot is doing)."""
from __future__ import annotations

import asyncio
import logging
import platform
import time

import discord
from discord import app_commands
from discord.ext import commands

from ..evergarden.ui import format_span
from ..evergarden.voice import READY_TIMEOUT, VoiceKeeper
from ..utils import read_rss_mb

log = logging.getLogger("violet.voice")


class DiscordVoiceAdapter:
    """Everything that touches Discord's voice API, kept thin so the logic in VoiceKeeper stays testable."""

    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def channel_id(self) -> int | None:
        return self.bot.settings.server.voice_channel_id

    def configured(self) -> bool:
        return bool(self.channel_id)

    def healthy(self) -> bool:
        return any(vc.is_connected() and vc.channel is not None and vc.channel.id == self.channel_id for vc in self.bot.voice_clients)

    async def _channel(self):
        channel = self.bot.get_channel(self.channel_id) or await self.bot.fetch_channel(self.channel_id)
        if not isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            raise RuntimeError(f"Channel {self.channel_id} was not found or is not a voice channel")
        return channel

    async def connect(self) -> str:
        channel = await self._channel()
        old = channel.guild.voice_client
        if old is not None:  # quietly remove any old or broken connection first
            try:
                await old.disconnect(force=True)
            except Exception:
                log.debug("Could not drop the old voice connection", exc_info=True)
        s = self.bot.settings.server
        await channel.connect(timeout=READY_TIMEOUT, reconnect=True, self_deaf=s.voice_self_deaf, self_mute=s.voice_self_mute)
        return channel.name

    async def drop(self) -> None:
        for vc in list(self.bot.voice_clients):
            await vc.disconnect(force=True)


class VoiceKeeperCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.adapter = DiscordVoiceAdapter(bot)
        self.keeper = VoiceKeeper(self.adapter, base_delay_ms=bot.settings.server.voice_reconnect_delay_ms, on_recovered=self._log_recovery)
        self._starter: asyncio.Task | None = None

    async def _log_recovery(self, channel_name: str) -> None:
        await self.bot.modlog.log("VOICE_RECONNECTED", moderator="System Guard", target=channel_name, reason="Automatic 24/7 voice recovery succeeded")

    async def cog_load(self) -> None:
        if not self.adapter.configured():
            return
        if not getattr(discord.voice_client, "has_nacl", True):
            log.warning("24/7 voice is disabled: the PyNaCl package is missing. Install it with: pip install \"discord.py[voice]\"")
            return
        self._starter = asyncio.create_task(self._start_when_ready())

    async def _start_when_ready(self) -> None:
        await self.bot.wait_until_ready()
        try:
            await self.keeper.start()
        except Exception:
            log.exception("Could not start the 24/7 voice keeper")

    async def cog_unload(self) -> None:
        if self._starter:
            self._starter.cancel()
        await self.keeper.stop()

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState) -> None:
        """Voice guard: if I'm removed from (or moved out of) my 24/7 channel, ask the keeper to check. It only *asks*."""
        if not self.adapter.configured() or not self.bot.user or member.id != self.bot.user.id:
            return
        if after.channel is not None and after.channel.id == self.adapter.channel_id:
            return
        log.warning("Voice guard: I'm not in my 24/7 channel — checking recovery.")
        self.keeper.request_check()

    @app_commands.command(name="join-vc", description="Reconnect the bot to the 24/7 voice channel")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def join_vc(self, interaction: discord.Interaction) -> None:
        bot = self.bot
        if not self.adapter.configured():
            await interaction.response.send_message(embed=bot.theme.embed("warning", description="⚠️ Set `VOICE_CHANNEL_ID` to use the 24/7 voice channel."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await self.keeper.start(force=True)
        except Exception:
            log.exception("/join-vc failed")
            await interaction.edit_original_response(embed=bot.theme.embed("danger", description="❌ Could not join the voice channel. Check my permissions there."))
            return
        status = self.keeper.status()
        text = f"✅ Connected to <#{self.adapter.channel_id}>." if status == "Connected" else f"🔄 Reconnecting to <#{self.adapter.channel_id}>. Check `/health` in a few seconds."
        await interaction.edit_original_response(embed=bot.theme.embed("success" if status == "Connected" else "warning", description=text))

    @app_commands.command(name="health", description="Staff: how the bot is doing right now")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def health(self, interaction: discord.Interaction) -> None:
        bot = self.bot
        ping = round(bot.latency * 1000) if bot.latency == bot.latency else 0  # NaN while connecting
        voice = self.keeper.status() if self.adapter.configured() else "Off"
        ok = voice in ("Connected", "Off") and ping <= 500
        embed = bot.theme.embed("success" if ok else "warning", title=f"{'💚' if ok else '🟡'}  Bot Health")
        embed.set_thumbnail(url=bot.user.display_avatar.with_size(256).url)
        embed.add_field(name="🌐 Gateway", value=f"Ping: **{ping} ms**\nServers: **{len(bot.guilds)}**", inline=True)
        embed.add_field(name="🔊 24/7 Voice", value=f"Status: **{voice}**" + (f"\nChannel: <#{self.adapter.channel_id}>" if self.adapter.configured() else ""), inline=True)
        embed.add_field(name="⏱️ Uptime", value=f"**{format_span(time.monotonic() - bot.started_at)}**", inline=True)
        rss = read_rss_mb()
        embed.add_field(name="🧠 Memory", value=f"RAM: **{rss:.0f} MB**" if rss else "—", inline=True)
        embed.add_field(name="🖥️ Host", value=f"Python: **{platform.python_version()}**\ndiscord.py: **{discord.__version__}**", inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(VoiceKeeperCog(bot))
