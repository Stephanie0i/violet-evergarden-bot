"""renderers.py: model JSON -> embeds. Every renderer must survive nonsense and respect Discord's limits."""
import unittest

from tests import helpers  # noqa: F401  (sets up stand-ins when discord.py is missing)
from violet import renderers
from violet.theme import Palette

BIG = "x" * 5000


def embed_text(e) -> str:
    parts = [e.title or "", e.description or "", e.footer.text or "", e.author.name or ""]
    for f in e.fields:
        parts += [f.name, f.value]
    return "\n".join(parts)


class RendererBase(unittest.TestCase):
    def assert_within_discord_limits(self, e):
        self.assertLessEqual(len(e), 6000)
        self.assertLessEqual(len(e.title or ""), 256)
        self.assertLessEqual(len(e.description or ""), 4096)
        self.assertLessEqual(len(e.fields), 25)
        for f in e.fields:
            self.assertLessEqual(len(f.name), 256)
            self.assertLessEqual(len(f.value), 1024)
            self.assertTrue(f.name.strip() and f.value.strip(), "Discord rejects empty fields")
        self.assertLessEqual(len(e.footer.text or ""), 2048)


class TroubleshootTests(RendererBase):
    def test_full(self):
        data = {
            "headline": "Stutter in Elden Ring", "diagnosis": "Likely shader compilation.",
            "likely_causes": [{"cause": "Shader cache", "why": "first run"}, "Background apps"],
            "steps": ["Restart", "Update driver"], "risk_note": "Back up saves first.",
            "escalate_if": "Crashes persist", "confidence": "medium",
        }
        e = renderers.render_troubleshoot(data, "raw", subject="Elden Ring", avatar_url=None)
        self.assertEqual([f.name for f in e.fields],
                         ["🔎 Likely causes", "🛠️ Steps — gentlest first", "⚠️ Handle with care", "🚩 Seek further help if"])
        self.assertIn("**Shader cache** — first run", e.fields[0].value)
        self.assertIn("Certainty", e.footer.text)
        self.assert_within_discord_limits(e)

    def test_falls_back_to_raw_text(self):
        e = renderers.render_troubleshoot(None, "Plain advice.", subject="my PC", avatar_url=None)
        self.assertEqual(e.description, "Plain advice.")
        self.assertIn("my PC", e.title)
        e = renderers.render_troubleshoot({"headline": "only a headline"}, "raw", subject="s", avatar_url=None)
        self.assertEqual(e.description, "raw")

    def test_steps_alone_are_enough(self):
        e = renderers.render_troubleshoot({"steps": ["Reboot"]}, "raw", subject="s", avatar_url=None)
        self.assertEqual(e.fields[0].name, "🛠️ Steps — gentlest first")


class CompareTests(RendererBase):
    def test_full(self):
        data = {
            "headline": "A vs B", "first": {"name": "A", "strengths": ["fast"], "weaknesses": ["loud"]},
            "second": {"name": "B", "strengths": ["quiet"], "weaknesses": ["slow"]}, "verdict": "Pick A for speed.",
            "best_for": {"first": "tinkerers", "second": "silence lovers"}, "caveat": "Check prices", "confidence": "low",
        }
        e = renderers.render_compare(data, "raw", first="A", second="B", avatar_url=None)
        self.assertEqual([f.inline for f in e.fields[:2]], [True, True])
        self.assertIn("✅ fast", e.fields[0].value)
        self.assertIn("⚠️ loud", e.fields[0].value)
        self.assertEqual([f.name for f in e.fields[2:]], ["📜 Verdict", "🎯 Best for", "🔎 Worth verifying"])
        self.assert_within_discord_limits(e)

    def test_needs_a_verdict_else_plain(self):
        e = renderers.render_compare({"first": {"name": "A"}}, "raw text", first="A", second="B", avatar_url=None)
        self.assertEqual(e.description, "raw text")

    def test_side_without_details_still_has_a_value(self):
        e = renderers.render_compare({"verdict": "v", "first": "str", "second": None}, "raw", first="A", second="B", avatar_url=None)
        self.assertEqual([f.value for f in e.fields[:2]], ["—", "—"])
        self.assert_within_discord_limits(e)


class RecommendTests(RendererBase):
    def test_caps_at_five_and_skips_junk(self):
        data = {"picks": [None, 3, {"name": ""}] + [{"name": f"Game {i}", "why": "good", "note": "n"} for i in range(9)],
                "advice": "Start small"}
        e = renderers.render_recommend(data, "raw", category="Games", avatar_url=None)
        picks = [f for f in e.fields if f.name.startswith("`")]
        self.assertEqual(len(picks), 5)
        self.assertTrue(picks[0].name.startswith("`1`"))
        self.assertEqual(e.description, "Start small")
        self.assert_within_discord_limits(e)

    def test_no_valid_picks_falls_back(self):
        for data in (None, {}, {"picks": []}, {"picks": "nope"}):
            e = renderers.render_recommend(data, "raw words", category="Games", avatar_url=None)
            self.assertEqual(e.description, "raw words")

    def test_pick_without_why_gets_dash(self):
        e = renderers.render_recommend({"picks": [{"name": "Hades"}]}, "raw", category="c", avatar_url=None)
        self.assertEqual(e.fields[0].value, "—")


class InfoTests(RendererBase):
    def test_full_with_sources(self):
        data = {"headline": "Elden Ring on Steam", "summary": "Action RPG.", "facts": ["Released 2022", "Price 59.99"],
                "sources": ["Steam"], "caveat": "Prices change", "confidence": "high"}
        e = renderers.render_info(data, "raw", avatar_url=None)
        self.assertIn("Source: Steam", e.footer.text)
        self.assertIn("Certainty", e.footer.text)
        self.assertEqual([f.name for f in e.fields], ["✦ Worth knowing", "🔎 Worth verifying"])
        self.assert_within_discord_limits(e)

    def test_facts_alone_are_enough_and_empty_falls_back(self):
        e = renderers.render_info({"facts": ["one fact"]}, "raw", avatar_url=None)
        self.assertIsNone(e.description)
        self.assertEqual(e.fields[0].name, "✦ Worth knowing")
        e = renderers.render_info({"headline": "h"}, "just text", avatar_url=None)
        self.assertEqual(e.description, "just text")
        self.assertEqual(renderers.render_info(None, "t", avatar_url=None).description, "t")

    def test_footer_without_sources_or_confidence_is_default(self):
        e = renderers.render_info({"summary": "s"}, "raw", avatar_url=None)
        self.assertNotIn("•", e.footer.text)


class AnswerAndLetterTests(RendererBase):
    def test_answer_topic_rules(self):
        data = {"topic": "pc", "headline": "Hot GPU", "answer": "Dust.", "key_points": ["Clean"], "steps": ["Open case"],
                "caveat": "Varies", "confidence": "high", "curious": "Which GPU?"}  # a model may still send it; it is never shown
        e = renderers.render_answer(data, "raw", topic_hint=None, avatar_url="https://x/y.png")
        self.assertTrue(e.title.startswith("🖥️"))
        self.assertNotIn("Which GPU?", e.description)  # the forced follow-up question was removed on purpose
        self.assertEqual(e.author.icon_url, "https://x/y.png")
        self.assertTrue(renderers.render_answer(data, "raw", topic_hint="gaming", avatar_url=None).title.startswith("🎮"))
        self.assertTrue(renderers.render_answer(data, "raw", topic_hint="general", avatar_url=None).title.startswith("🖥️"))

    def test_answer_fallbacks(self):
        self.assertEqual(renderers.render_answer(None, "Plain.", topic_hint=None, avatar_url=None).description, "Plain.")
        self.assertEqual(renderers.render_answer({"headline": "x"}, "fb", topic_hint=None, avatar_url=None).description, "fb")

    def test_letter_embed(self):
        e = renderers.render_letter({"letter": "Dear Sam,\nThank you.", "sign_off": "Yours truly"}, "raw", recipient="Sam", avatar_url=None)
        self.assertTrue(e.description.startswith(">>> Dear Sam"))
        self.assertIn("Yours truly, Violet", e.description)
        self.assertEqual(int(e.color.value), int(Palette.LILAC))
        self.assertIn("raw words", renderers.render_letter(None, "raw words", recipient="S", avatar_url=None).description)


class CardDispatchTests(RendererBase):
    def test_each_kind_dispatches(self):
        cases = {
            "troubleshoot": {"card": "troubleshoot", "headline": "H", "diagnosis": "d", "steps": ["a"]},
            "compare": {"card": "compare", "first": {"name": "A"}, "second": {"name": "B"}, "verdict": "v"},
            "recommend": {"card": "recommend", "headline": "Games", "picks": [{"name": "Hades", "why": "good"}]},
            "info": {"card": "info", "summary": "s", "facts": ["f"]},
        }
        for kind, data in cases.items():
            e = renderers.render_card(data, "raw", avatar_url=None)
            self.assertIsNotNone(e, kind)
            self.assert_within_discord_limits(e)
        self.assertIn("A", renderers.render_card(cases["compare"], "raw", avatar_url=None).title)

    def test_kind_is_case_insensitive_and_unknown_gives_none(self):
        self.assertIsNotNone(renderers.render_card({"card": " INFO ", "summary": "s"}, "raw", avatar_url=None))
        for data in ({"card": "poem"}, {"card": 5}, {}, {"card": None}):
            self.assertIsNone(renderers.render_card(data, "raw", avatar_url=None), data)

    def test_compare_with_non_dict_sides_uses_placeholders(self):
        e = renderers.render_card({"card": "compare", "first": "x", "second": 3, "verdict": "v"}, "raw", avatar_url=None)
        self.assertEqual([f.name for f in e.fields[:2]], ["◈ First", "◈ Second"])


class RobustnessTests(RendererBase):
    def test_malformed_types_never_crash(self):
        weird = {"topic": 5, "headline": ["x"], "answer": "ok", "key_points": "just a string", "steps": {"a": 1},
                 "caveat": None, "confidence": 3, "curious": 12}
        self.assert_within_discord_limits(renderers.render_answer(weird, "raw", topic_hint=None, avatar_url=None))
        self.assert_within_discord_limits(renderers.render_troubleshoot(
            {"diagnosis": "d", "likely_causes": "oops", "steps": 7}, "raw", subject="s", avatar_url=None))
        self.assert_within_discord_limits(renderers.render_compare(
            {"verdict": "v", "first": "str", "second": None, "best_for": []}, "raw", first="A", second="B", avatar_url=None))
        self.assert_within_discord_limits(renderers.render_recommend(
            {"picks": [None, 3, {"name": ""}, {"name": "Real"}]}, "raw", category="Games", avatar_url=None))
        self.assert_within_discord_limits(renderers.render_info(
            {"summary": 5, "facts": {"a": 1}, "sources": 3, "caveat": [], "confidence": {}}, "raw", avatar_url=None))

    def test_worst_case_sizes_stay_inside_discord_limits(self):
        causes = [{"cause": BIG, "why": BIG}] * 9
        side = {"name": BIG, "strengths": [BIG] * 5, "weaknesses": [BIG] * 5}
        cases = [
            renderers.render_answer({"headline": BIG, "answer": BIG, "key_points": [BIG] * 20, "steps": [BIG] * 20,
                                     "caveat": BIG, "curious": BIG, "confidence": "high"}, BIG, topic_hint="gaming", avatar_url=None),
            renderers.render_troubleshoot({"headline": BIG, "diagnosis": BIG, "likely_causes": causes, "steps": [BIG] * 20,
                                           "risk_note": BIG, "escalate_if": BIG}, BIG, subject=BIG, avatar_url=None),
            renderers.render_compare({"headline": BIG, "first": side, "second": side, "verdict": BIG,
                                      "best_for": {"first": BIG, "second": BIG}, "caveat": BIG}, BIG, first=BIG, second=BIG, avatar_url=None),
            renderers.render_recommend({"headline": BIG, "advice": BIG, "picks": [{"name": BIG, "why": BIG, "note": BIG}] * 9,
                                        "caveat": BIG}, BIG, category=BIG, avatar_url=None),
            renderers.render_info({"headline": BIG, "summary": BIG, "facts": [BIG] * 20, "sources": [BIG] * 9, "caveat": BIG}, BIG, avatar_url=None),
            renderers.render_letter({"letter": BIG, "sign_off": BIG}, BIG, recipient=BIG, avatar_url=None),
            renderers.render_answer(None, BIG, topic_hint=None, avatar_url=None),
            renderers.render_troubleshoot(None, BIG, subject=BIG, avatar_url=None),
        ]
        for e in cases:
            self.assert_within_discord_limits(e)

    def test_no_mass_mentions_anywhere(self):
        bad = "hello @everyone and @here <@&999>"
        card = {"headline": bad, "summary": bad, "facts": [bad], "answer": bad, "key_points": [bad], "steps": [bad],
                "caveat": bad, "curious": bad, "diagnosis": bad, "verdict": bad, "advice": bad,
                "likely_causes": [{"cause": bad, "why": bad}], "risk_note": bad, "escalate_if": bad,
                "first": {"name": bad, "strengths": [bad]}, "second": {"name": bad}, "best_for": {"first": bad},
                "picks": [{"name": bad, "why": bad, "note": bad}], "sources": [bad]}
        embeds = [
            renderers.render_answer(card, bad, topic_hint=None, avatar_url=None),
            renderers.render_answer(None, bad, topic_hint=None, avatar_url=None),
            renderers.render_troubleshoot(card, bad, subject=bad, avatar_url=None),
            renderers.render_compare(card, bad, first=bad, second=bad, avatar_url=None),
            renderers.render_recommend(card, bad, category=bad, avatar_url=None),
            renderers.render_info(card, bad, avatar_url=None),
            renderers.render_letter({"letter": bad, "sign_off": bad}, bad, recipient=bad, avatar_url=None),
        ]
        for e in embeds:
            text = embed_text(e)
            self.assertNotIn("@everyone", text)
            self.assertNotIn("@here", text)
            self.assertNotIn("<@&", text)


class ErrorEmbedTests(RendererBase):
    def test_throttle_embeds(self):
        self.assertIn("4s", renderers.throttle_embed("cooldown", 3.2).description)
        self.assertIn("3", renderers.throttle_embed("hourly", 125).description)
        self.assertTrue(renderers.throttle_embed("daily", 0).description)
        self.assertTrue(renderers.throttle_embed("weird-kind", 1).description)

    def test_error_embed_colours(self):
        self.assertEqual(int(renderers.error_embed("cooldown", secs=3, mins=1).color.value), int(Palette.GOLD))
        self.assertEqual(int(renderers.error_embed("unavailable").color.value), int(Palette.ROSE))

    def test_every_error_key_used_by_classify_exists(self):
        for key in ("needs_attention", "not_configured", "rate_limited", "bad", "unavailable"):
            e = renderers.error_embed(key, secs=1, mins=1)
            self.assertTrue(e.description.strip(), key)


if __name__ == "__main__":
    unittest.main()
