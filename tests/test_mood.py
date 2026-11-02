"""mood.py: reading what a message seems to want. It must catch the clear cases and stay quiet about ordinary questions."""
import unittest

from tests import helpers  # noqa: F401
from violet.mood import read


class Mood(unittest.TestCase):
    def kind(self, text):
        r = read(text)
        return r.kind if r else None

    def test_distress_is_taken_seriously_and_wins_over_everything(self):
        for text in ("i want to die", "I think about killing myself", "I can't go on like this", "nobody would care, I'd be better off without me",
                     "my dad hits me", "بدي أموت", "أريد أن أموت", "فكرت في الانتحار"):
            self.assertEqual(self.kind(text), "distress", text)
        r = read("i want to die, this game is trash and you are stupid")
        self.assertEqual(r.kind, "distress")  # rude words do not hide a person in trouble
        self.assertIn("emergency or crisis", r.hint)
        self.assertIn("Drop humour", r.hint)

    def test_venting(self):
        for text in ("I'm so tired and sad today", "i feel really lonely", "what a terrible day", "I just need to vent", "انا تعبان اليوم", "يوم سيء جدا"):
            self.assertEqual(self.kind(text), "vent", text)

    def test_technical_frustration_is_not_confused_with_venting(self):
        for text in ("I'm so tired of this game crashing", "ugh why won't it launch", "it keeps crashing on startup", "wtf this is still not working"):
            self.assertEqual(self.kind(text), "stuck", text)

    def test_celebrating(self):
        for text in ("I finally built my first PC!", "i just won my ranked match", "I passed my exam", "just bought a new GPU", "نجحت في الامتحان"):
            self.assertEqual(self.kind(text), "celebrate", text)

    def test_celebration_is_not_triggered_by_problems(self):
        for text in ("I got a blue screen", "i got an error when launching", "I have a problem with my new pc not booting"):
            self.assertNotEqual(self.kind(text), "celebrate", text)

    def test_a_new_thing_with_a_problem_is_a_problem(self):
        for text in ("I got a new PC but it won't boot", "just bought a new GPU and I get a black screen, help"):
            self.assertNotEqual(self.kind(text), "celebrate", text)
        self.assertEqual(self.kind("I finally fixed my PC!"), "celebrate")  # "fixed" is good news; "fix" is a request

    def test_asking_if_she_gets_bored_is_curiosity_not_boredom(self):
        self.assertEqual(self.kind("do you ever get bored?"), "curious")
        self.assertEqual(self.kind("i'm bored, what should i play"), "decide")  # a question to answer beats a mood

    def test_boredom(self):
        for text in ("i'm so bored", "nothing to play tonight", "entertain me", "talk to me", "انا زهقان"):
            self.assertEqual(self.kind(text), "bored", text)

    def test_deciding(self):
        for text in ("which one should I get, the 4060 or the 7600?", "should I buy a new phone or wait", "what should I play next", "أيهما أفضل للألعاب؟"):
            self.assertEqual(self.kind(text), "decide", text)

    def test_rudeness(self):
        for text in ("shut up", "you are useless", "stupid bot", "اسكتي"):
            self.assertEqual(self.kind(text), "rude", text)

    def test_curiosity_about_her(self):
        for text in ("are you real?", "do you ever get bored", "what's your favorite game", "do you like anime"):
            self.assertEqual(self.kind(text), "curious", text)

    def test_ordinary_messages_have_no_reading(self):
        for text in ("how do I update my GPU driver", "what are the specs of the Steam Deck", "kill the boss with the fire sword", "recommend an anime like Frieren",
                     "my fps drops in Valorant", "", "ok", None):
            self.assertIsNone(read(text), text)

    def test_every_hint_is_one_calm_paragraph(self):
        from violet.mood import _RULES
        kinds = [k for k, _, _ in _RULES]
        self.assertEqual(len(kinds), len(set(kinds)))
        for _, _, hint in _RULES:
            self.assertTrue(30 < len(hint) < 700)
            self.assertNotIn("\n", hint)


if __name__ == "__main__":
    unittest.main()
