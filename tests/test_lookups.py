"""lookups.py (Steam / AniList / Wikipedia / Tavily) and vision.py.

IMPORTANT: the payloads below are written from the public API documentation, NOT recorded from live servers (the build
sandbox has no internet). They prove Violet parses those shapes and never raises; they do not prove the live APIs still
look like this. The first-run checklist in HANDOVER.md covers the live check."""
import asyncio
import base64
import unittest
from types import SimpleNamespace

import aiohttp

from tests.fakes import FakeResponse, FakeSession
from violet import vision
from violet.lookups import Lookups, _plain


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


STEAM_SEARCH = {"total": 2, "items": [
    {"type": "app", "name": "ELDEN RING", "id": 1245620, "price": {"currency": "USD", "initial": 5999, "final": 5999}},
    {"type": "app", "name": "ELDEN RING Shadow of the Erdtree", "id": 2778580},
]}
STEAM_APP = {"1245620": {"success": True, "data": {
    "name": "ELDEN RING", "is_free": False,
    "short_description": "THE NEW FANTASY ACTION RPG. <b>Rise</b>, Tarnished &amp; be guided by grace.",
    "release_date": {"coming_soon": False, "date": "24 Feb, 2022"},
    "price_overview": {"currency": "USD", "final_formatted": "$59.99", "discount_percent": 20},
    "metacritic": {"score": 94, "url": "https://example"},
    "genres": [{"id": "25", "description": "Action"}, {"id": "3", "description": "RPG"}],
    "pc_requirements": {
        "minimum": "<strong>Minimum:</strong><br><ul class=\"bb_ul\"><li><strong>OS *:</strong> Windows 10<br></li>"
                   "<li><strong>Memory:</strong> 12 GB RAM<br></li></ul>",
        "recommended": "<strong>Recommended:</strong><br><ul><li><strong>Memory:</strong> 16 GB RAM<br></li></ul>",
    },
}}}
ANILIST = {"data": {"Page": {"media": [{
    "title": {"romaji": "Violet Evergarden", "english": "Violet Evergarden"}, "format": "TV", "status": "FINISHED",
    "episodes": 13, "season": "WINTER", "seasonYear": 2018, "averageScore": 84, "genres": ["Drama", "Fantasy", "Slice of Life"],
    "studios": {"nodes": [{"name": "Kyoto Animation"}]}, "nextAiringEpisode": None,
}]}}}
WIKI_SEARCH = {"query": {"search": [{"title": "Elden Ring", "pageid": 1}]}}
WIKI_SUMMARY = {"title": "Elden Ring", "extract": "Elden Ring is a 2022 action role-playing game developed by FromSoftware."}
TAVILY = {"results": [
    {"title": "Elden Ring patch notes", "url": "https://example.com/a", "content": "Patch 1.10 changes <b>balance</b>."},
    {"title": "", "url": "https://example.com/skip", "content": "ignored: no title"},
]}


def make(script=None, *, tavily="", clock=None, **kw):
    session = FakeSession(script or {})
    return Lookups(session, tavily_key=tavily, clock=clock or Clock(), **kw), session


class SteamTests(unittest.IsolatedAsyncioTestCase):
    def script(self):
        return {"storesearch": FakeResponse(200, STEAM_SEARCH), "appdetails": FakeResponse(200, STEAM_APP)}

    async def test_full_fact_sheet(self):
        lookups, session = make(self.script())
        text = await lookups.run("steam", "Elden Ring")
        self.assertIn("Steam: ELDEN RING (app 1245620)", text)
        self.assertIn("Tarnished & be guided by grace", text)  # entities decoded
        self.assertIn("Released: 24 Feb, 2022", text)
        self.assertIn("Price (US store): $59.99 (20% off)", text)
        self.assertIn("Metacritic: 94", text)
        self.assertIn("Genres: Action, RPG", text)
        self.assertIn("PC Minimum:", text)
        self.assertIn("12 GB RAM", text)
        self.assertNotIn("<", text)  # HTML stripped
        self.assertNotIn("&amp;", text)
        self.assertLessEqual(len(text), 1500)

    async def test_requests_use_the_first_hit(self):
        lookups, session = make(self.script())
        await lookups.run("steam", "Elden Ring")
        self.assertEqual(session.calls[0]["params"]["term"], "Elden Ring")
        self.assertEqual(session.calls[1]["params"]["appids"], 1245620)

    async def test_free_to_play_and_coming_soon(self):
        app = {"7": {"success": True, "data": {"name": "Free Game", "is_free": True,
                                               "release_date": {"coming_soon": True, "date": "Q4 2026"}}}}
        lookups, _ = make({"storesearch": FakeResponse(200, {"items": [{"type": "app", "name": "Free Game", "id": 7}]}),
                           "appdetails": FakeResponse(200, app)})
        text = await lookups.run("steam", "free game")
        self.assertIn("Price: free to play", text)
        self.assertIn("Releases: Q4 2026", text)

    async def test_no_results(self):
        lookups, _ = make({"storesearch": FakeResponse(200, {"total": 0, "items": []})})
        self.assertEqual(await lookups.run("steam", "zzzz nothing"), "")

    async def test_dlc_and_bundles_are_ignored(self):
        lookups, _ = make({"storesearch": FakeResponse(200, {"items": [{"type": "sub", "name": "Bundle", "id": 1}]})})
        self.assertEqual(await lookups.run("steam", "bundle"), "")

    async def test_details_unavailable_still_says_something_useful(self):
        lookups, _ = make({"storesearch": FakeResponse(200, STEAM_SEARCH),
                           "appdetails": FakeResponse(200, {"1245620": {"success": False}})})
        self.assertIn("no details were available", await lookups.run("steam", "elden ring"))

    async def test_missing_optional_parts_do_not_crash(self):
        app = {"1245620": {"success": True, "data": {"name": "Bare", "pc_requirements": []}}}
        lookups, _ = make({"storesearch": FakeResponse(200, STEAM_SEARCH), "appdetails": FakeResponse(200, app)})
        self.assertEqual(await lookups.run("steam", "bare"), "Steam: Bare (app 1245620)")


class AnimeWikiWebTests(unittest.IsolatedAsyncioTestCase):
    async def test_anime(self):
        lookups, session = make({"anilist": FakeResponse(200, ANILIST)})
        text = await lookups.run("anime", "Violet Evergarden")
        self.assertIn("AniList: Violet Evergarden", text)
        self.assertIn("TV · FINISHED · 13 episodes · Winter 2018", text)
        self.assertIn("Average score: 84/100", text)
        self.assertIn("Studio: Kyoto Animation", text)
        self.assertIn("Genres: Drama, Fantasy, Slice of Life", text)
        self.assertEqual(session.calls[0]["method"], "POST")
        self.assertEqual(session.calls[0]["json"]["variables"], {"q": "Violet Evergarden"})

    async def test_anime_airing_episode(self):
        data = {"data": {"Page": {"media": [{"title": {"romaji": "X"}, "nextAiringEpisode": {"airingAt": 1790000000, "episode": 5}}]}}}
        lookups, _ = make({"anilist": FakeResponse(200, data)})
        text = await lookups.run("anime", "x show")
        self.assertIn("Next episode (5)", text)
        self.assertIn("<t:1790000000:F>", text)

    async def test_anime_empty(self):
        for body in ({"data": {"Page": {"media": []}}}, {"data": None}, {}, None):
            lookups, _ = make({"anilist": FakeResponse(200, body)})
            self.assertEqual(await lookups.run("anime", "nothing"), "", body)

    async def test_wikipedia_english(self):
        lookups, session = make({"w/api.php": FakeResponse(200, WIKI_SEARCH), "page/summary": FakeResponse(200, WIKI_SUMMARY)})
        text = await lookups.run("wiki", "Elden Ring")
        self.assertTrue(text.startswith("Wikipedia (en): Elden Ring\n"))
        self.assertIn("FromSoftware", text)
        self.assertIn("en.wikipedia.org", session.calls[0]["url"])
        self.assertIn("/Elden_Ring", session.calls[1]["url"])

    async def test_wikipedia_arabic_for_arabic_queries(self):
        lookups, session = make({"w/api.php": FakeResponse(200, {"query": {"search": [{"title": "فيوليت إيفرجاردن"}]}}),
                                 "page/summary": FakeResponse(200, {"extract": "مسلسل أنمي."})})
        text = await lookups.run("wiki", "فيوليت")
        self.assertIn("Wikipedia (ar)", text)
        self.assertIn("ar.wikipedia.org", session.calls[0]["url"])

    async def test_wikipedia_empty_cases(self):
        lookups, _ = make({"w/api.php": FakeResponse(200, {"query": {"search": []}})})
        self.assertEqual(await lookups.run("wiki", "qwertyuiop"), "")
        lookups, _ = make({"w/api.php": FakeResponse(200, WIKI_SEARCH), "page/summary": FakeResponse(200, {"extract": ""})})
        self.assertEqual(await lookups.run("wiki", "Elden Ring"), "")

    async def test_web_needs_a_key(self):
        lookups, session = make({"tavily": FakeResponse(200, TAVILY)})
        self.assertEqual(lookups.sources, ["steam", "anime", "wiki"])
        self.assertEqual(await lookups.run("web", "elden ring patch"), "")
        self.assertEqual(session.calls, [])

    async def test_web_with_key(self):
        lookups, session = make({"tavily": FakeResponse(200, TAVILY)}, tavily="tvly-123")
        self.assertEqual(lookups.sources, ["steam", "anime", "wiki", "web"])
        text = await lookups.run("web", "elden ring patch")
        self.assertTrue(text.startswith("Web search results:"))
        self.assertIn("Elden Ring patch notes: Patch 1.10 changes balance.", text)
        self.assertNotIn("ignored", text)  # entries without a title are skipped
        self.assertEqual(session.calls[0]["headers"]["Authorization"], "Bearer tvly-123")

    async def test_web_with_no_usable_results(self):
        lookups, _ = make({"tavily": FakeResponse(200, {"results": [{"content": "no title"}]})}, tavily="k")
        self.assertEqual(await lookups.run("web", "anything"), "")


class RobustnessTests(unittest.IsolatedAsyncioTestCase):
    async def test_never_raises(self):
        failures = [
            FakeResponse(500), FakeResponse(429), FakeResponse(200, bad_json=True), FakeResponse(200, None),
            FakeResponse(200, ["unexpected", "list"]), FakeResponse(200, {"items": "nope"}),
            aiohttp.ClientError("dns"), asyncio.TimeoutError(), RuntimeError("boom"), ValueError("weird"),
        ]
        for source in ("steam", "anime", "wiki", "web"):
            for failure in failures:
                lookups, _ = make({"": failure}, tavily="k")
                self.assertEqual(await lookups.run(source, "some query"), "", (source, failure))

    async def test_bad_input_makes_no_requests(self):
        lookups, session = make({"": FakeResponse(200, {})})
        for source, query in (("", "q"), ("nope", "query"), ("steam", ""), ("steam", " x "), (None, None), ("steam", None)):
            self.assertEqual(await lookups.run(source, query), "", (source, query))
        self.assertEqual(session.calls, [])

    async def test_source_and_query_are_normalised(self):
        lookups, session = make({"storesearch": FakeResponse(200, {"items": []})})
        await lookups.run("  STEAM ", "  " + "x" * 300)
        self.assertEqual(len(session.calls[0]["params"]["term"]), 120)

    async def test_results_are_cached_until_the_ttl(self):
        clock = Clock()
        lookups, session = make({"w/api.php": FakeResponse(200, WIKI_SEARCH), "page/summary": FakeResponse(200, WIKI_SUMMARY)},
                                clock=clock, ttl=600)
        first = await lookups.run("wiki", "Elden Ring")
        self.assertEqual(await lookups.run("wiki", "elden ring"), first)  # case-insensitive key
        self.assertEqual(session.count(), 2)  # search + summary, once
        clock.t += 601
        await lookups.run("wiki", "Elden Ring")
        self.assertEqual(session.count(), 4)

    async def test_failures_and_empty_results_are_not_cached(self):
        lookups, session = make({"storesearch": [FakeResponse(500), FakeResponse(200, {"items": []}), FakeResponse(200, {"items": []})]})
        for _ in range(3):
            await lookups.run("steam", "flaky game")
        self.assertEqual(session.count("storesearch"), 3)

    async def test_cache_is_bounded(self):
        lookups, _ = make({"w/api.php": FakeResponse(200, WIKI_SEARCH), "page/summary": FakeResponse(200, WIKI_SUMMARY)})
        for i in range(130):
            await lookups.run("wiki", f"query number {i}")
        self.assertLessEqual(len(lookups._cache), 100)

    async def test_long_results_are_truncated(self):
        long_extract = {"extract": "word " * 2000}
        lookups, _ = make({"w/api.php": FakeResponse(200, WIKI_SEARCH), "page/summary": FakeResponse(200, long_extract)})
        self.assertLessEqual(len(await lookups.run("wiki", "Elden Ring")), 1500)

    async def test_custom_urls_for_testing_or_mirrors(self):
        lookups, session = make({"mirror.test": FakeResponse(200, {"items": []})}, urls={"steam_search": "http://mirror.test/search"})
        await lookups.run("steam", "anything")
        self.assertEqual(session.calls[0]["url"], "http://mirror.test/search")

    def test_plain_strips_markup(self):
        self.assertEqual(_plain("A<br>B &amp; <b>C</b>"), "A\nB & C")
        self.assertEqual(_plain("<ul><li>one</li><li>two</li></ul>").count("- "), 2)
        self.assertEqual(_plain(None), "")


# =========================================================================== vision
def att(url="https://cdn/x.png", content_type="image/png", size=1000):
    return SimpleNamespace(url=url, content_type=content_type, size=size)


class PickImagesTests(unittest.TestCase):
    def test_accepts_png_jpeg_webp(self):
        refs = vision.pick_images([att(content_type="image/png"), att(content_type="image/jpeg; charset=binary")])
        self.assertEqual([r.content_type for r in refs], ["image/png", "image/jpeg"])

    def test_filters(self):
        refs = vision.pick_images([
            att(content_type="image/gif"), att(content_type="application/pdf"), att(content_type=None),
            att(size=0), att(size=vision.MAX_BYTES + 1), att(content_type="IMAGE/WEBP", url="https://cdn/ok.webp"),
        ])
        self.assertEqual([r.url for r in refs], ["https://cdn/ok.webp"])

    def test_at_most_two(self):
        self.assertEqual(len(vision.pick_images([att(url=f"https://cdn/{i}.png") for i in range(6)])), vision.MAX_IMAGES)

    def test_size_boundary_and_empty_inputs(self):
        self.assertEqual(len(vision.pick_images([att(size=vision.MAX_BYTES)])), 1)
        self.assertEqual(vision.pick_images([]), [])
        self.assertEqual(vision.pick_images(None), [])


class ToPartsTests(unittest.IsolatedAsyncioTestCase):
    async def test_builds_data_urls(self):
        session = FakeSession({"cdn": FakeResponse(200, raw=b"\x89PNGdata")})
        parts = await vision.to_parts(session, [vision.ImageRef("https://cdn/a.png", "image/png", 8)])
        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0]["type"], "image_url")
        url = parts[0]["image_url"]["url"]
        self.assertTrue(url.startswith("data:image/png;base64,"))
        self.assertEqual(base64.b64decode(url.split(",", 1)[1]), b"\x89PNGdata")

    async def test_whole_image_is_received_not_just_the_first_chunk(self):
        raw = bytes(range(256)) * 40  # 10 KB: far more than one 'arrived' chunk
        session = FakeSession({"cdn": FakeResponse(200, raw=raw)})
        parts = await vision.to_parts(session, [vision.ImageRef("https://cdn/a.png", "image/png", len(raw))])
        self.assertEqual(base64.b64decode(parts[0]["image_url"]["url"].split(",", 1)[1]), raw)

    async def test_bad_downloads_are_skipped(self):
        ref = lambda n: vision.ImageRef(f"https://cdn/{n}.png", "image/png", 10)
        session = FakeSession({
            "cdn/bad": FakeResponse(404), "cdn/empty": FakeResponse(200, raw=b""),
            "cdn/huge": FakeResponse(200, raw=b"x" * (vision.MAX_BYTES + 50)),
            "cdn/ok": FakeResponse(200, raw=b"fine"),
        })
        parts = await vision.to_parts(session, [ref("bad"), ref("empty")])
        self.assertEqual(parts, [])
        parts = await vision.to_parts(session, [ref("huge"), ref("ok")])
        self.assertEqual(len(parts), 1)

    async def test_network_errors_are_skipped(self):
        for exc in (aiohttp.ClientError("reset"), asyncio.TimeoutError()):
            session = FakeSession({"cdn": exc})
            self.assertEqual(await vision.to_parts(session, [vision.ImageRef("https://cdn/a.png", "image/png", 10)]), [])

    async def test_caps_the_number_of_downloads(self):
        session = FakeSession({"cdn": FakeResponse(200, raw=b"img")})
        refs = [vision.ImageRef(f"https://cdn/{i}.png", "image/png", 3) for i in range(5)]
        self.assertEqual(len(await vision.to_parts(session, refs)), vision.MAX_IMAGES)
        self.assertEqual(session.count(), vision.MAX_IMAGES)


if __name__ == "__main__":
    unittest.main()
