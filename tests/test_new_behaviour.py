"""Conversation closers, Algerian small talk, "not talking to you", language hints, provider racing, the plain bot log,
and /explain search. Everything here is logic: no Discord connection and no network."""
import asyncio
import logging
import unittest
from types import SimpleNamespace as NS

from tests.helpers import requires_discord
from violet import llm
from violet.address import FollowupTracker, classify_closer, match_not_you, quick_reply
from violet.llm import AllProvidersFailed, LLMRateLimited, LLMUnavailable, ProviderChain
from violet.persona import QUICK_DZ, QUICK_EN, QUICK_FR, QUICK_SALAM, build_chat_prompt, language_hint
from violet.visual_search import VisualSearch, _plain_spoiler_free, _romaji_variants, _variants


class CloserTests(unittest.TestCase):
    def test_acknowledgements_end_the_exchange(self):
        for text in ("saha", "saha ma3lich", "Saaaha", "ok", "mli7", "ohoh mli7", "tmam", "khlas", "ok violet", "تمام", "معليش",
                     "wa alaykoum salam", "وعليكم السلام"):
            self.assertEqual(classify_closer(text), "ack", text)

    def test_plain_thanks_and_laughter(self):
        for text in ("sahit", "yaatik saha", "choukran", "thanks violet", "شكرا"):
            self.assertEqual(classify_closer(text), "thanks", text)
        for text in ("hhh", "lol", "mdr", "😂😂", "hhh violet"):
            self.assertEqual(classify_closer(text), "laugh", text)

    def test_real_messages_are_never_swallowed(self):
        for text in ("saha?", "ok but how do I install it", "ih", "hello", "ok so why does it crash", "", "violet"):
            self.assertIsNone(classify_closer(text), text)


class AlgerianSmallTalkTests(unittest.TestCase):
    def test_islamic_greeting_is_answered_in_arabic_in_any_language(self):
        for text in ("assalamu alaykum", "salam alaykoum", "As salam aleykoum", "السلام عليكم", "سلام عليكم ورحمة الله"):
            self.assertIn(quick_reply(text, "Sam"), QUICK_SALAM, text)

    def test_her_name_is_ignored_and_the_bare_name_is_a_presence_check(self):
        self.assertIsNotNone(quick_reply("hello violet", "Sam"))
        self.assertIsNotNone(quick_reply("thanks violet", "Sam"))
        for text in ("violet?", "Violet", "test", "are you there"):
            self.assertIn(quick_reply(text, "Sam"), QUICK_EN["presence"], text)

    def test_arabizi_and_french_get_the_right_language(self):
        for text in ("kifach rak", "lbas 3lik", "labes?"):
            self.assertIn(quick_reply(text, "Sam"), QUICK_DZ["how_are_you"], text)
        self.assertIn(quick_reply("wach tdir", "Sam"), QUICK_DZ["doing"])
        self.assertIn(quick_reply("tu fais quoi", "Sam"), QUICK_FR["doing"])
        self.assertIn(quick_reply("kayna?", "Sam"), QUICK_DZ["presence"])

    def test_real_questions_still_go_to_the_ai(self):
        for text in ("how do I overclock my GPU", "salam, how do I install python", "violet explain ryzen",
                     "lol that was funny but why did it crash"):
            self.assertIsNone(quick_reply(text, "Sam"), text)

    def test_the_same_line_is_never_repeated_back_to_back(self):
        picks = [quick_reply("thanks", "Sam") for _ in range(12)]
        self.assertTrue(all(a != b for a, b in zip(picks, picks[1:])))


class NotTalkingToYouTests(unittest.TestCase):
    def test_phrases_in_four_languages(self):
        for text in ("machi m3ak", "mchi nta", "manhdarch m3ak", "I'm not talking to you", "nobody asked you",
                     "je ne te parle pas", "pas toi", "ماشي معاك", "مانهدرش معاك", "ماكلمتكش"):
            self.assertTrue(match_not_you(text), text)
        for text in ("hello", "violet how are you", "machi mochkil", "ma3lich", "not bad", "what do you do"):
            self.assertFalse(match_not_you(text), text)

    def test_blocking_pauses_follow_ups_for_that_member_only(self):
        now = [0.0]
        tracker = FollowupTracker(150, clock=lambda: now[0])
        tracker.note_reply(1, 5)
        self.assertTrue(tracker.is_followup(1, 5))
        tracker.block(1, 5, 900)
        self.assertFalse(tracker.is_followup(1, 5))
        tracker.note_reply(1, 6)
        self.assertTrue(tracker.is_followup(1, 6))  # somebody else is not affected
        now[0] = 901
        tracker.note_reply(1, 5)
        self.assertTrue(tracker.is_followup(1, 5))  # the pause ends by itself


class LanguageHintTests(unittest.TestCase):
    def test_hints(self):
        self.assertIn("Algerian Darija in Arabic script", language_hint("معرفتش وش ندير في وقت كيما هذا"))
        self.assertIn("Arabizi", language_hint("wesh q9edt t9ol biha"))
        self.assertIn("speak Arabic", language_hint("اهدري عربية"))
        self.assertIn("French", language_hint("Je ne sais pas quoi faire, c'est ennuyeux"))
        self.assertIn("English", language_hint("how much do you know about music"))
        self.assertEqual(language_hint(""), "")

    def test_prompt_carries_the_hint_and_the_conversation_rules(self):
        prompt = build_chat_prompt(language="Algerian Darija in Arabic script")
        self.assertIn("LANGUAGE OF THIS MESSAGE: Algerian Darija", prompt)
        self.assertIn("End on a statement", prompt)


class Fake:
    def __init__(self, name, delay=0.0, fail=None, resting=False):
        self.name, self.delay, self.fail, self.resting = name, delay, fail, resting
        self.spec = NS(supports_vision=True)
        self.calls = 0
        self.cancelled = False

    async def chat(self, messages, *, vision=False, max_tokens=None, temperature=None, attempts=2):
        self.calls += 1
        try:
            await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        if self.fail:
            raise self.fail
        return f"from {self.name}"


class ProviderRaceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._min = llm.HEDGE_MIN
        llm.HEDGE_MIN = 0.05  # keep the tests fast; production waits at least 4 seconds

    def tearDown(self):
        llm.HEDGE_MIN = self._min

    def chain(self, clients, hedge=0.1):
        return ProviderChain(NS(providers=(), llm_max_concurrent=2), None, clients=clients, hedge_seconds=hedge)

    async def ask(self, chain):
        return await chain.chat([{"role": "user", "content": "hi"}])

    async def test_a_fast_first_provider_is_the_only_one_asked(self):
        a, b = Fake("A", 0.01), Fake("B", 0.01)
        self.assertEqual((await self.ask(self.chain([a, b]))).provider, "A")
        self.assertEqual((a.calls, b.calls), (1, 0))

    async def test_a_hanging_provider_is_raced_and_cancelled(self):
        a, b = Fake("A", 30), Fake("B", 0.01)
        chain = self.chain([a, b])
        self.assertEqual((await self.ask(chain)).provider, "B")
        self.assertTrue(a.cancelled)
        self.assertEqual(chain.stats.hedged, 1)

    async def test_a_failure_falls_through_at_once_even_while_another_is_slow(self):
        a, b, c = Fake("A", 30), Fake("B", 0.01, LLMUnavailable("down")), Fake("C", 0.01)
        # A hangs -> after the short race delay B starts, fails at once -> C starts immediately (no second wait)
        self.assertEqual((await asyncio.wait_for(self.ask(self.chain([a, b, c], hedge=0.1)), 1)).provider, "C")

    async def test_the_slow_one_can_still_win(self):
        a, b = Fake("A", 0.15), Fake("B", 2)
        self.assertEqual((await self.ask(self.chain([a, b], hedge=0.05))).provider, "A")
        self.assertTrue(b.cancelled)

    async def test_everything_failing_reports_every_provider(self):
        chain = self.chain([Fake("A", 0, LLMUnavailable("x")), Fake("B", 0, LLMRateLimited("y"))])
        with self.assertRaises(AllProvidersFailed) as ctx:
            await self.ask(chain)
        self.assertEqual(set(ctx.exception.failures), {"A", "B"})

    async def test_resting_providers_are_skipped_and_all_resting_fails(self):
        a, b = Fake("A", resting=True), Fake("B", 0.01)
        self.assertEqual((await self.ask(self.chain([a, b]))).provider, "B")
        self.assertEqual(a.calls, 0)
        with self.assertRaises(AllProvidersFailed):
            await self.ask(self.chain([Fake("A", resting=True)]))

    async def test_racing_can_be_switched_off(self):
        a, b = Fake("A", 0.2, LLMUnavailable("x")), Fake("B", 0.01)
        self.assertEqual((await self.ask(self.chain([a, b], hedge=0))).provider, "B")

    async def test_cancelling_the_request_cancels_the_racers(self):
        a = Fake("A", 30)
        task = asyncio.create_task(self.ask(self.chain([a, Fake("B", 30)])))
        await asyncio.sleep(0.05)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(a.cancelled)

    async def test_latency_is_learned(self):
        a = Fake("A", 0.02)
        chain = self.chain([a])
        await self.ask(chain)
        self.assertIsNotNone(a.avg_latency)


@requires_discord
class BotLogTests(unittest.IsolatedAsyncioTestCase):
    def make(self, channel_id=123):
        from violet.evergarden import botlog

        sent = []

        class Channel:
            async def send(self, embed=None, allowed_mentions=None):
                sent.append(embed)

        import discord

        bot = NS(
            settings=NS(log_channel_id=channel_id),
            theme=NS(embed=lambda kind, title="", description="": discord.Embed(title=title, description=description)),
            get_channel=lambda cid: Channel() if cid == 123 else None,
        )

        async def fetch(cid):
            raise RuntimeError("not reachable")

        bot.fetch_channel = fetch
        return botlog.BotLog(bot), sent

    async def test_duplicates_are_dropped_and_floods_are_capped(self):
        log, sent = self.make()
        for _ in range(3):
            await log.failed_reply(kind="unavailable", detail="x", provider="gemini", guild="G", channel="c", member="M", member_id=1, message="hi")
        self.assertEqual(len(sent), 1)
        for i in range(30):
            await log.send("info", "t", str(i), key=f"k{i}")
        self.assertLessEqual(len(sent), 12)

    async def test_failures_to_log_never_raise(self):
        log, sent = self.make(channel_id=999)  # unreachable channel
        await log.send("info", "t", "d", key="a")
        log2, _ = self.make(channel_id=None)  # not configured
        await log2.send("info", "t", "d", key="b")
        self.assertEqual(sent, [])

    async def test_unexpected_errors_are_forwarded_but_library_noise_is_not(self):
        from violet.evergarden import botlog

        botlog.FLUSH_SECONDS = 0.1
        log, sent = self.make()
        log.start()
        logging.disable(logging.NOTSET)  # tests/helpers.py silences logging for the whole run; this test needs it on
        try:
            logging.getLogger("violet.test").error("boom in a cog")
            logging.getLogger("discord.client").error("library noise")
            logging.getLogger("violet.botlog").error("own error")
            await asyncio.sleep(0.4)
        finally:
            logging.disable(logging.CRITICAL)
            log.stop()
            botlog.FLUSH_SECONDS = 8.0
        text = " ".join(str(e.description) for e in sent)
        self.assertIn("boom in a cog", text)
        self.assertNotIn("library noise", text)
        self.assertNotIn("own error", text)


class VisualSearchTests(unittest.IsolatedAsyncioTestCase):
    class Fake(VisualSearch):
        def __init__(self, media=(), chars=()):
            self.media, self.chars = list(media), list(chars)

        async def _json(self, url, *, params=None, payload=None):
            if "anilist" in url:
                key = "characters" if "characters(search" in payload["query"] else "media"
                return {"data": {"Page": {key: self.chars if key == "characters" else self.media}}}
            return {}

    @staticmethod
    def work(title="Chi no Wadachi"):
        return {"title": {"romaji": title, "english": "Blood on the Tracks"}, "synonyms": [], "description": "A mother. ~!A twist!~",
                "siteUrl": "https://anilist.co/manga/1", "format": "MANGA", "volumes": 16, "status": "FINISHED", "startDate": {"year": 2017},
                "genres": ["Drama"], "coverImage": {"large": "https://x/c.jpg"}, "characters": {"nodes": []}}

    def test_spelling_by_ear_and_spoilers(self):
        self.assertIn("chi no wadachi", _variants("chi no wadadhi", "auto"))
        self.assertIn("chi no wadachi", _romaji_variants("chi no wadadhi"))
        self.assertEqual(_plain_spoiler_free("Hero. ~!He dies!~ Ends.<br>ok"), "Hero. Ends. ok")

    async def test_a_manga_found_by_a_misspelt_title_has_one_photo_and_no_spoiler(self):
        result = await self.Fake(media=[self.work()]).search("auto", "chi no wadachi")
        self.assertEqual(result.title, "Blood on the Tracks")
        self.assertEqual(len(result.assets), 1)
        self.assertNotIn("twist", result.summary)
        self.assertIn("16 volumes", result.facts)

    async def test_the_series_wins_for_a_bare_name_and_the_character_for_a_full_name(self):
        char = {"name": {"full": "Naruto Uzumaki", "native": "", "alternative": []}, "image": {"large": "https://x/n.png"},
                "description": "Ninja", "siteUrl": "u", "media": {"nodes": []}}
        series = self.work("Naruto")
        fake = self.Fake(media=[series], chars=[char])
        self.assertEqual((await fake.search("anime", "naruto")).assets[0].image_url, "https://x/c.jpg")
        self.assertEqual((await fake.search("anime", "naruto uzumaki")).assets[0].image_url, "https://x/n.png")

    async def test_anilist_never_returns_a_random_guess(self):
        self.assertIsNone(await self.Fake(media=[self.work("Random Show")]).search("auto", "gpu"))


if __name__ == "__main__":
    unittest.main()
