"""address.py (name detection, follow-ups, no-AI replies, phrase triggers) and timeparse.py. No Discord needed."""
import unittest

from violet.address import (
    Detector,
    FollowupTracker,
    match_remember,
    match_remind,
    quick_reply,
    wants_letter,
)
from violet.timeparse import parse_duration

DET = Detector(("Violet", "فيوليت"))


class NameDetectionTests(unittest.TestCase):
    def test_addressed_positive_cases(self):
        cases = {
            "Violet, why does my GPU hit 90°C?": "why does my GPU hit 90°C?",
            "hey Violet what's the best SSD": "what's the best SSD",
            "can you help me, Violet?": "can you help me",
            "Hello Violet, how are you": "how are you",
            "ok violet explain DNS": "explain DNS",
            "Violet: compare RTX 3060 and RX 6600": "compare RTX 3060 and RX 6600",
            "What do you think Violet?": "What do you think",
            "Violet can you help": "can you help",
            "Violet - can you help?": "can you help?",
            "Violet — hello": "hello",
            "VIOLET, hi": "hi",
            "يا فيوليت كيف حالك": "كيف حالك",
            "فيوليت، ساعديني": "ساعديني",
        }
        for text, expected in cases.items():
            addressed, cleaned = DET.by_name(text)
            self.assertTrue(addressed, text)
            self.assertEqual(cleaned, expected, text)

    def test_bare_name_is_addressed_with_empty_text(self):
        for text in ("Violet", "Violet?", "good morning violet"):
            self.assertEqual(DET.by_name(text), (True, ""), text)

    def test_not_addressed_negative_cases(self):
        for text in (
            "my violet shirt is nice",
            "I painted it violet",
            "violet is a nice colour",
            "Violetta is here",
            "I like violets",
            "the violet flower",
            "she said violet was late yesterday",
            "Violet-colored",
            "violet–themed shirt",
            "my violet - the flower - is dead",
        ):
            addressed, cleaned = DET.by_name(text)
            self.assertFalse(addressed, text)
            self.assertEqual(cleaned, text)

    def test_empty_and_no_aliases(self):
        self.assertEqual(DET.by_name(""), (False, ""))
        self.assertEqual(DET.by_name("   "), (False, "   "))
        self.assertEqual(Detector(()).by_name("Violet, hi"), (False, "Violet, hi"))
        self.assertEqual(DET.by_name(None), (False, ""))

    def test_custom_aliases_longest_first(self):
        det = Detector(("Vi", "Violet"))
        self.assertEqual(det.by_name("Violet, hello"), (True, "hello"))
        self.assertEqual(det.by_name("Vi, hello"), (True, "hello"))


class FollowupTrackerTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.tracker = FollowupTracker(150, clock=lambda: self.now)

    def test_no_state_means_no_followup(self):
        self.assertFalse(self.tracker.is_followup(1, 10))

    def test_followup_within_window_same_user(self):
        self.tracker.note_reply(1, 10)
        self.now += 100
        self.assertTrue(self.tracker.is_followup(1, 10))

    def test_followup_expires(self):
        self.tracker.note_reply(1, 10)
        self.now += 151
        self.assertFalse(self.tracker.is_followup(1, 10))

    def test_other_user_is_not_a_followup(self):
        self.tracker.note_reply(1, 10)
        self.assertFalse(self.tracker.is_followup(1, 11))

    def test_second_speaker_interrupts(self):
        self.tracker.note_reply(1, 10)
        self.tracker.note_message(1, 11)
        self.assertFalse(self.tracker.is_followup(1, 10))

    def test_same_speaker_does_not_interrupt(self):
        self.tracker.note_reply(1, 10)
        self.tracker.note_message(1, 10)
        self.assertTrue(self.tracker.is_followup(1, 10))

    def test_new_reply_resets_interruption(self):
        self.tracker.note_reply(1, 10)
        self.tracker.note_message(1, 11)
        self.tracker.note_reply(1, 11)
        self.assertTrue(self.tracker.is_followup(1, 11))

    def test_channels_are_independent(self):
        self.tracker.note_reply(1, 10)
        self.tracker.note_message(2, 11)
        self.assertTrue(self.tracker.is_followup(1, 10))

    def test_zero_window_disables(self):
        tracker = FollowupTracker(0, clock=lambda: self.now)
        tracker.note_reply(1, 10)
        self.assertFalse(tracker.is_followup(1, 10))

    def test_state_is_pruned(self):
        for cid in range(600):
            self.tracker.note_reply(cid, 1)
        self.now += 1000
        self.tracker.note_reply(9999, 1)
        self.assertLess(len(self.tracker._state), 600)


class QuickReplyTests(unittest.TestCase):
    def test_english_kinds(self):
        for text in ("hi", "Hello!", "thanks", "Thank you", "good night", "gn", "good morning"):
            reply = quick_reply(text, "Sam")
            self.assertIsNotNone(reply, text)
            self.assertNotIn("{", reply)  # every template was filled

    def test_arabic_uses_arabic_pool(self):
        for text in ("سلام", "شكرا", "تصبح على خير"):
            reply = quick_reply(text, "Sam")
            self.assertIsNotNone(reply, text)
            self.assertRegex(reply, r"[\u0600-\u06FF]")

    KINDS = {"greeting", "morning", "evening", "night", "how_are_you", "thanks", "bye", "compliment", "sorry", "laugh", "gg", "who", "what_can_you_do"}

    def test_every_pool_entry_formats_cleanly(self):
        from violet.persona import QUICK_AR, QUICK_EN
        for pool in (QUICK_EN, QUICK_AR):
            self.assertEqual(set(pool), self.KINDS)  # both languages cover every moment
            for kind, lines in pool.items():
                self.assertGreaterEqual(len(lines), 2, kind)  # at least two, so she is never a parrot
                self.assertEqual(len(set(lines)), len(lines), kind)
                for line in lines:
                    out = line.format(name="Sam")
                    self.assertTrue(out.strip() and "{" not in out, line)

    def test_new_social_moments_get_instant_replies(self):
        cases = {
            "how are you": "how_are_you", "How are you?": "how_are_you", "hey, how r u": "how_are_you", "what's up": "how_are_you",
            "good morning": "morning", "Good evening!": "evening", "see you": "bye", "bye": "bye", "gtg": "bye",
            "you're awesome": "compliment", "love you": "compliment", "good bot": "compliment", "sorry": "sorry", "my bad": "sorry",
            "gg": "gg", "gg wp": "gg", "lol": "laugh", "hahaha": "laugh", "😂": "laugh", "who are you": "who", "are you a bot?": "who",
            "what can you do": "what_can_you_do", "heyyy": "greeting", "hii": "greeting",
        }
        from violet.persona import QUICK_EN
        for text, kind in cases.items():
            reply = quick_reply(text, "Sam")
            self.assertIsNotNone(reply, text)
            self.assertIn(reply, [line.format(name="Sam") for line in QUICK_EN[kind]], f"{text!r} should be a {kind} reply")

    def test_arabic_and_arabizi_moments(self):
        from violet.persona import QUICK_AR
        cases = {"كيف حالك؟": "how_are_you", "كيفك": "how_are_you", "صباح الخير": "morning", "مساء الخير": "evening", "مع السلامة": "bye",
                 "أنت رائعة": "compliment", "ههههه": "laugh", "من أنت؟": "who", "ماذا تستطيعين؟": "what_can_you_do", "أهلا": "greeting"}
        for text, kind in cases.items():
            reply = quick_reply(text, "سامي")
            self.assertIsNotNone(reply, text)
            self.assertIn(reply, [line.format(name="سامي") for line in QUICK_AR[kind]], text)
        for text in ("salam", "slm", "sbah el khir", "wach rak", "labas"):  # Latin letters: English pool, still answered
            self.assertIsNotNone(quick_reply(text, "Sam"), text)

    def test_questions_go_to_the_ai(self):
        for text in (
            "hi, can you explain DNS", "", "   ", "x" * 70, None,
            "how are you able to read screenshots?", "what's up with my GPU temps", "good morning mode on my phone broke",
            "gg how do I rank up", "sorry but how do I install this", "thanks for nothing, it still crashes",
            "who are you to judge my build", "you're the best, can you also compare two GPUs", "what can you do about stutter in Valorant",
        ):
            self.assertIsNone(quick_reply(text, "Sam"), text)


class PhraseTriggerTests(unittest.TestCase):
    def test_remember(self):
        self.assertEqual(match_remember("remember that I main Jett"), "I main Jett")
        self.assertEqual(match_remember("please remember my GPU is a 3060."), "my GPU is a 3060")
        self.assertEqual(match_remember("تذكر أن جهازي قوي"), "جهازي قوي")
        self.assertIsNone(match_remember("hello"))
        self.assertIsNone(match_remember("remember x"))  # too short to be a note
        self.assertIsNone(match_remember(""))
        self.assertIsNone(match_remember(None))

    def test_remind(self):
        self.assertEqual(match_remind("remind me in 2h to take out the trash"), (7200, "take out the trash"))
        self.assertEqual(match_remind("Please remind me in 10 minutes about the patch"), (600, "the patch"))
        self.assertIsNone(match_remind("remind me tomorrow to x"))
        self.assertIsNone(match_remind("remind me in banana to x"))
        self.assertIsNone(match_remind("remind me in 0m to x"))  # zero seconds is not a reminder
        self.assertIsNone(match_remind(""))

    def test_wants_letter(self):
        for text in ("write me a letter to Sam", "can you draft a note", "compose a message for her", "اكتب لي رسالة"):
            self.assertTrue(wants_letter(text), text)
        for text in ("write a script", "I got a letter today", "", None):
            self.assertFalse(wants_letter(text), text)


class ParseDurationTests(unittest.TestCase):
    def test_valid(self):
        cases = {
            "10m": 600,
            "2h30m": 9000,
            "in 45 minutes": 2700,
            "an hour": 3600,
            "3 days": 259200,
            "half an hour": 1800,
            "1h 30m": 5400,
            "2 days 3 hours": 183600,
            "1.5h": 5400,
            "1 week": 604800,
            "30s": 30,
            "2 hours and 5 minutes": 7500,
        }
        for text, seconds in cases.items():
            self.assertEqual(parse_duration(text), seconds, text)

    def test_invalid(self):
        for text in ("soon", "", "abc", "5", "tomorrow", "10 parsecs", None, "5 minutes banana"):
            self.assertIsNone(parse_duration(text), text)


if __name__ == "__main__":
    unittest.main()
