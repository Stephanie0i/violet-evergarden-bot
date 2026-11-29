"""Small, attribution-aware image lookup for Violet's /explain command.

Uses public Wikimedia Commons, AniList and Wikipedia APIs. Images are hot-linked from
those providers; Violet does not download, rehost, or claim ownership of them.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
from dataclasses import dataclass, field, replace
from urllib.parse import quote

import aiohttp

log = logging.getLogger("violet.visual_search")

COMMONS_API = "https://commons.wikimedia.org/w/api.php"
ANILIST_API = "https://graphql.anilist.co"
WIKI_API = "https://en.wikipedia.org/w/api.php"


@dataclass(frozen=True)
class VisualAsset:
    title: str
    image_url: str
    source_url: str
    credit: str = ""


@dataclass(frozen=True)
class VisualResult:
    title: str
    summary: str = ""
    source_url: str = ""
    assets: tuple[VisualAsset, ...] = field(default_factory=tuple)
    facts: tuple[str, ...] = field(default_factory=tuple)


class VisualSearch:
    """Searches image-bearing public sources; failures are returned as empty results."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self.session = session

    async def search(self, category: str, query: str) -> VisualResult | None:
        category = (category or "auto").strip().lower()
        if category == "manga":
            category = "anime"  # AniList holds both; one pipeline
        query = re.sub(r"\s+", " ", (query or "")).strip()[:120]
        if len(query) < 2 or category not in {"tech", "product", "anime", "movie", "general", "auto"}:
            return None
        try:
            return await asyncio.wait_for(self._search(category, query), timeout=14)
        except (asyncio.TimeoutError, aiohttp.ClientError, ValueError, KeyError, TypeError) as exc:
            log.info("Visual search failed for %s %r: %s", category, query, exc)
            return None
        except Exception:
            log.exception("Unexpected visual search failure for %s %r", category, query)
            return None

    async def _json(self, url: str, *, params=None, payload=None):
        timeout = aiohttp.ClientTimeout(total=10)
        if payload is not None:
            async with self.session.post(url, json=payload, timeout=timeout) as response:
                if response.status != 200:
                    return {}
                return await response.json(content_type=None)
        async with self.session.get(url, params=params, timeout=timeout) as response:
            if response.status != 200:
                return {}
            return await response.json(content_type=None)

    async def _search(self, category: str, query: str) -> VisualResult | None:
        """Try the best source(s) with several phrasings; the first result that has images wins."""
        best: VisualResult | None = None  # a text-only answer is kept as a last resort
        for variant in _variants(query, category):
            if category == "anime":
                result = await self._anilist(variant)
            elif category == "movie":
                result = await self._wikipedia(variant, hints=(" film", " TV series", ""))
            elif category in {"auto", "general"}:
                # Unknown kind of subject: anime/manga/characters first (strict match), then encyclopedia + photos.
                result = await self._anilist(variant)
                if not (result and result.assets):
                    result = await self._reference(variant, "general") or result
            else:  # tech / product: an encyclopedia summary plus real photos
                result = await self._reference(variant, category)
            if result and result.assets:
                return _trim(result, category)
            if result and best is None:
                best = result
        # Last resort for any category: bare Commons images.
        for variant in _variants(query, category)[:2]:
            assets = await self._commons(variant, category)
            if assets:
                summary = best.summary if best else ""
                return _trim(VisualResult(title=best.title if best else query, summary=summary,
                                          source_url=best.source_url if best else "https://commons.wikimedia.org/",
                                          assets=tuple(assets), facts=best.facts if best else ()), category)
        return best if best and best.summary else None

    async def _reference(self, query: str, category: str) -> VisualResult | None:
        """Wikipedia text (so the explanation has real evidence) + Commons photos, fetched together."""
        wiki, assets = await asyncio.gather(self._wikipedia(query, hints=("",)), self._commons(query, category), return_exceptions=True)
        wiki = None if isinstance(wiki, BaseException) else wiki
        assets = [] if isinstance(assets, BaseException) else assets
        merged = list(assets)
        if wiki:
            for a in wiki.assets:
                if all(a.image_url != m.image_url for m in merged):
                    merged.insert(0, a)  # the article lead image is usually the most on-topic
        if not merged and not (wiki and wiki.summary):
            return None
        return VisualResult(title=wiki.title if wiki else query, summary=wiki.summary if wiki else "Images from Wikimedia Commons.",
                            source_url=wiki.source_url if wiki else "https://commons.wikimedia.org/", assets=tuple(merged[:3]))

    async def _commons(self, query: str, category: str) -> list[VisualAsset]:
        terms = query
        if category == "tech":
            terms = f"{query} computer hardware"
        elif category == "product":
            terms = f"{query} product"
        data = await self._json(COMMONS_API, params={
            "action": "query", "format": "json", "generator": "search", "gsrsearch": terms,
            "gsrnamespace": 6, "gsrlimit": 8, "prop": "imageinfo", "iiprop": "url|extmetadata",
            "iiurlwidth": 1000,
        })
        pages = ((data.get("query") or {}).get("pages") or {})
        if isinstance(pages, list):
            iterable = pages
        elif isinstance(pages, dict):
            iterable = pages.values()
        else:
            return []
        assets: list[VisualAsset] = []
        query_tokens = _tokens(query)
        for page in iterable:
            if not isinstance(page, dict):
                continue
            info_list = page.get("imageinfo") or []
            info = info_list[0] if info_list and isinstance(info_list[0], dict) else {}
            image_url = info.get("thumburl") or info.get("url")
            source_url = info.get("descriptionurl") or f"https://commons.wikimedia.org/wiki/{quote(str(page.get('title', '')).replace(' ', '_'))}"
            if not _safe_http(image_url) or not _safe_http(source_url):
                continue
            if not re.search(r"\.(?:jpe?g|png|webp)(?:\?|$)", image_url, re.I):
                continue  # skip svg logos, pdf, audio, video
            meta = info.get("extmetadata") or {}
            license_name = _meta_value(meta.get("LicenseShortName"))
            artist = _plain(_meta_value(meta.get("Artist")))
            credit = " · ".join(x for x in (artist[:100], license_name[:50]) if x)
            file_title = _plain(str(page.get("title") or query))
            if query_tokens and not (query_tokens & _tokens(file_title)):
                continue  # Commons full-text search can match captions only; keep images whose name is on-topic
            assets.append(VisualAsset(file_title, image_url, source_url, credit))
            if len(assets) >= 3:
                break
        return assets

    async def _anilist(self, query: str) -> VisualResult | None:
        """AniList works AND characters: a character name returns that character, a title returns the work."""
        gql_char = """query($q:String){Page(perPage:3){characters(search:$q,sort:SEARCH_MATCH){name{full native alternative} image{large} description(asHtml:false) siteUrl media(perPage:1,sort:POPULARITY_DESC){nodes{title{english romaji} siteUrl}}}}}"""
        gql_media = """query($q:String){Page(perPage:3){media(search:$q,sort:SEARCH_MATCH){title{english romaji native} synonyms description(asHtml:false) siteUrl format status episodes chapters volumes seasonYear startDate{year} genres coverImage{extraLarge large} characters(sort:RELEVANCE,perPage:2){nodes{name{full} image{large} siteUrl}}}}}"""
        chars_data, media_data = await asyncio.gather(
            self._json(ANILIST_API, payload={"query": gql_char, "variables": {"q": query}}),
            self._json(ANILIST_API, payload={"query": gql_media, "variables": {"q": query}}),
            return_exceptions=True,
        )
        chars = [] if isinstance(chars_data, BaseException) else ((((chars_data or {}).get("data") or {}).get("Page") or {}).get("characters") or [])
        media = [] if isinstance(media_data, BaseException) else ((((media_data or {}).get("data") or {}).get("Page") or {}).get("media") or [])
        q_tokens = _tokens(query)

        def _title_tokens(m) -> set[str]:
            t = m.get("title") or {}
            return _tokens(" ".join([str(t.get(k) or "") for k in ("english", "romaji", "native")] + [str(x) for x in m.get("synonyms") or []]))

        # "naruto" means the series; "naruto uzumaki" means the character. A character wins only when the query
        # names them completely AND no series title already matches the query.
        work_matches = any(q_tokens and q_tokens <= _title_tokens(m) for m in media)
        for char in ([] if work_matches else chars):
            names = char.get("name") or {}
            haystack = _tokens(" ".join([str(names.get("full") or ""), str(names.get("native") or "")] + [str(x) for x in names.get("alternative") or []]))
            if q_tokens and q_tokens <= haystack and _safe_http((char.get("image") or {}).get("large")):
                work = (((char.get("media") or {}).get("nodes")) or [{}])[0]
                wt = work.get("title") or {}
                work_title = wt.get("english") or wt.get("romaji") or ""
                facts = [f"Character from: {work_title}"] if work_title else []
                image = char["image"]["large"]
                assets = [VisualAsset(str(names.get("full") or query), image, char.get("siteUrl") or "https://anilist.co/", "AniList")]
                return VisualResult(title=str(names.get("full") or query), summary=_plain_spoiler_free(str(char.get("description") or ""))[:1000],
                                    source_url=char.get("siteUrl") or "https://anilist.co/", assets=tuple(assets), facts=tuple(facts))

        if not media:
            return None
        # Prefer the entry whose title/synonyms contain all query words; otherwise AniList's best match.
        item = max(media, key=lambda m: len(q_tokens & _title_tokens(m)))
        # AniList always returns its closest guess; accept it only when most of the query words really appear in a title.
        if q_tokens and len(q_tokens & _title_tokens(item)) / len(q_tokens) < 0.6:
            return None
        titles = item.get("title") or {}
        title = titles.get("english") or titles.get("romaji") or query
        cover = item.get("coverImage") or {}
        assets: list[VisualAsset] = []
        cover_url = cover.get("extraLarge") or cover.get("large")
        if _safe_http(cover_url):
            assets.append(VisualAsset(f"{title} — cover", cover_url, item.get("siteUrl") or "https://anilist.co/", "AniList"))
        for char in ((item.get("characters") or {}).get("nodes") or []):
            image = ((char.get("image") or {}).get("large"))
            if _safe_http(image):
                name = ((char.get("name") or {}).get("full")) or "Character"
                assets.append(VisualAsset(str(name), image, char.get("siteUrl") or item.get("siteUrl") or "https://anilist.co/", "AniList"))
            if len(assets) >= 3:
                break
        facts = []
        if item.get("format"):
            facts.append(str(item["format"]))
        if item.get("episodes"):
            facts.append(f"{item['episodes']} episodes")
        if item.get("chapters"):
            facts.append(f"{item['chapters']} chapters")
        if item.get("volumes"):
            facts.append(f"{item['volumes']} volumes")
        if item.get("status"):
            facts.append(str(item["status"]).replace("_", " ").title())
        year = item.get("seasonYear") or ((item.get("startDate") or {}).get("year"))
        if year:
            facts.append(str(year))
        if item.get("genres"):
            facts.append("Genres: " + ", ".join(str(x) for x in item["genres"][:5]))
        summary = _plain_spoiler_free(str(item.get("description") or ""))
        return VisualResult(title=str(title), summary=summary[:1200], source_url=item.get("siteUrl") or "https://anilist.co/",
                            assets=tuple(assets), facts=tuple(facts)) if assets or summary else None

    async def _wikipedia(self, query: str, hints: tuple[str, ...] = ("",)) -> VisualResult | None:
        q_tokens = _tokens(query)
        for hint in hints:
            data = await self._json(WIKI_API, params={
                "action": "query", "format": "json", "generator": "search", "gsrsearch": f"{query}{hint}",
                "gsrlimit": 3, "prop": "extracts|pageimages|info", "exintro": 1, "explaintext": 1, "exlimit": 3,
                "piprop": "thumbnail|original", "pithumbsize": 1000, "inprop": "url",
            })
            pages = ((data.get("query") or {}).get("pages") or {})
            items = list(pages.values()) if isinstance(pages, dict) else list(pages or [])
            items = [p for p in items if isinstance(p, dict)]
            # best Wikipedia ranking first, but prefer pages whose title shares words with the query and skip disambiguation pages
            items.sort(key=lambda p: (p.get("index") or 99))
            items = [p for p in items if "may refer to" not in str(p.get("extract") or "")[:200]]
            items.sort(key=lambda p: -len(q_tokens & _tokens(str(p.get("title") or ""))))
            for page in items[:2]:
                title = str(page.get("title") or query)
                if q_tokens and not (q_tokens & _tokens(title)):
                    continue
                thumb = page.get("thumbnail") or {}
                original = page.get("original") or {}
                image = thumb.get("source") or original.get("source")
                page_url = page.get("fullurl") or f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
                assets = (VisualAsset(title, image, page_url, "Wikipedia"),) if _safe_http(image) and _safe_http(page_url) else ()
                summary = _plain(str(page.get("extract") or ""))[:1200]
                if assets or summary:
                    return VisualResult(title, summary, page_url, assets)
        return None


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[^\W_]+", (text or "").casefold()) if len(t) > 1}


def _variants(query: str, category: str) -> list[str]:
    """Alternative phrasings to retry with when the first search finds nothing."""
    base = re.sub(r"[\"'`“”]", "", query).strip()
    out = [base]
    stripped = re.sub(r"\b(?:the|a|an|of|vs\.?|versus|explain|what is|what's)\b", " ", base, flags=re.I)
    stripped = re.sub(r"\s+", " ", stripped).strip()
    if stripped and stripped != base:
        out.append(stripped)
    words = (stripped or base).split()
    if category in {"tech", "product"}:
        out.append(f"{stripped or base} hardware" if category == "tech" else f"{stripped or base} device")
        if len(words) > 2:
            out.append(" ".join(words[:2]))  # "Samsung Galaxy S24 Ultra 512GB" -> "Samsung Galaxy"
    if category in {"anime", "auto", "general"}:
        out.extend(_romaji_variants(base))  # spelling-by-ear fixes come before any shortening
    if category not in {"tech", "product"} and len(words) > 2:
        out.append(" ".join(words[:2]))
    seen, result = set(), []
    for v in out:
        if v and v.casefold() not in seen:
            seen.add(v.casefold())
            result.append(v)
    return result[:7]


def _plain_spoiler_free(value: str) -> str:
    """AniList hides spoilers as ~!text!~ — drop them by default."""
    value = re.sub(r"~!.*?!~", " ", value or "", flags=re.S)
    value = re.sub(r"<br\s*/?>", " ", value, flags=re.I)
    return _plain(value)


def _safe_http(value) -> bool:
    return isinstance(value, str) and value.startswith(("https://", "http://")) and len(value) < 2000


def _meta_value(value) -> str:
    if isinstance(value, dict):
        return str(value.get("value") or "")
    return str(value or "")


def _plain(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", html.unescape(value or ""))
    return re.sub(r"\s+", " ", value).strip()


_ROMAJI = (("dh", "ch"), ("sh", "s"), ("ou", "o"), ("oo", "o"), ("uu", "u"), ("ji", "zi"), ("tsu", "tu"))


def _romaji_variants(query: str) -> list[str]:
    """Members type Japanese titles by ear ("wadadhi" for "Wadachi"): try common spelling swaps."""
    low = query.casefold()
    out: list[str] = []
    for a, b in _ROMAJI:
        if a in low:
            out.append(low.replace(a, b))
        if b in low and a != b:
            out.append(low.replace(b, a))
    return [v for v in out if v != low]


def _trim(result: VisualResult, category: str) -> VisualResult:
    """Keep answers simple: one photo for stories and general subjects, two for hardware and products."""
    limit = 2 if category in {"tech", "product"} else 1
    if len(result.assets) <= limit:
        return result
    return replace(result, assets=result.assets[:limit])
