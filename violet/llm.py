"""Language-service access: one client per provider plus a chain that fails over automatically.

Built for free hosting: no SDK, one shared aiohttp session, bounded concurrency, retries with backoff,
a circuit breaker per provider, and every failure turned into a typed error.
"""
from __future__ import annotations

import asyncio
import logging
import os
import random
import time
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from .config import ProviderSpec, Settings
from .utils import strip_reasoning, truncate

log = logging.getLogger("violet.llm")

BREAKER_THRESHOLD = 5  # consecutive failed requests
BREAKER_COOLDOWN = 60.0  # seconds
AUTH_REST = 600.0  # a rejected key is not retried for 10 minutes
MAX_RETRY_AFTER = 8.0
# If the first provider has not answered after this many seconds, the next one starts in PARALLEL and the first answer
# wins. 0 turns racing off (providers are then tried strictly one after another, as before).
HEDGE_SECONDS = float(os.getenv("LLM_HEDGE_SECONDS", "8") or 0)
HEDGE_MIN, HEDGE_MAX = 4.0, 15.0


class LLMError(Exception):
    """Base class for all language-service failures."""


class LLMNotConfigured(LLMError):
    pass


class LLMAuthError(LLMError):  # key rejected (HTTP 401/403)
    pass


class LLMBadRequest(LLMError):  # model name / settings refused (HTTP 400/404/422...)
    pass


class LLMUnavailable(LLMError):  # outage, timeout, 5xx
    pass


class LLMRateLimited(LLMError):
    pass


class LLMBadResponse(LLMError):  # 200 but unreadable or empty
    pass


CONFIG_ERRORS = (LLMAuthError, LLMBadRequest, LLMNotConfigured)


class AllProvidersFailed(LLMUnavailable):
    def __init__(self, failures: dict[str, LLMError]) -> None:
        super().__init__("; ".join(f"{n}: {e}" for n, e in failures.items()) or "no provider could answer")
        self.failures = failures


def classify(error: LLMError) -> str:
    """Map a failure to a key in persona.ERRORS."""
    if isinstance(error, AllProvidersFailed) and error.failures:
        errs = list(error.failures.values())
        if all(isinstance(e, CONFIG_ERRORS) for e in errs):
            return "needs_attention"
        if any(isinstance(e, LLMRateLimited) for e in errs) and not any(isinstance(e, LLMUnavailable) for e in errs):
            return "rate_limited"
        if all(isinstance(e, (LLMBadResponse,) + CONFIG_ERRORS) for e in errs):
            return "bad"
        return "unavailable"
    if isinstance(error, LLMNotConfigured):
        return "not_configured"
    if isinstance(error, (LLMAuthError, LLMBadRequest)):
        return "needs_attention"
    if isinstance(error, LLMRateLimited):
        return "rate_limited"
    if isinstance(error, LLMBadResponse):
        return "bad"
    return "unavailable"


@dataclass
class Health:
    ok: bool | None  # None = could not tell
    detail: str
    latency_ms: int | None = None


@dataclass
class ChatResult:
    text: str
    provider: str


# ======================================================================== one provider
class LLMClient:
    def __init__(
        self,
        spec: ProviderSpec,
        session: aiohttp.ClientSession,
        settings: Settings,
        *,
        sleep=asyncio.sleep,
        clock=time.monotonic,
    ) -> None:
        self.spec = spec
        self._session = session
        self._s = settings
        self._sleep = sleep
        self._clock = clock
        self._consecutive_failures = 0
        self._open_until = 0.0
        self._rest_until = 0.0
        self.calls_total = 0
        self.errors_total = 0
        self.last_error: str | None = None
        self.last_ok: float | None = None
        self.health: Health | None = None

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def resting(self) -> bool:
        now = self._clock()
        return now < self._open_until or now < self._rest_until

    @property
    def breaker_open(self) -> bool:
        return self._clock() < self._open_until

    def usable(self, *, vision: bool) -> bool:
        return (self.spec.supports_vision or not vision) and not self.resting

    # ------------------------------------------------------------------ chat
    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        vision: bool = False,
        max_tokens: int | None = None,
        temperature: float | None = None,
        attempts: int = 3,
    ) -> str:
        model = self.spec.vision_model if vision else self.spec.model
        if not model:
            raise LLMNotConfigured(f"{self.name}: no {'vision ' if vision else ''}model set")

        payload = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens or self._s.llm_max_tokens,
            "temperature": self._s.llm_temperature if temperature is None else temperature,
            "stream": False,
        }
        self.calls_total += 1
        try:
            text = await self._request_with_retry(payload, attempts)
        except LLMAuthError as exc:
            self._note_error(f"key rejected: {exc}")
            self._rest_until = self._clock() + AUTH_REST  # do not waste calls with a bad key
            raise
        except (LLMBadRequest, LLMBadResponse) as exc:
            self._note_error(str(exc))
            raise
        except LLMError as exc:
            self._note_error(str(exc))
            self._record_failure()
            raise
        self._consecutive_failures = 0
        self.last_ok = self._clock()
        return text

    # ------------------------------------------------------------------ diagnostics
    async def check_models(self) -> Health:
        """Ask the provider for its model list: validates the key, URL and model name without spending quota."""
        headers = {"Authorization": f"Bearer {self.spec.api_key}"}
        started = self._clock()
        try:
            timeout = aiohttp.ClientTimeout(total=15)
            async with self._session.get(self.spec.models_url, headers=headers, timeout=timeout) as resp:
                ms = int((self._clock() - started) * 1000)
                if resp.status in (401, 403):
                    return self._remember_health(Health(False, "key rejected (HTTP %d)" % resp.status, ms))
                if resp.status == 404:
                    return self._remember_health(Health(None, "no model list at this URL (HTTP 404) — check the base URL", ms))
                if resp.status != 200:
                    return self._remember_health(Health(None, f"HTTP {resp.status}", ms))
                data = await resp.json(content_type=None)
        except (asyncio.TimeoutError, aiohttp.ClientError, ValueError) as exc:
            return self._remember_health(Health(None, f"unreachable ({type(exc).__name__})"))

        ids = _model_ids(data)
        missing = [m for m in {self.spec.model, self.spec.vision_model} if m and ids and not _has_model(ids, m)]
        if missing:
            return self._remember_health(
                Health(False, "model not found: " + ", ".join(missing) + " — pick a current one from the provider's list", ms)
            )
        return self._remember_health(Health(True, "ready", ms))

    async def live_test(self) -> Health:
        """A real (tiny) request: confirms the whole path works."""
        started = self._clock()
        try:
            await self.chat([{"role": "user", "content": "Reply with the single word: ok"}], max_tokens=64, attempts=1)
        except LLMError as exc:
            return self._remember_health(Health(False, truncate(str(exc), 160)))
        return self._remember_health(Health(True, "answered", int((self._clock() - started) * 1000)))

    # ------------------------------------------------------------------ internals
    def _remember_health(self, health: Health) -> Health:
        self.health = health
        return health

    def _note_error(self, message: str) -> None:
        self.errors_total += 1
        self.last_error = truncate(message, 240)
        log.warning("[%s] LLM request failed: %s", self.name, self.last_error)

    def _record_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= BREAKER_THRESHOLD:
            self._open_until = self._clock() + BREAKER_COOLDOWN
            self._consecutive_failures = 0
            log.error("[%s] circuit breaker opened for %.0fs", self.name, BREAKER_COOLDOWN)

    async def _request_with_retry(self, payload: dict[str, Any], attempts: int) -> str:
        headers = {"Authorization": f"Bearer {self.spec.api_key}", "Content-Type": "application/json"}
        timeout = aiohttp.ClientTimeout(total=self._s.llm_timeout)
        last_problem = "unknown error"

        for attempt in range(1, attempts + 1):
            delay = 1.0 * (2 ** (attempt - 1)) + random.uniform(0, 0.3)
            try:
                async with self._session.post(self.spec.chat_url, json=payload, headers=headers, timeout=timeout) as resp:
                    if resp.status == 200:
                        return self._parse(await resp.json(content_type=None))

                    body = truncate((await resp.text()).replace("\n", " "), 220)
                    if resp.status in (401, 403):
                        raise LLMAuthError(f"HTTP {resp.status}: {body}")
                    if resp.status == 429:
                        last_problem = "rate limited by the provider"
                        retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
                        delay = min(retry_after if retry_after is not None else delay, MAX_RETRY_AFTER)
                        if attempt == attempts:
                            raise LLMRateLimited(last_problem)
                    elif resp.status >= 500 or resp.status in (408, 409):
                        last_problem = f"provider error HTTP {resp.status}"
                    else:
                        raise LLMBadRequest(f"HTTP {resp.status}: {body}")
            except (asyncio.TimeoutError, aiohttp.ClientError) as exc:
                last_problem = f"network problem: {type(exc).__name__}"
            except (LLMAuthError, LLMBadRequest, LLMBadResponse, LLMRateLimited):
                raise
            except ValueError as exc:  # invalid JSON body
                raise LLMBadResponse(f"unreadable response: {exc}") from exc

            if attempt < attempts:
                log.info("[%s] attempt %d/%d failed (%s); retrying in %.1fs", self.name, attempt, attempts, last_problem, delay)
                await self._sleep(delay)

        raise LLMUnavailable(last_problem)

    @staticmethod
    def _parse(data: Any) -> str:
        if isinstance(data, dict) and data.get("error") and not data.get("choices"):
            raise LLMBadResponse("provider returned an error: " + truncate(str(data["error"]).replace("\n", " "), 200))
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMBadResponse("response had no choices[0].message.content") from exc

        if isinstance(content, list):  # some providers return a list of parts
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        if not isinstance(content, str):
            raise LLMBadResponse("message content was not text")

        text = strip_reasoning(content)
        if not text:
            raise LLMBadResponse("the model returned an empty reply")
        return text


# ======================================================================== the chain
@dataclass
class ChainStats:
    served: dict[str, int] = field(default_factory=dict)
    hedged: int = 0  # how many times a slow provider was raced against the next one


class ProviderChain:
    """Tries each configured provider in order; a failing one is skipped automatically."""

    def __init__(
        self,
        settings: Settings,
        session: aiohttp.ClientSession,
        *,
        sleep=asyncio.sleep,
        clock=time.monotonic,
        clients: list[LLMClient] | None = None,
        hedge_seconds: float | None = None,
    ) -> None:
        self.hedge_seconds = HEDGE_SECONDS if hedge_seconds is None else hedge_seconds
        self.clients = clients if clients is not None else [LLMClient(p, session, settings, sleep=sleep, clock=clock) for p in settings.providers]
        self._sem = asyncio.Semaphore(settings.llm_max_concurrent)
        self.stats = ChainStats()
        self.last_provider: str | None = None

    # ------------------------------------------------------------------ status
    @property
    def configured(self) -> bool:
        return bool(self.clients)

    @property
    def vision_available(self) -> bool:
        return any(c.spec.supports_vision for c in self.clients)

    @property
    def all_resting(self) -> bool:
        return bool(self.clients) and all(c.resting for c in self.clients)

    @property
    def last_error(self) -> str | None:
        for c in self.clients:
            if c.last_error:
                return f"{c.name}: {c.last_error}"
        return None

    # ------------------------------------------------------------------ chat
    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        vision: bool = False,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> ChatResult:
        if not self.clients:
            raise LLMNotConfigured("no language service is configured")
        eligible = [c for c in self.clients if c.spec.supports_vision or not vision]
        if not eligible:
            raise LLMNotConfigured("no provider with a vision model is configured")

        failures: dict[str, LLMError] = {}
        candidates = []
        for client in eligible:
            if client.resting:
                failures[client.name] = LLMUnavailable("resting after errors")
            else:
                candidates.append(client)
        async with self._sem:
            return await self._race(candidates, failures, messages, vision=vision, max_tokens=max_tokens, temperature=temperature)

    # ------------------------------------------------------------------ racing slow providers
    def _hedge_delay(self, client: LLMClient) -> float:
        """How long to wait for this provider before also starting the next one: learned from how fast it usually is."""
        avg = getattr(client, "avg_latency", None)
        if avg is None:
            return max(self.hedge_seconds, HEDGE_MIN)
        return min(max(avg * 2.5, HEDGE_MIN), HEDGE_MAX)

    async def _attempt(self, client: LLMClient, messages, vision: bool, max_tokens, temperature, attempts: int) -> tuple[str, float]:
        started = time.monotonic()
        text = await client.chat(messages, vision=vision, max_tokens=max_tokens, temperature=temperature, attempts=attempts)
        return text, time.monotonic() - started

    async def _race(self, candidates: list[LLMClient], failures: dict[str, LLMError], messages, *, vision: bool, max_tokens, temperature) -> ChatResult:
        """Start the best provider. If it fails, start the next at once. If it is merely SLOW, start the next one in
        parallel and use whichever answers first; the loser is cancelled. A slow provider can no longer hold a member
        for a minute while a healthy one is waiting unused."""
        if not candidates:
            raise AllProvidersFailed(failures)
        pending: dict[asyncio.Future, LLMClient] = {}
        started = 0

        def start_next() -> None:
            nonlocal started
            client = candidates[started]
            last = started == len(candidates) - 1
            task = asyncio.ensure_future(self._attempt(client, messages, vision, max_tokens, temperature, 3 if last else 2))
            pending[task] = client
            started += 1

        start_next()
        try:
            while pending:
                more = started < len(candidates)
                wait_for = self._hedge_delay(candidates[started - 1]) if (self.hedge_seconds > 0 and more) else None
                done, _ = await asyncio.wait(set(pending), timeout=wait_for, return_when=asyncio.FIRST_COMPLETED)
                if not done:  # nobody has answered yet: race the next provider
                    self.stats.hedged += 1
                    log.info("%s is slow; also asking %s", candidates[started - 1].name, candidates[started].name)
                    start_next()
                    continue
                for task in done:
                    client = pending.pop(task)
                    try:
                        text, took = task.result()
                    except LLMError as exc:
                        failures[client.name] = exc
                        if started < len(candidates):  # a racer fell out: replace it at once, even if another one is still slow
                            log.info("Falling back from %s to %s", client.name, candidates[started].name)
                            start_next()
                        continue
                    previous = getattr(client, "avg_latency", None)
                    client.avg_latency = took if previous is None else 0.7 * previous + 0.3 * took
                    self.stats.served[client.name] = self.stats.served.get(client.name, 0) + 1
                    self.last_provider = client.name
                    return ChatResult(text, client.name)
                if not pending and started < len(candidates):
                    start_next()  # every running attempt failed: continue down the list
        finally:
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        raise AllProvidersFailed(failures)

    # ------------------------------------------------------------------ diagnostics
    async def check_all(self) -> dict[str, Health]:
        results = await asyncio.gather(*(c.check_models() for c in self.clients), return_exceptions=True)
        out: dict[str, Health] = {}
        for client, res in zip(self.clients, results):
            out[client.name] = res if isinstance(res, Health) else Health(None, f"check failed: {res}")
        return out

    async def live_test_all(self) -> dict[str, Health]:
        results = await asyncio.gather(*(c.live_test() for c in self.clients), return_exceptions=True)
        out: dict[str, Health] = {}
        for client, res in zip(self.clients, results):
            out[client.name] = res if isinstance(res, Health) else Health(False, f"test failed: {res}")
        return out


# ======================================================================== helpers
def _model_ids(data: Any) -> list[str]:
    items = data.get("data") if isinstance(data, dict) else data
    out: list[str] = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            out.append(item["id"])
        elif isinstance(item, dict) and isinstance(item.get("name"), str):
            out.append(item["name"])
    return out


def _has_model(ids: list[str], model: str) -> bool:
    wanted = model.split("/")[-1]
    return any(i == model or i.split("/")[-1] == wanted for i in ids)


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None
