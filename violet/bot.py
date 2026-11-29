"""The bot itself: lean intents, one shared HTTP session, safe command syncing, friendly global errors.

Violet Evergarden = Violet (letters, chat, tools) + Evergarden (verification, roles, moderation, 24/7 voice)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from pathlib import Path

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from .cogs.community import NIGHT_ITEMS
from .config import Settings
from .guild_setup import GuildSetupStore
from .evergarden import engage_ui, roles_ui, verification_ui
from .evergarden.birthdays import BirthdayStore
from .evergarden.engage import GiveawayStore, PollStore
from .evergarden.usage import UsageStats
from .evergarden.botlog import BotLog
from .evergarden.modlog import ModLog
from .evergarden.moderation import Moderation
from .evergarden.roles import RoleRequests
from .evergarden.theme import ThemeStore
from .gamenights import GameNightService
from .letters import LetterService
from .letters_ui import DYNAMIC_ITEMS
from .limits import UsageGuard
from .llm import ProviderChain
from .lookups import Lookups
from .visual_search import VisualSearch
from .memory import ConversationMemory
from .member_memory import MemberMemoryService
from .memorybook import MemoryBookService
from .notebook import NotebookService
from .dialect_learning import DialectLearningService
from .dialect_reference import DialectReferenceService
from .persona import error_line
from .profiles import ProfileStore
from .reminders import ReminderService
from .responder import Responder
from .runtime import RuntimeSettings
from .store import data_dir
from .theme import Palette, new_embed

log = logging.getLogger("violet.bot")

EXTENSIONS = (
    "violet.cogs.chat",
    "violet.cogs.letters",
    "violet.cogs.community",
    "violet.cogs.memory",
    "violet.cogs.notebook",
    "violet.cogs.memorybook",
    "violet.cogs.tools",
    "violet.cogs.visual",
    "violet.cogs.admin",
    "violet.cogs.general",
    # ex-Evergarden: server care
    "violet.cogs.verification",
    "violet.cogs.rolerequests",
    "violet.cogs.moderation",
    "violet.cogs.voicekeeper",
    "violet.cogs.theme",
    "violet.cogs.setupcheck",
    "violet.cogs.setup",
    "violet.cogs.engage",
    "violet.cogs.birthdays",
    "violet.cogs.housekeeping",
)


class VioletBot(commands.Bot):
    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        # Needed for hearing her NAME in normal messages. Mentions, replies and DMs work without it.
        intents.message_content = settings.enable_message_content
        intents.typing = False
        # Join events (welcome card, quarantine role) need the privileged Server Members intent. Only asked for when used.
        intents.members = settings.server.members_intent

        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
            allowed_mentions=discord.AllowedMentions.none(),  # model output can never ping anyone
            max_messages=None,  # we never read the message cache: saves RAM
            chunk_guilds_at_startup=False,
            member_cache_flags=discord.MemberCacheFlags.none(),
            activity=discord.CustomActivity(name="✒️ Starting up…"),
        )
        self.settings = settings
        self.guild_setup = GuildSetupStore()
        self.theme = ThemeStore(settings.server, default_status_minutes=settings.status_interval_minutes)
        self.started_at = time.monotonic()
        self.session: aiohttp.ClientSession | None = None
        self._background: set[asyncio.Task] = set()
        self._checked_providers = False
        self.tree.on_error = self.on_app_command_error

    async def on_message(self, message: discord.Message) -> None:
        """Violet has no prefix commands (the chat cog listens to messages itself). Not calling process_commands
        avoids a 'CommandNotFound' error in the log every time someone writes '@Violet what ...'."""
        return

    def server_settings(self, guild_id: int):
        """Return environment defaults overlaid with persistent settings for this Discord server."""
        return self.guild_setup.settings(guild_id, self.settings.server)

    # ------------------------------------------------------------------ lifecycle
    async def setup_hook(self) -> None:
        s = self.settings
        self.session = aiohttp.ClientSession(headers={"User-Agent": "Violet-DiscordBot/2.0"})
        chain = ProviderChain(s, self.session)
        self.guard = UsageGuard(s.cooldown_seconds, s.hourly_limit, s.daily_limit)
        self.memory = ConversationMemory(s.memory_turns, s.memory_ttl_seconds)
        self.runtime = RuntimeSettings(s)
        self.profiles = ProfileStore()
        self.letters = LetterService()
        self.reminders = ReminderService()
        self.gamenights = GameNightService()
        self.notebook = NotebookService()
        self.dialect_learning = DialectLearningService()
        self.dialect_reference = DialectReferenceService()
        self.member_memory = MemberMemoryService()
        self.memorybook = MemoryBookService()
        self.modlog = ModLog(self)
        self.botlog = BotLog(self)
        self.botlog.start()
        self.moderation = Moderation(self)
        self.role_requests = RoleRequests(s.server.review_channel_for_roles)
        self.usage = UsageStats()
        self.birthdays = BirthdayStore()
        self.polls = PollStore()
        self.giveaways = GiveawayStore()
        lookups = Lookups(self.session, tavily_key=s.tavily_api_key)
        self.visual_search = VisualSearch(self.session)
        self.responder = Responder(s, chain, self.guard, self.memory, self.runtime, lookups, self.profiles, self.session,
                                   notebook=self.notebook, dialect_learning=self.dialect_learning, member_memory=self.member_memory,
                                   dialect_reference=self.dialect_reference)

        # Buttons that keep working after a restart (letters, game nights, verification, role requests)
        self.add_dynamic_items(*DYNAMIC_ITEMS, *NIGHT_ITEMS, *verification_ui.DYNAMIC_ITEMS, *roles_ui.DYNAMIC_ITEMS, *engage_ui.DYNAMIC_ITEMS)

        for ext in EXTENSIONS:
            try:
                await self.load_extension(ext)
            except Exception:  # one broken cog must not stop the others from loading
                log.exception("Could not load %s", ext)

        if not s.llm_configured:
            log.warning("No language service configured (LLM_API_KEY / LLM_BASE_URL / LLM_MODEL): AI replies are disabled.")
        await self._sync_commands()

    async def close(self) -> None:
        self.botlog.stop()
        for task in list(self._background):
            task.cancel()
        await super().close()
        if self.session and not self.session.closed:
            await self.session.close()

    async def on_ready(self) -> None:
        if self.user:
            self.responder.avatar_url = self.user.display_avatar.url
        log.info("✒️ %s is online as %s in %d server(s)", self.theme.current.brand_name, self.user, len(self.guilds))
        if not getattr(self, "_announced", False):
            self._announced = True
            await self.botlog.startup(guilds=len(self.guilds), providers=len(self.responder.chain.clients))
        if not self._checked_providers:
            self._checked_providers = True
            task = asyncio.create_task(self._check_providers())
            self._background.add(task)
            task.add_done_callback(self._background.discard)

    async def _check_providers(self) -> None:
        """At startup: validate every key, URL and model name, and say clearly what is wrong (no quota used)."""
        chain = self.responder.chain
        if not chain.clients:
            return
        try:
            results = await chain.check_all()
        except Exception:
            log.exception("Provider check failed")
            return
        for name, health in results.items():
            client = next(c for c in chain.clients if c.name == name)
            model = client.spec.model
            if health.ok:
                log.info("✅ %s is ready (model %s, %s ms)", name, model, health.latency_ms)
            else:
                log.warning("⚠️ %s needs attention: %s (model %s). Violet will fall back to the next service.", name, health.detail, model)
        if not self.settings.enable_message_content:
            log.info("ℹ️ ENABLE_MESSAGE_CONTENT is off: she answers mentions, replies and DMs, but cannot hear her name in normal messages.")

    # ------------------------------------------------------------------ command sync
    async def _sync_commands(self) -> None:
        """Sync slash commands only when they changed: restart loops can never hit Discord's sync rate limits."""
        mode = self.settings.sync_mode
        if mode == "never":
            return

        guild = discord.Object(id=self.settings.guild_id) if self.settings.guild_id else None
        if guild:
            self.tree.copy_global_to(guild=guild)  # guild commands appear instantly
        commands_now = self.tree.get_commands(guild=guild)
        digest_payload = {"scope": guild.id if guild else "global", "commands": [c.to_dict(self.tree) for c in commands_now]}
        digest = hashlib.sha256(json.dumps(digest_payload, sort_keys=True).encode()).hexdigest()

        marker = Path(data_dir()) / "commands.sha256"
        previous = marker.read_text().strip() if marker.exists() else ""
        if mode == "auto" and digest == previous:
            log.info("Slash commands unchanged — skipping sync.")
            return

        try:
            synced = await self.tree.sync(guild=guild)
        except discord.HTTPException:
            log.exception("Command sync failed (will retry on next start)")
            return
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(digest)
        log.info("Synced %d slash command(s) %s", len(synced), f"to guild {guild.id}" if guild else "globally")

    # ------------------------------------------------------------------ errors
    async def on_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
        if isinstance(error, app_commands.CommandOnCooldown):
            key, kwargs = "cooldown", {"secs": max(1, round(error.retry_after))}
        elif isinstance(error, (app_commands.MissingPermissions, app_commands.CheckFailure)):
            key, kwargs = "not_yours", {"name": "someone else"}
        else:
            log.error("Unhandled app command error in /%s", getattr(interaction.command, "name", "?"), exc_info=error)
            key, kwargs = "unexpected", {}
        avatar = getattr(getattr(self, "responder", None), "avatar_url", None)
        embed = new_embed(description=f"🕯️ {error_line(key, **kwargs)}", color=Palette.ROSE, avatar_url=avatar)
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            pass  # the interaction expired; nothing more can be done
