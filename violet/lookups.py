"""Live facts from free public sources, so Violet stops guessing about prices, requirements and release news.

Sources (all optional and failure-proof): Steam store (no key), AniList (no key), Wikipedia (no key),
Tavily web search (needs TAVILY_API_KEY, 1,000 free searches/month at the time of writing).
Every function returns a short plain-text summary, or "" when nothing useful was found.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from collections import OrderedDict
from typing import Any
from urllib.parse import quote

import aiohttp

from .utils import truncate

log = logging.getLogger("violet.lookups")

STEAM_SEARCH = "https://store.steampowered.com/api/storesearch/"
STEAM_APP = "https://store.steampowered.com/api/appdetails"
ANILIST = "https://graphql.anilist.co"
WIKI_API = "https://{lang}.wikipedia.org/w/api.php"
WIKI_SUMMARY = "https://{lang}.wikipedia.org/api/rest_v1/page/summary/{title}"
TAVILY = "https://api.tavily.com/search"

SOURCES = ("steam", "anime", "wiki", "web")
_TAGS = re.compile(r"<[^>]+>")
_ARABIC = re.compile(r"[\u0600-\u06FF]")


def _plain(text: str) -> str:
    text = html.unescape(_TAGS.sub(" ", (text or "").replace("<br>", "\n").replace("<li>", "\n- ")))
    text = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", text)).strip()
    return re.sub(r" +([.,;:!?])", r"\1", text)  # tags became spaces: do not leave "word ." behind


class Lookups:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        tavily_key: str = "",
        urls: dict[str, str] | None = None,
        clock=time.monotonic,
        ttl: float = 600.0,
    ) -> None:
        self._session = session
        self._tavily_key = tavily_key
        self._urls = {"steam_search": STEAM_SEARCH, "steam_app": STEAM_APP, "anilist": ANILIST, "wiki_api": WIKI_API,
                      "wiki_summary": WIKI_SUMMARY, "tavily": TAVILY, **(urls or {})}
        self._clock = clock
        self._ttl = ttl
        self._cache: OrderedDict[tuple[str, str], tuple[float, str]] = OrderedDict()

    @property
    def sources(self) -> list[str]:
        return [s for s in SOURCES if s != "web" or self._tavily_key]

    # ------------------------------------------------------------------ public
    async def run(self, source: str, query: str) -> str:
        """Never raises. Returns a short text block, or "" if the source had nothing / failed."""
        source, query = (source or "").strip().lower(), (query or "").strip()[:120]
        if source not in self.sources or len(query) < 2:
            return ""
        key = (source, query.lower())
        hit = self._cache.get(key)
        if hit and self._clock() - hit[0] < self._ttl:
            self._cache.move_to_end(key)
            return hit[1]
        try:
            result = await asyncio.wait_for(getattr(self, f"_{source}")(query), timeout=12)
        except Exception as exc:  # network, parsing, anything
            log.info("Lookup %s(%r) failed: %s: %s", source, query, type(exc).__name__, exc)
            return ""
        result = truncate(result, 1500)
        if result:
            self._cache[key] = (self._clock(), result)
            while len(self._cache) > 100:
                self._cache.popitem(last=False)
        return result

    # ------------------------------------------------------------------ helpers
    async def _get_json(self, url: str, **kw: Any) -> Any:
        async with self._session.get(url, timeout=aiohttp.ClientTimeout(total=10), **kw) as resp:
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status}")
            return await resp.json(content_type=None)

    # ------------------------------------------------------------------ Steam
    async def _steam(self, query: str) -> str:
        found = await self._get_json(self._urls["steam_search"], params={"term": query, "l": "english", "cc": "US"})
        items = [i for i in (found.get("items") or []) if isinstance(i, dict) and i.get("type") in (None, "app")]
        if not items:
            return ""
        app_id = items[0].get("id")
        details = await self._get_json(self._urls["steam_app"], params={"appids": app_id, "cc": "US", "l": "english"})
        entry = (details or {}).get(str(app_id)) or {}
        data = entry.get("data") if entry.get("success") else None
        if not isinstance(data, dict):
            return f"Steam search found '{items[0].get('name')}' but no details were available."

        lines = [f"Steam: {data.get('name', items[0].get('name'))} (app {app_id})"]
        if data.get("short_description"):
            lines.append(truncate(_plain(data["short_description"]), 260))
        release = data.get("release_date") or {}
        if release.get("date"):
            lines.append(("Releases: " if release.get("coming_soon") else "Released: ") + str(release["date"]))
        if data.get("is_free"):
            lines.append("Price: free to play")
        else:
            price = data.get("price_overview") or {}
            if price.get("final_formatted"):
                off = f" ({price['discount_percent']}% off)" if price.get("discount_percent") else ""
                lines.append(f"Price (US store): {price['final_formatted']}{off}")
        meta = data.get("metacritic") or {}
        if meta.get("score"):
            lines.append(f"Metacritic: {meta['score']}")
        genres = [g.get("description") for g in data.get("genres") or [] if isinstance(g, dict) and g.get("description")]
        if genres:
            lines.append("Genres: " + ", ".join(genres[:4]))
        req = data.get("pc_requirements")
        if isinstance(req, dict):
            for label, key in (("Minimum", "minimum"), ("Recommended", "recommended")):
                if req.get(key):
                    lines.append(f"PC {label}: " + truncate(_plain(req[key]).replace("\n", "; "), 380))
        return "\n".join(lines)

    # ------------------------------------------------------------------ AniList
    async def _anime(self, query: str) -> str:
        gql = (
            "query($q:String){Page(perPage:3){media(search:$q,type:ANIME){title{romaji english} format status episodes "
            "season seasonYear averageScore genres studios(isMain:true){nodes{name}} nextAiringEpisode{airingAt episode}}}}"
        )
        async with self._session.post(
            self._urls["anilist"], json={"query": gql, "variables": {"q": query}}, timeout=aiohttp.ClientTimeout(total=10)
        ) as resp:
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status}")
            data = await resp.json(content_type=None)
        media = (((data or {}).get("data") or {}).get("Page") or {}).get("media") or []
        if not media:
            return ""
        m = media[0]
        title = (m.get("title") or {}).get("english") or (m.get("title") or {}).get("romaji") or query
        lines = [f"AniList: {title}"]
        bits = [str(m[k]) for k in ("format", "status") if m.get(k)]
        if m.get("episodes"):
            bits.append(f"{m['episodes']} episodes")
        if m.get("season") and m.get("seasonYear"):
            bits.append(f"{str(m['season']).title()} {m['seasonYear']}")
        if bits:
            lines.append(" · ".join(bits))
        if m.get("averageScore"):
            lines.append(f"Average score: {m['averageScore']}/100")
        studios = [n.get("name") for n in ((m.get("studios") or {}).get("nodes") or []) if n.get("name")]
        if studios:
            lines.append("Studio: " + ", ".join(studios[:2]))
        if m.get("genres"):
            lines.append("Genres: " + ", ".join(m["genres"][:4]))
        nxt = m.get("nextAiringEpisode")
        if isinstance(nxt, dict) and nxt.get("airingAt"):
            lines.append(f"Next episode ({nxt.get('episode')}) airs at unix time {nxt['airingAt']} (<t:{nxt['airingAt']}:F>)")
        return "\n".join(lines)

    # ------------------------------------------------------------------ Wikipedia
    async def _wiki(self, query: str) -> str:
        lang = "ar" if _ARABIC.search(query) else "en"
        found = await self._get_json(
            self._urls["wiki_api"].format(lang=lang),
            params={"action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": 1},
        )
        hits = ((found or {}).get("query") or {}).get("search") or []
        if not hits:
            return ""
        title = hits[0].get("title", "")
        summary = await self._get_json(self._urls["wiki_summary"].format(lang=lang, title=quote(title.replace(" ", "_"))))
        extract = _plain((summary or {}).get("extract") or "")
        return f"Wikipedia ({lang}): {title}\n{truncate(extract, 700)}" if extract else ""

    # ------------------------------------------------------------------ Tavily
    async def _web(self, query: str) -> str:
        async with self._session.post(
            self._urls["tavily"],
            json={"query": query, "max_results": 4, "search_depth": "basic", "include_answer": False},
            headers={"Authorization": f"Bearer {self._tavily_key}"},
            timeout=aiohttp.ClientTimeout(total=12),
        ) as resp:
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status}")
            data = await resp.json(content_type=None)
        lines = ["Web search results:"]
        for r in ((data or {}).get("results") or [])[:4]:
            if isinstance(r, dict) and r.get("title"):
                lines.append(f"- {truncate(str(r['title']), 90)}: {truncate(_plain(str(r.get('content', ''))), 260)} ({r.get('url', '')})")
        return "\n".join(lines) if len(lines) > 1 else ""
