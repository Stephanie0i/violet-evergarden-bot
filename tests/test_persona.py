"""persona.py: guard against the 'cliché Violet' regression (ink-and-paper talk in everyday lines) and keep the
prompts structurally sound."""
import re
import unittest

from tests import helpers  # noqa: F401
from violet import persona

MOTIF = re.compile(r"\b(ink|inked|paper|quill|stamp|post road|envelope|parchment|ribbon)\b", re.I)


class EverydayLinesTests(unittest.TestCase):
    def lines(self):
        for pool in (persona.QUICK_EN, persona.QUICK_AR):
            for kind, items in pool.items():
                yield from ((f"quick:{kind}", t) for t in items)
        for key, items in persona.ERRORS.items():
            yield from ((f"error:{key}", t) for t in items)
        yield from (("status", t) for t in persona.STATUSES)
        yield from (("greeting", t) for t in persona.GREETINGS)
        yield from (("weekly", t) for t in persona.WEEKLY_FALLBACKS)
        yield from (("birthday", t) for t in (*persona.BIRTHDAY_EN, *persona.BIRTHDAY_AR))

    def test_no_ink_and_paper_motif(self):
        for where, text in self.lines():
            self.assertIsNone(MOTIF.search(text), f"{where}: {text}")

    def test_no_stale_slash_ask_reference(self):
        for where, text in self.lines():
            self.assertNotIn("/ask", text, where)

    def test_error_placeholders_are_known(self):
        for key, items in persona.ERRORS.items():
            for text in items:
                for field in re.findall(r"{(\w+)}", text):
                    self.assertIn(field, {"secs", "mins", "name"}, f"{key}: {text}")

    def test_every_error_key_the_code_uses_exists(self):
        for key in ("cooldown", "hourly", "daily", "not_configured", "unavailable", "rate_limited", "bad", "unexpected",
                    "needs_attention", "no_vision", "busy", "not_yours"):
            self.assertIn(key, persona.ERRORS)
            self.assertTrue(persona.error_line(key, secs=3, mins=2, name="Sam").strip())


class PersonalityTests(unittest.TestCase):
    def test_her_character_rules_and_safety_are_in_the_prompt(self):
        prompt = persona.build_chat_prompt()
        for section in ("WHEN SOMEONE IS STRUGGLING", "HUMOUR AND FRICTION", "SOCIAL PRESENCE", "HOW A REAL MEMBER TALKS", "SAFETY"):
            self.assertIn(section, prompt, section)
        low = prompt.lower()
        for need in ("tease", "disagree", "self-harm", "crisis", "vent"):
            self.assertIn(need, low, need)
        self.assertIn("ai", low)  # she is honest about being an AI

    def test_conversation_rules_discourage_the_habits_members_disliked(self):
        prompt = persona.build_chat_prompt(language="Algerian Darija in Arabic script")
        self.assertIn("End on a statement", prompt)  # no forced closing question
        self.assertIn("LANGUAGE OF THIS MESSAGE: Algerian Darija", prompt)
        self.assertIn("ALGERIAN EVERYDAY WORDS", prompt)
        self.assertNotIn('"curious"', prompt)  # the forced follow-up question field is gone

    def test_reading_hint_reaches_the_prompt_only_when_given(self):
        self.assertNotIn("QUICK READ", persona.build_chat_prompt())
        prompt = persona.build_chat_prompt(reading="They seem bored.")
        self.assertIn("QUICK READ OF THIS MESSAGE", prompt)
        self.assertIn("They seem bored.", prompt)
        self.assertIn("trust your own judgement", prompt)

    def test_weekly_themes_rotate_and_are_stable(self):
        themes = [persona.theme_for_week(w) for w in range(1, 54)]
        self.assertEqual(len(set(themes)), len(persona.WEEKLY_THEMES))
        self.assertEqual(persona.theme_for_week(10), persona.theme_for_week(10))
        self.assertNotEqual(persona.theme_for_week(10), persona.theme_for_week(11))

    def test_weekly_fallbacks_end_with_a_question(self):
        for text in persona.WEEKLY_FALLBACKS:
            self.assertTrue(text.rstrip().endswith("?"), text)

    def test_birthday_lines_format_with_one_or_several_people(self):
        for line in (*persona.BIRTHDAY_EN, *persona.BIRTHDAY_AR):
            self.assertIn("{mention}", line)
            self.assertNotIn("{", line.format(mention="<@1> <@2>"))

    def test_error_lines_have_variety_where_people_see_them_most(self):
        for key in ("cooldown", "hourly", "unavailable", "unexpected"):
            self.assertGreaterEqual(len(persona.ERRORS[key]), 2, key)


class PromptTests(unittest.TestCase):
    def test_voice_is_in_both_prompts(self):
        chat = persona.build_chat_prompt()
        system = persona.build_system_prompt("troubleshoot")
        for prompt in (chat, system):
            self.assertIn("WHO YOU ARE", prompt)
            self.assertIn("AVOID", prompt)
            self.assertNotIn("poetic image", prompt)
            self.assertNotIn("{VOICE}", prompt)

    def test_prompts_keep_honesty_and_safety_rules(self):
        for prompt in (persona.build_chat_prompt(), persona.build_system_prompt("answer")):
            self.assertIn("HONESTY", prompt)
            self.assertIn("SAFETY", prompt)
            self.assertIn("never claim to be human", prompt.lower())

    def test_ink_is_only_mentioned_as_something_to_avoid(self):
        for prompt in (persona.build_chat_prompt(), persona.build_system_prompt("answer")):
            for line in prompt.splitlines():
                if MOTIF.search(line):
                    self.assertIn("ONLY when", line)

    def test_lookup_and_style_sections_still_build(self):
        prompt = persona.build_chat_prompt(sources=["steam", "wiki"], style="plain", has_images=True)
        self.assertIn("steam, wiki", prompt)
        self.assertIn("Never output JSON", prompt)
        self.assertIn("screenshot", prompt)


if __name__ == "__main__":
    unittest.main()
