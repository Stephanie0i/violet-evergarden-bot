"""responder.py: converse() in all its shapes, generate(), write(), and the small helpers."""
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from tests.fakes import FakeResponse, FakeSession, Sleeper, chat_ok
from tests.helpers import make_provider, make_settings
from violet.limits import UsageGuard
from violet.llm import ProviderChain
from violet.memory import ConversationMemory
from violet.persona import ERRORS
from violet.profiles import ProfileStore
from violet.responder import (
    MAX_TEXT_REPLY,
    ChatRequest,
    Request,
    Responder,
    _flatten,
    _looks_like_json,
    _memory_text,
)
from violet.runtime import RuntimeSettings
from violet.store import JsonStore
from violet.vision import ImageRef


class FakeLookups:
    def __init__(self, sources=("steam", "anime", "wiki"), results=None):
        self.sources = list(sources)
        self.results = results or {}
        self.calls = []

    async def run(self, source, query):
        self.calls.append((source, query))
        return self.results.get(source, "")


def card(**kw):
    return json.dumps(kw)


class ResponderCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def build(self, script, *, names=("a",), vision=(), lookups=None, memory_turns=4, notebook=None, **settings_kw):
        providers = tuple(
            make_provider(n, base_url=f"http://{n}.test/v1", api_key=f"k-{n}", model=f"{n}-model",
                          vision_model=f"{n}-vision" if n in vision else "")
            for n in names
        )
        self.settings = make_settings(providers=providers, memory_turns=memory_turns, **settings_kw)
        self.session = FakeSession(script)
        self.chain = ProviderChain(self.settings, self.session, sleep=Sleeper())
        self.guard = UsageGuard(0, 100, 1000, utc_day=lambda: date(2026, 10, 19))
        self.memory = ConversationMemory(memory_turns, 600)
        self.runtime = RuntimeSettings(self.settings, store=JsonStore("settings.json", dict, directory=self.dir))
        self.lookups = lookups or FakeLookups()
        self.profiles = ProfileStore(store=JsonStore("profiles.json", dict, directory=self.dir))
        self.responder = Responder(self.settings, self.chain, self.guard, self.memory, self.runtime, self.lookups,
                                   self.profiles, self.session, notebook=notebook)
        return self.responder

    def say(self, text="hello", *, user=1, channel=10, **kw):
        return ChatRequest(user_id=user, channel_id=channel, speaker="Sam", text=text, **kw)

    def sent(self, index=-1):
        """The JSON payload of the n-th chat completion request."""
        return [c for c in self.session.calls if c["url"].endswith("/chat/completions")][index]["json"]


# =========================================================================== plain & card replies
class PlainReplyTests(ResponderCase):
    async def test_plain_text_reply(self):
        r = self.build({"/chat": chat_ok("Your GPU is likely throttling from dust.")})
        reply = await r.converse(self.say("why is my GPU hot?"))
        self.assertEqual((reply.kind, reply.ok), ("text", True))
        self.assertTrue(reply.text.startswith("Your GPU is likely throttling"))
        self.assertEqual(reply.provider, "a")
        self.assertIsNone(reply.embed)
        self.assertNotIn("Source", reply.text)

    async def test_system_prompt_and_user_message(self):
        r = self.build({"/chat": chat_ok("ok")})
        r.profiles.set_fields(1, hardware="RTX 3060")
        await r.converse(self.say("hi there", guild_name="Guild", channel_name="general"))
        messages = self.sent()["messages"]
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn("RTX 3060", messages[0]["content"])
        self.assertEqual(messages[-1], {"role": "user", "content": "Sam: hi there"})

    async def test_image_without_text(self):
        r = self.build({"/chat": chat_ok("ok")})
        await r.converse(self.say("", images=()))
        self.assertEqual(self.sent()["messages"][-1]["content"], "Sam sent an image.")

    async def test_mentions_are_neutralised_and_prefix_stripped(self):
        r = self.build({"/chat": chat_ok("Violet: hello @everyone and <@&5>")})
        reply = await r.converse(self.say())
        self.assertEqual(reply.text, "hello @\u200beveryone and (role)")

    async def test_reasoning_is_stripped(self):
        r = self.build({"/chat": chat_ok("<think>plan</think>Final words.")})
        self.assertEqual((await r.converse(self.say())).text, "Final words.")

    async def test_long_replies_are_truncated(self):
        r = self.build({"/chat": chat_ok("word " * 1000)})
        self.assertLessEqual(len((await r.converse(self.say())).text), MAX_TEXT_REPLY)

    async def test_braces_in_ordinary_text_do_not_trigger_json_handling(self):
        r = self.build({"/chat": chat_ok("Use the {curly} setting in the launch options.")})
        self.assertEqual((await r.converse(self.say())).text, "Use the {curly} setting in the launch options.")


class CardReplyTests(ResponderCase):
    COMPARE = card(card="compare", headline="3060 vs 6600", first={"name": "RTX 3060", "strengths": ["DLSS"]},
                   second={"name": "RX 6600", "strengths": ["cheap"]}, verdict="3060 for features.")

    async def test_card_in_auto_style(self):
        r = self.build({"/chat": chat_ok(self.COMPARE)})
        reply = await r.converse(self.say("compare 3060 and 6600"))
        self.assertEqual(reply.kind, "card")
        self.assertEqual(reply.embed.fields[2].name, "📜 Verdict")
        self.assertIsNone(reply.text)

    async def test_fenced_json_is_understood(self):
        r = self.build({"/chat": chat_ok("```json\n" + self.COMPARE + "\n```")})
        self.assertEqual((await r.converse(self.say())).kind, "card")

    async def test_plain_style_flattens_cards_into_text(self):
        r = self.build({"/chat": chat_ok(self.COMPARE)})
        r.runtime.set("reply_style", "plain")
        reply = await r.converse(self.say())
        self.assertEqual(reply.kind, "text")
        self.assertIn("3060 for features.", reply.text)
        self.assertNotIn("{", reply.text)

    async def test_unknown_card_kind_is_flattened_not_shown_raw(self):
        r = self.build({"/chat": chat_ok(card(card="poem", answer="Ink and light.", steps=["one", "two"]))})
        reply = await r.converse(self.say())
        self.assertEqual(reply.kind, "text")
        self.assertEqual(reply.text, "Ink and light.\n1. one\n2. two")

    async def test_unusable_json_becomes_an_error_line_not_braces(self):
        r = self.build({"/chat": chat_ok(card(card="mystery", foo=1))})
        reply = await r.converse(self.say())
        self.assertEqual(reply.kind, "text")
        self.assertIn(reply.text, ERRORS["bad"])

    async def test_style_cards_still_renders_known_cards(self):
        r = self.build({"/chat": chat_ok(self.COMPARE)})
        r.runtime.set("reply_style", "cards")
        self.assertEqual((await r.converse(self.say())).kind, "card")


# =========================================================================== notebook
class NotebookInjectionTests(ResponderCase):
    def make_notebook(self):
        from violet.notebook import NotebookService
        nb = NotebookService(store=JsonStore("notebook.json", dict, directory=self.dir))
        nb.add("touch grass", "go outside for a while", 1, "Sam")
        return nb

    async def test_taught_words_reach_the_prompt_only_when_used(self):
        r = self.build({"/chat": chat_ok("ok")}, notebook=self.make_notebook())
        await r.converse(self.say("you should touch grass, honestly"))
        system = self.sent()["messages"][0]["content"]
        self.assertIn("YOUR NOTEBOOK", system)
        self.assertIn("- touch grass: go outside for a while (taught by Sam)", system)
        await r.converse(self.say("my GPU is hot", channel=11))
        self.assertNotIn("YOUR NOTEBOOK", self.sent()["messages"][0]["content"])

    async def test_works_without_a_notebook(self):
        r = self.build({"/chat": chat_ok("ok")})
        self.assertEqual((await r.converse(self.say("touch grass"))).text, "ok")
        self.assertNotIn("YOUR NOTEBOOK", self.sent()["messages"][0]["content"])


# =========================================================================== lookups
class LookupTests(ResponderCase):
    ASK = card(lookup=[{"source": "steam", "query": "Elden Ring"}])

    async def test_round_trip_with_source_line(self):
        look = FakeLookups(results={"steam": "Steam: ELDEN RING\nPrice (US store): $59.99"})
        r = self.build({"/chat": [chat_ok(self.ASK), chat_ok("It costs **$59.99** on Steam.")]}, lookups=look)
        reply = await r.converse(self.say("how much is Elden Ring?"))
        self.assertEqual(look.calls, [("steam", "Elden Ring")])
        self.assertEqual(reply.kind, "text")
        self.assertEqual(reply.text, "It costs **$59.99** on Steam.\n-# Source: Steam")
        self.assertEqual(reply.sources, ["Steam"])
        followup = self.sent(1)["messages"]
        self.assertEqual(followup[-2], {"role": "assistant", "content": self.ASK})
        self.assertIn("LOOKUP RESULTS", followup[-1]["content"])
        self.assertIn("$59.99", followup[-1]["content"])

    async def test_card_gets_a_source_in_its_footer(self):
        look = FakeLookups(results={"wiki": "Wikipedia (en): X\nSomething."})
        info = card(card="info", headline="X", summary="Something.", facts=["f"])
        r = self.build({"/chat": [chat_ok(card(lookup=[{"source": "wiki", "query": "X thing"}])), chat_ok(info)]}, lookups=look)
        reply = await r.converse(self.say("tell me about X"))
        self.assertEqual(reply.kind, "card")
        self.assertIn("Source: Wikipedia", reply.embed.footer.text)

    async def test_nothing_found_asks_for_an_honest_answer(self):
        look = FakeLookups(results={})
        r = self.build({"/chat": [chat_ok(self.ASK), chat_ok("I could not confirm the price; check the store page.")]}, lookups=look)
        reply = await r.converse(self.say())
        self.assertEqual(reply.sources, [])
        self.assertNotIn("Source", reply.text)
        self.assertIn("found nothing", self.sent(1)["messages"][-1]["content"])

    async def test_only_two_allowed_sources_are_run(self):
        look = FakeLookups(sources=("steam", "wiki"), results={"steam": "S", "wiki": "W"})
        ask = card(lookup=[{"source": "steam", "query": "a game"}, {"source": "web", "query": "not allowed"},
                           {"source": "wiki", "query": "third"}, "junk"])
        r = self.build({"/chat": [chat_ok(ask), chat_ok("done")]}, lookups=look)
        reply = await r.converse(self.say())
        self.assertEqual(look.calls, [("steam", "a game")])  # item 2 is not allowed, item 3 is beyond the cap of two
        self.assertEqual(reply.sources, ["Steam"])

    async def test_lookups_switched_off(self):
        look = FakeLookups(results={"steam": "S"})
        r = self.build({"/chat": [chat_ok(self.ASK), chat_ok("Plain answer.")]}, lookups=look)
        r.runtime.set("lookups", False)
        reply = await r.converse(self.say())
        self.assertEqual(look.calls, [])  # nothing was looked up
        self.assertEqual(self.session.count("/chat"), 2)  # one polite retry asking for plain text, never a lookup round
        self.assertNotIn("{", reply.text)
        self.assertIn("Plain answer.", reply.text)  # the member gets an answer, not an error

    async def test_prompt_lists_sources_only_when_enabled(self):
        r = self.build({"/chat": chat_ok("ok")}, lookups=FakeLookups(sources=("steam", "anime")))
        await r.converse(self.say())
        self.assertIn("steam, anime", self.sent()["messages"][0]["content"])
        r.runtime.set("lookups", False)
        await r.converse(self.say())
        self.assertNotIn("steam, anime", self.sent()["messages"][0]["content"])

    async def test_second_round_failure_is_a_clean_error(self):
        look = FakeLookups(results={"steam": "S"})
        r = self.build({"/chat": [chat_ok(self.ASK), FakeResponse(401, text="bad")]}, lookups=look)
        self.guard.begin(1)
        reply = await r.converse(self.say())
        self.assertEqual((reply.kind, reply.ok), ("error", False))
        self.assertEqual(self.guard.daily_used, 0)  # refunded


# =========================================================================== vision
class VisionTests(ResponderCase):
    IMG = ImageRef("https://cdn.test/shot.png", "image/png", 4)

    def script(self, **extra):
        return {"cdn.test": FakeResponse(200, raw=b"\x89PNG"), "/chat": chat_ok("It is a driver crash dialog."), **extra}

    async def test_screenshot_goes_to_a_vision_provider(self):
        r = self.build(self.script(), vision=("a",))
        reply = await r.converse(self.say("what is this?", images=(self.IMG,)))
        self.assertEqual(reply.text, "It is a driver crash dialog.")
        payload = self.sent()
        self.assertEqual(payload["model"], "a-vision")
        content = payload["messages"][-1]["content"]
        self.assertIsInstance(content, list)
        self.assertEqual(content[0], {"type": "text", "text": "Sam: what is this?"})
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,"))

    async def test_no_vision_provider_falls_back_to_text_only(self):
        r = self.build(self.script())
        reply = await r.converse(self.say("what is this?", images=(self.IMG,)))
        self.assertEqual(reply.kind, "text")
        self.assertEqual(self.session.count("cdn.test"), 0)  # nothing downloaded
        self.assertEqual(self.sent()["model"], "a-model")
        self.assertIsInstance(self.sent()["messages"][-1]["content"], str)

    async def test_vision_switched_off(self):
        r = self.build(self.script(), vision=("a",))
        r.runtime.set("vision", False)
        await r.converse(self.say("what is this?", images=(self.IMG,)))
        self.assertEqual(self.session.count("cdn.test"), 0)
        self.assertEqual(self.sent()["model"], "a-model")

    async def test_failed_download_degrades_to_text(self):
        r = self.build(self.script(**{"cdn.test": FakeResponse(404)}), vision=("a",))
        reply = await r.converse(self.say("what is this?", images=(self.IMG,)))
        self.assertEqual(reply.kind, "text")
        self.assertEqual(self.sent()["model"], "a-model")

    async def test_image_rejected_by_every_provider_still_gets_an_answer(self):
        script = {"cdn.test": FakeResponse(200, raw=b"img" * 100),
                  "/chat": [FakeResponse(400, text="Unable to process input image"), chat_ok("I could not see it; what does it say?")]}
        r = self.build(script, vision=("a",))
        self.guard.begin(1)
        reply = await r.converse(self.say("what is this?", images=(self.IMG,)))
        self.assertEqual((reply.kind, reply.text), ("text", "I could not see it; what does it say?"))
        self.assertEqual(self.sent(0)["model"], "a-vision")
        self.assertEqual(self.sent(1)["model"], "a-model")
        self.assertIsInstance(self.sent(1)["messages"][-1]["content"], str)
        self.assertEqual(self.guard.daily_used, 1)  # one successful answer, counted once

    async def test_vision_skips_a_text_only_first_provider(self):
        script = {"cdn.test": FakeResponse(200, raw=b"img"), "a.test": chat_ok("from a"), "b.test": chat_ok("from b")}
        r = self.build(script, names=("a", "b"), vision=("b",))
        reply = await r.converse(self.say("look", images=(self.IMG,)))
        self.assertEqual((reply.text, reply.provider), ("from b", "b"))


# =========================================================================== failures
class FailureTests(ResponderCase):
    async def test_errors_are_embeds_and_refund_the_guard(self):
        cases = {
            "needs_attention": FakeResponse(401, text="bad key"),
            "unavailable": FakeResponse(503, text="down"),
            "rate_limited": FakeResponse(429),
            "bad": FakeResponse(200, {"choices": []}),
        }
        for key, response in cases.items():
            r = self.build({"/chat": response})
            self.assertTrue(r.begin(1).ok)
            self.assertEqual(self.guard.daily_used, 1)
            reply = await r.converse(self.say())
            self.assertEqual((reply.kind, reply.ok), ("error", False), key)
            self.assertTrue(any(line in reply.embed.description for line in ERRORS[key]), key)
            self.assertEqual(self.guard.daily_used, 0, key)

    async def test_not_configured(self):
        r = self.build({}, names=())
        reply = await r.converse(self.say())
        self.assertEqual(reply.kind, "error")
        self.assertTrue(any(line in reply.embed.description for line in ERRORS["not_configured"]))

    async def test_unexpected_exceptions_never_escape(self):
        r = self.build({"/chat": chat_ok("hello")})

        async def boom(*a, **k):
            raise RuntimeError("kaput")

        self.chain.chat = boom
        reply = await r.converse(self.say())
        self.assertEqual((reply.kind, reply.ok), ("error", False))
        self.assertTrue(any(line in reply.embed.description for line in ERRORS["unexpected"]))

    async def test_shaping_failure_is_contained(self):
        r = self.build({"/chat": chat_ok("hello")})

        def boom(*a, **k):
            raise ValueError("shape")

        r._shape = boom
        self.assertEqual((await r.converse(self.say())).kind, "error")

    async def test_throttle_embed_and_begin(self):
        r = self.build({"/chat": chat_ok("x")}, cooldown_seconds=5.0)
        r.guard = UsageGuard(5, 100, 1000, utc_day=lambda: date(2026, 10, 19))
        self.assertTrue(r.begin(1).ok)
        verdict = r.begin(1)
        self.assertFalse(verdict.ok)
        self.assertTrue(r.throttle_embed(verdict).description)


# =========================================================================== memory
class MemoryTests(ResponderCase):
    async def test_follow_up_sees_the_previous_exchange(self):
        r = self.build({"/chat": [chat_ok("Try a fresh driver."), chat_ok("Then reseat the card.")]})
        await r.converse(self.say("GPU crashes"))
        await r.converse(self.say("still crashing"))
        roles = [(m["role"], m["content"]) for m in self.sent(1)["messages"][1:]]
        self.assertEqual(roles, [("user", "Sam: GPU crashes"), ("assistant", "Try a fresh driver."),
                                 ("user", "Sam: still crashing")])

    async def test_memory_is_per_channel_and_user(self):
        r = self.build({"/chat": chat_ok("ok")})
        await r.converse(self.say("secret plan", user=1, channel=10))
        await r.converse(self.say("hi", user=2, channel=10))
        await r.converse(self.say("hi", user=1, channel=11))
        for index in (1, 2):
            self.assertEqual(len(self.sent(index)["messages"]), 2)  # system + user only

    async def test_cards_are_remembered_by_their_gist(self):
        info = card(card="info", summary="Short summary text.", facts=["f"])
        r = self.build({"/chat": [chat_ok(info), chat_ok("ok")]})
        await r.converse(self.say("tell me"))
        await r.converse(self.say("and?"))
        self.assertEqual(self.sent(1)["messages"][2], {"role": "assistant", "content": "Short summary text."})

    async def test_failures_leave_no_trace(self):
        r = self.build({"/chat": [FakeResponse(401, text="bad"), chat_ok("fine")]}, names=("a",))
        await r.converse(self.say("first"))
        self.assertEqual(self.memory.history((10, 1)), [])

    async def test_memory_can_be_disabled(self):
        r = self.build({"/chat": chat_ok("ok")}, memory_turns=0)
        await r.converse(self.say("one"))
        await r.converse(self.say("two"))
        self.assertEqual(len(self.sent(1)["messages"]), 2)


# =========================================================================== generate / write
class GenerateTests(ResponderCase):
    def req(self, **kw):
        base = dict(kind="troubleshoot", user_id=1, channel_id=10, prompt="Game: X\nProblem: crashes", subject="X")
        base.update(kw)
        return Request(**base)

    async def test_troubleshoot_card(self):
        data = card(headline="Crash fix", diagnosis="Probably a driver.", steps=["Update", "Reboot"])
        r = self.build({"/chat": chat_ok(data)})
        reply = await r.generate(self.req())
        self.assertEqual(reply.kind, "card")
        self.assertEqual(reply.embed.title, "🩺 Crash fix")
        self.assertEqual(reply.provider, "a")
        self.assertEqual(self.sent()["messages"][-1]["content"], "Game: X\nProblem: crashes")

    async def test_plain_text_still_becomes_a_card(self):
        r = self.build({"/chat": chat_ok("Just reinstall the driver.")})
        reply = await r.generate(self.req())
        self.assertEqual(reply.kind, "card")
        self.assertEqual(reply.embed.description, "Just reinstall the driver.")

    async def test_other_kinds_dispatch(self):
        r = self.build({"/chat": chat_ok(card(verdict="A wins.", first={"name": "A"}, second={"name": "B"}))})
        reply = await r.generate(self.req(kind="compare", first="A", second="B"))
        self.assertIn("A wins.", [f.value for f in reply.embed.fields])
        r = self.build({"/chat": chat_ok(card(picks=[{"name": "Hades", "why": "tight"}]))})
        reply = await r.generate(self.req(kind="recommend", category="roguelikes"))
        self.assertTrue(reply.embed.fields[0].name.endswith("Hades"))
        r = self.build({"/chat": chat_ok(card(summary="s"))})
        self.assertEqual((await r.generate(self.req(kind="digest"))).kind, "card")

    async def test_screenshots(self):
        r = self.build({"cdn.test": FakeResponse(200, raw=b"img"), "/chat": chat_ok(card(diagnosis="d"))}, vision=("a",))
        await r.generate(self.req(images=(ImageRef("https://cdn.test/a.png", "image/png", 3),)))
        self.assertEqual(self.sent()["model"], "a-vision")
        self.assertIsInstance(self.sent()["messages"][-1]["content"], list)

    async def test_failure_is_an_error_reply(self):
        r = self.build({"/chat": FakeResponse(503, text="down")})
        self.guard.begin(1)
        reply = await r.generate(self.req())
        self.assertEqual((reply.kind, reply.ok), ("error", False))
        self.assertEqual(self.guard.daily_used, 0)


class WriteTests(ResponderCase):
    async def test_write_returns_clean_text(self):
        r = self.build({"/chat": chat_ok("<think>x</think>Dear friends, @everyone.")})
        text = await r.write("system", "user", max_tokens=120)
        self.assertEqual(text, "Dear friends, @\u200beveryone.")
        self.assertEqual(self.sent()["max_tokens"], 120)

    async def test_write_returns_none_on_failure(self):
        r = self.build({"/chat": FakeResponse(401, text="bad")})
        self.assertIsNone(await r.write("system", "user"))
        r = self.build({}, names=())
        self.assertIsNone(await r.write("system", "user"))


# =========================================================================== helpers
class HelperTests(unittest.TestCase):
    def test_looks_like_json(self):
        for yes in ('{"a": 1}', '  {"a": 1}', '```json\n{"a":1}\n```', 'Here: {"card": "info"}'):
            self.assertTrue(_looks_like_json(yes), yes)
        for no in ("plain words", "use {curly} braces here", "", "a } b"):
            self.assertFalse(_looks_like_json(no), no)

    def test_memory_text_prefers_the_gist(self):
        self.assertEqual(_memory_text({"answer": " A "}, "raw"), "A")
        self.assertEqual(_memory_text({"summary": "S", "answer": ""}, "raw"), "S")
        self.assertEqual(_memory_text({"other": 1}, "raw"), "raw")
        self.assertEqual(_memory_text(None, "raw"), "raw")

    def test_flatten(self):
        self.assertEqual(_flatten({"answer": "A", "steps": ["x", "y"], "facts": ["f"]}), "A\n1. x\n2. y\n- f")
        self.assertEqual(_flatten({"picks": [{"name": "Hades", "why": "tight"}, {"name": "Celeste"}, None, {"name": ""}]}),
                         "- Hades: tight\n- Celeste")
        self.assertEqual(_flatten({"unknown": 1}), "")
        self.assertEqual(_flatten({"answer": 5, "steps": "oops", "picks": "oops"}), "1. oops")


if __name__ == "__main__":
    unittest.main()
