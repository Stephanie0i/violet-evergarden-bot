"""Keeps the bot in one voice channel 24/7.

Design rules (they exist because an earlier Evergarden version looped join/leave hundreds of times):
 1. SINGLE-FLIGHT: only one connection attempt runs at a time. Every trigger (startup, /join-vc, the voice guard, the
    watchdog) goes through ensure_connected(), which ignores the request while an attempt or a scheduled retry exists.
 2. We only tear a connection down inside a connection attempt, so our own teardown can never trigger another reconnect.
 3. Never give up: retries back off from 5 s up to 5 min, and a 60 s watchdog notices if the bot is ever left disconnected.

This file knows nothing about Discord: it talks to a small adapter (`VoiceAdapter`), so the logic is unit-tested.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Protocol

log = logging.getLogger("violet.voice")

READY_TIMEOUT = 30.0
MIN_RETRY = 5.0
MAX_RETRY = 300.0
WATCHDOG_SECONDS = 60.0
GUARD_DELAY = 3.0
RECOVERY_LOG_COOLDOWN = 600.0


class VoiceAdapter(Protocol):
    def configured(self) -> bool: ...
    def healthy(self) -> bool: ...
    async def connect(self) -> str:
        """Drop any old/broken connection, join the channel, wait until ready. Returns the channel name. Raises on failure."""
    async def drop(self) -> None: ...


class VoiceKeeper:
    def __init__(
        self,
        adapter: VoiceAdapter,
        *,
        base_delay_ms: int = 2000,
        on_recovered: Callable[[str], Awaitable[None]] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.adapter = adapter
        self.base_delay_ms = base_delay_ms
        self.on_recovered = on_recovered
        self._sleep = sleep
        self.attempts = 0
        self._busy = False
        self._stopped = False
        self._retry_task: asyncio.Task | None = None
        self._watchdog: asyncio.Task | None = None
        self._guard_task: asyncio.Task | None = None
        self._last_recovery_log = -RECOVERY_LOG_COOLDOWN
        self._warned_unconfigured = False

    # ------------------------------------------------------------------ public API
    def status(self) -> str:
        if self.adapter.healthy():
            return "Connected"
        if self._busy or self._retry_task is not None:
            return "Reconnecting"
        return "Disconnected"

    async def start(self, *, force: bool = False) -> None:
        self._stopped = False
        self._start_watchdog()
        if force:
            await self.reconnect_now()
        else:
            await self.ensure_connected()

    async def ensure_connected(self) -> None:
        """Safe to call from anywhere, as often as you like: it only acts when something is actually wrong."""
        if self._stopped or self._busy or self._retry_task is not None:
            return
        if self.adapter.healthy():
            return
        await self._connect()

    async def reconnect_now(self) -> None:
        """Manual reconnect: cancels any pending retry and starts a fresh attempt now."""
        self._cancel(self._retry_task)
        self._retry_task = None
        self.attempts = 0
        if self._busy:
            return
        await self._connect()

    def request_check(self, delay: float = GUARD_DELAY) -> None:
        """The voice guard: 'I might have been moved out'. Bursts of events collapse into one delayed check."""
        if self._stopped or self._guard_task is not None:
            return
        self._guard_task = asyncio.create_task(self._delayed_check(delay))

    async def stop(self) -> None:
        self._stopped = True
        for task in (self._retry_task, self._watchdog, self._guard_task):
            self._cancel(task)
        self._retry_task = self._watchdog = self._guard_task = None
        try:
            await self.adapter.drop()
        except Exception:
            log.debug("Could not drop the voice connection while stopping", exc_info=True)

    def retry_delay(self, attempt: int) -> float:
        """Seconds before retry number `attempt` (1-based): 5 s growing x1.5 each time, capped at 5 min."""
        base = max(MIN_RETRY, self.base_delay_ms / 1000.0)
        return min(base * (1.5 ** min(max(attempt, 1) - 1, 12)), MAX_RETRY)

    # ------------------------------------------------------------------ internals
    @staticmethod
    def _cancel(task: asyncio.Task | None) -> None:
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    def _start_watchdog(self) -> None:
        if self._watchdog is None or self._watchdog.done():
            self._watchdog = asyncio.create_task(self._watch())

    async def _watch(self) -> None:
        while not self._stopped:
            await self._sleep(WATCHDOG_SECONDS)
            try:
                await self.ensure_connected()
            except Exception:
                log.exception("Voice watchdog error")

    async def _delayed_check(self, delay: float) -> None:
        try:
            await self._sleep(delay)
        finally:
            self._guard_task = None
        try:
            await self.ensure_connected()
        except Exception:
            log.exception("Failed to restore voice presence")

    async def _connect(self) -> None:
        if not self.adapter.configured():
            if not self._warned_unconfigured:
                log.warning("VOICE_CHANNEL_ID is not set — 24/7 voice is disabled.")
            self._warned_unconfigured = True
            return
        if self._busy:
            return
        self._busy = True
        was_recovering = self.attempts > 0  # remember BEFORE connecting
        try:
            name = await asyncio.wait_for(self.adapter.connect(), timeout=READY_TIMEOUT + 20)
            self.attempts = 0
            log.info("🔊 Connected 24/7 to voice channel: %s", name)
            if was_recovering:
                await self._announce_recovery(name)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.error("Could not reach Ready in voice: %s: %s", type(exc).__name__, exc or "(no details)")
            self._schedule_retry()
        finally:
            self._busy = False

    def _schedule_retry(self) -> None:
        if self._stopped or self._retry_task is not None:
            return
        self.attempts += 1
        delay = self.retry_delay(self.attempts)
        log.info("🔄 Voice retry in %.0fs (attempt #%d)…", delay, self.attempts)
        self._retry_task = asyncio.create_task(self._retry_after(delay))

    async def _retry_after(self, delay: float) -> None:
        await self._sleep(delay)
        self._retry_task = None
        try:
            await self.ensure_connected()
        except Exception:
            log.exception("Voice retry error")

    async def _announce_recovery(self, name: str) -> None:
        """At most one mod-log entry per 10 minutes, so a flaky host can never spam the log channel."""
        now = asyncio.get_running_loop().time()
        if now - self._last_recovery_log < RECOVERY_LOG_COOLDOWN or self.on_recovered is None:
            return
        self._last_recovery_log = now
        try:
            await self.on_recovered(name)
        except Exception:
            log.exception("Could not log the voice recovery")
