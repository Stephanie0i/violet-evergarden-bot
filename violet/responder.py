"""The brain that connects everything: guard -> memory -> language service (with failover) -> reply.
It never raises to the caller: every failure becomes a gentle in-character message."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

import aiohttp
import discord

from . import renderers
from .config import Settings
from .limits import UsageGuard, Verdict
from .llm import LLMError, LLMNotConfigured, ProviderChain, classify
from .lookups import Lookups
from .memory import ConversationMemory
from .persona import build_chat_prompt, build_system_prompt, error_line
from .profiles import ProfileStore
from .runtime import RuntimeSettings
from .utils import as_str_list, clean_model_text, extract_json, neutralize_mentions, truncate
from .vision import ImageRef, to_parts

log = logging.getLogger("violet.responder")
MAX_TEXT_REPLY = 1900


@dataclass(frozen=True)
class Request:
    """A structured request (/troubleshoot and the buttons under cards)."""

    kind: str  # troubleshoot | compare | recommend | letter | digest
    user_id: int
    channel_id: int
    prompt: str
    topic: str = "general"
    subject: str = ""
    first: str = ""
    second: str = ""
    category: str = ""
    recipient: str = ""
    images: tuple[ImageRef, ...] = ()


@dataclass(frozen=True)
class ChatRequest:
    """A conversational message addressed to Violet."""

    user_id: int
    channel_id: int
    speaker: str
    text: str
    guild_name: str = ""
    channel_name: str = ""
    images: tuple[ImageRef, ...] = ()
    reply_context: str = ""
    reading: str = ""  # a one-line hint about what the person seems to want (see mood.py)


@dataclass
class Reply:
    kind: str  # "text" | "card" | "error"
    ok: bool = True
    text: str | None = None
    embed: discord.Embed | None = None
    sources: list[str] = field(default_factory=list)
    provider: str | None = None


class Responder:
    def __init__(
        self,
        settings: Settings,
        chain: ProviderChain,
        guard: UsageGuard,
        memory: ConversationMemory,
        runtime: RuntimeSettings,
        lookups: Lookups,
        profiles: ProfileStore,
        session: aiohttp.ClientSession,
        notebook=None,
    ) -> None:
        self.settings, self.chain, self.guard, self.memory = settings, chain, guard, memory
        self.notebook = notebook  # optional NotebookService: words the community taught her
        self.runtime, self.lookups, self.profiles, self.session = runtime, lookups, profiles, session
        self.avatar_url: str | None = None  # set once the bot is ready

    # ------------------------------------------------------------------ fair use
    def begin(self, user_id: int) -> Verdict:
        """Check and count a request. If not ok, show `throttle_embed` and do not call the model."""
        return self.guard.begin(user_id)

    def throttle_embed(self, verdict: Verdict) -> discord.Embed:
        return renderers.throttle_embed(verdict.kind, verdict.retry_after, avatar_url=self.avatar_url)

    def _fail(self, user_id: int, key: str) -> Reply:
        self.guard.refund(user_id)
        return Reply("error", ok=False, embed=renderers.error_embed(key, avatar_url=self.avatar_url))

    def _fail_for(self, user_id: int, exc: Exception) -> Reply:
        if isinstance(exc, LLMError):
            return self._fail(user_id, classify(exc))
        log.exception("Unexpected failure while generating a reply", exc_info=exc)
        return self._fail(user_id, "unexpected")

    # ------------------------------------------------------------------ conversation
    async def converse(self, req: ChatRequest, *, mode: str = "normal") -> Reply:
        key = (req.channel_id, req.user_id)
        style = self.runtime.reply_style
        sources = self.lookups.sources if self.runtime.get("lookups") else []

        want_vision = bool(req.images) and bool(self.runtime.get("vision"))
        parts: list[dict] = []
        if want_vision and self.chain.vision_available:
            parts = await to_parts(self.session, list(req.images))
        def make_system(*, has_images: bool, unavailable: bool) -> str:
            return build_chat_prompt(
                style=style,
                sources=sources,
                guild=req.guild_name,
                channel=req.channel_name,
                speaker=req.speaker,
                profile=self.profiles.prompt_text(req.user_id),
                has_images=has_images,
                images_unavailable=unavailable,
                reply_context=truncate(req.reply_context, 500),
                mode=mode,
                notebook=self.notebook.prompt_text(req.text) if self.notebook is not None else "",
                reading=req.reading,
            )

        system = make_system(has_images=bool(parts), unavailable=bool(req.images) and not parts)
        user_text = f"{req.speaker}: {req.text}" if req.text else f"{req.speaker} sent an image."
        user_content: Any = [{"type": "text", "text": user_text}, *parts] if parts else user_text

        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        messages.extend(self.memory.history(key))
        messages.append({"role": "user", "content": user_content})

        try:
            try:
                result = await self.chain.chat(messages, vision=bool(parts))
            except LLMError:
                if not parts:
                    raise
                log.info("Image request failed on every provider; answering without the image")
                parts = []  # no provider could take the image: say so honestly instead of failing outright
                messages[0]["content"] = make_system(has_images=False, unavailable=True)
                messages[-1]["content"] = user_text
                result = await self.chain.chat(messages, vision=False)
            text = clean_model_text(result.text)
            data = extract_json(text) if _looks_like_json(text) else None
            used_sources: list[str] = []

            if data and isinstance(data.get("lookup"), list) and sources:
                found = await self._run_lookups(data["lookup"], sources)
                if found:
                    used_sources = [name for name, _ in found]
                    followup = "LOOKUP RESULTS (fetched just now, trustworthy):\n" + "\n\n".join(body for _, body in found)
                    messages.append({"role": "assistant", "content": result.text})
                    messages.append({"role": "user", "content": followup + "\n\nNow answer the person's message using these results."})
                    result = await self.chain.chat(messages, vision=False)
                    text = clean_model_text(result.text)
                    data = extract_json(text) if _looks_like_json(text) else None
                else:
                    messages.append({"role": "assistant", "content": result.text})
                    messages.append({"role": "user", "content": "The lookup found nothing. Answer as well as you honestly can and say what to verify."})
                    result = await self.chain.chat(messages, vision=False)
                    text = clean_model_text(result.text)
                    data = extract_json(text) if _looks_like_json(text) else None
        except LLMNotConfigured as exc:
            if req.images and not self.chain.vision_available and self.chain.configured:
                return self._fail(req.user_id, "no_vision")
            return self._fail_for(req.user_id, exc)
        except Exception as exc:
            return self._fail_for(req.user_id, exc)

        try:
            reply = self._shape(data, text, style, used_sources)
        except Exception:
            log.exception("Failed to shape a reply")
            return self._fail(req.user_id, "unexpected")
        reply.provider = result.provider

        if self.memory.enabled:
            self.memory.add(key, "user", user_text)
            self.memory.add(key, "assistant", truncate(_memory_text(data, text), 900))
        return reply

    def _shape(self, data: dict | None, text: str, style: str, sources: list[str]) -> Reply:
        if data and style != "plain":
            embed = renderers.render_card(data, text, avatar_url=self.avatar_url)
            if embed is not None:
                if sources and not (embed.footer and "Source" in (embed.footer.text or "")):
                    embed.set_footer(text=truncate(f"{embed.footer.text} • Source: {', '.join(sources)}", 2048))
                return Reply("card", embed=embed, sources=sources)
        if data:  # JSON that is not a known card (or style=plain): turn it into readable chat text, never show braces
            text = _flatten(data) or error_line("bad")
        text = neutralize_mentions(text).strip()
        if text.lower().startswith("violet:"):
            text = text[7:].strip()
        text = truncate(text, MAX_TEXT_REPLY)
        if sources:
            text += f"\n-# Source: {', '.join(sources)}"
        return Reply("text", text=text, sources=sources)

    async def _run_lookups(self, items: list, allowed: list[str]) -> list[tuple[str, str]]:
        wanted: list[tuple[str, str]] = []
        for item in items[:2]:
            if isinstance(item, dict):
                src, q = str(item.get("source", "")).lower().strip(), str(item.get("query", "")).strip()
                if src in allowed and q:
                    wanted.append((src, q))
        results = await asyncio.gather(*(self.lookups.run(s, q) for s, q in wanted))
        label = {"steam": "Steam", "anime": "AniList", "wiki": "Wikipedia", "web": "Web search"}
        return [(label[s], body) for (s, _), body in zip(wanted, results) if body]

    # ------------------------------------------------------------------ structured requests
    async def generate(self, req: Request, *, mode: str = "normal") -> Reply:
        """/troubleshoot (optionally with screenshots) and the other structured kinds."""
        messages: list[dict[str, Any]] = [{"role": "system", "content": build_system_prompt(req.kind, req.topic, mode)}]
        parts: list[dict] = []
        if req.images and self.runtime.get("vision") and self.chain.vision_available:
            parts = await to_parts(self.session, list(req.images))
        content: Any = [{"type": "text", "text": req.prompt}, *parts] if parts else req.prompt
        messages.append({"role": "user", "content": content})

        try:
            result = await self.chain.chat(messages, vision=bool(parts))
            text = clean_model_text(result.text)
            data = extract_json(text)
            embed = self._render_structured(req, data, text)
        except Exception as exc:
            return self._fail_for(req.user_id, exc)
        return Reply("card", embed=embed, provider=result.provider)

    def _render_structured(self, req: Request, data: dict | None, text: str) -> discord.Embed:
        av = self.avatar_url
        if req.kind == "troubleshoot":
            return renderers.render_troubleshoot(data, text, subject=req.subject, avatar_url=av)
        if req.kind == "compare":
            return renderers.render_compare(data, text, first=req.first, second=req.second, avatar_url=av)
        if req.kind == "recommend":
            return renderers.render_recommend(data, text, category=req.category, avatar_url=av)
        return renderers.render_info(data, text, avatar_url=av)

    # ------------------------------------------------------------------ small helper for scheduled features
    async def write(self, system: str, user: str, *, max_tokens: int = 400) -> str | None:
        """One-shot text generation for background features (weekly letter). Returns None on any failure."""
        try:
            result = await self.chain.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=max_tokens
            )
        except Exception:
            return None
        return clean_model_text(result.text)


def _looks_like_json(text: str) -> bool:
    t = text.lstrip()
    return t.startswith("{") or t.startswith("```") or ('{"' in t[:200] and t.rstrip().endswith("}"))


def _memory_text(data: dict | None, text: str) -> str:
    if data:
        for key in ("answer", "summary", "diagnosis", "verdict", "advice", "headline"):
            if isinstance(data.get(key), str) and data[key].strip():
                return data[key].strip()
    return text


def _flatten(data: dict) -> str:
    lines: list[str] = []
    for key in ("answer", "summary", "diagnosis", "verdict", "advice", "text", "reply"):
        v = data.get(key)
        if isinstance(v, str) and v.strip():
            lines.append(v.strip())
    steps = as_str_list(data.get("steps"), limit=7, item_limit=220)
    lines += [f"{i}. {step}" for i, step in enumerate(steps, 1)]
    lines += [f"- {fact}" for fact in as_str_list(data.get("facts"), limit=6, item_limit=220)]
    picks = data.get("picks")
    for pick in picks if isinstance(picks, list) else []:
        if isinstance(pick, dict) and isinstance(pick.get("name"), str) and pick["name"].strip():
            why = pick.get("why") if isinstance(pick.get("why"), str) else ""
            lines.append(f"- {pick['name'].strip()}" + (f": {why.strip()}" if why.strip() else ""))
    return "\n".join(lines)
