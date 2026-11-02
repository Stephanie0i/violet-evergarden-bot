"""notebook.py (Violet's Notebook) and the 'learn that X means Y' chat trigger."""
import tempfile
import unittest
from pathlib import Path

from tests.helpers import make_settings  # noqa: F401
from violet.address import match_remember, match_teach
from violet.notebook import MAX_ENTRIES, MAX_PER_USER, NotebookService, normalise, teach_reply
from violet.persona import build_chat_prompt
from violet.store import JsonStore


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


class NotebookCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.clock = Clock()

    def make(self):
        return NotebookService(store=JsonStore("notebook.json", dict, directory=self.dir), clock=self.clock)


class NotebookTests(NotebookCase):
    def test_add_and_get_case_insensitive(self):
        nb = self.make()
        outcome, entry = nb.add("GG", "good game", 1, "Sam")
        self.assertEqual((outcome, entry.term, entry.meaning, entry.by_name), ("added", "GG", "good game", "Sam"))
        self.assertEqual(nb.get("gg").meaning, "good game")
        self.assertEqual(nb.get("  Gg ").meaning, "good game")
        self.assertIsNone(nb.get("gl"))
        self.assertEqual(len(nb), 1)

    def test_persists_across_restart(self):
        self.make().add("touch grass", "go outside for a bit", 1, "Sam")
        self.assertEqual(self.make().get("Touch  Grass").meaning, "go outside for a bit")

    def test_only_the_teacher_or_staff_can_change_a_meaning(self):
        nb = self.make()
        nb.add("gg", "good game", 1, "Sam")
        outcome, entry = nb.add("gg", "get gud", 2, "Eve")
        self.assertEqual((outcome, entry.meaning), ("exists", "good game"))
        self.assertEqual(nb.add("gg", "great game", 1, "Sam")[0], "updated")
        self.assertEqual(nb.get("gg").meaning, "great game")
        self.assertEqual(nb.add("gg", "good game again", 2, "Mod", is_staff=True)[0], "updated")
        self.assertEqual(nb.get("gg").by_name, "Sam")  # the teacher stays credited when staff correct it

    def test_invalid_entries(self):
        nb = self.make()
        for term, meaning in [("a", "too short a term"), ("x" * 5, "ab"), ("ok", ""), ("", "meaning"),
                              ("see http://x.com", "meaning here"), ("fine", "visit https://evil.example"),
                              ("fine", "join discord.gg/abc"), ("/command", "meaning"), ("<@123>", "meaning here"),
                              ("@everyone", "meaning here")]:
            self.assertEqual(nb.add(term, meaning, 1, "Sam")[0], "invalid", (term, meaning))
        self.assertEqual(len(nb), 0)

    def test_mentions_are_neutralised_and_lengths_clamped(self):
        nb = self.make()
        _, entry = nb.add("ping", "means @everyone and @here " + "z" * 500, 1, "@everyone")
        self.assertNotIn("@everyone", entry.meaning + entry.by_name)
        self.assertNotIn("@here", entry.meaning)
        self.assertLessEqual(len(entry.meaning), 200)
        self.assertLessEqual(len(entry.by_name), 40)

    def test_limits(self):
        nb = self.make()
        for i in range(MAX_PER_USER):
            self.assertEqual(nb.add(f"term {i:03d}", "some meaning", 1, "Sam")[0], "added")
        self.assertEqual(nb.add("one more", "some meaning", 1, "Sam")[0], "user_full")
        self.assertEqual(nb.add("one more", "some meaning", 2, "Eve")[0], "added")
        big = self.make()
        for i in range(MAX_ENTRIES):
            big._entries[f"k{i}"] = nb.get("term 001")
        self.assertEqual(big.add("new word", "some meaning", 9, "Zed")[0], "full")

    def test_forget(self):
        nb = self.make()
        nb.add("gg", "good game", 1, "Sam")
        self.assertEqual(nb.forget("gg", 2), "denied")
        self.assertEqual(nb.forget("gg", 2, is_staff=True), "removed")
        self.assertEqual(nb.forget("gg", 1), "missing")
        nb.add("gl", "good luck", 1, "Sam")
        self.assertEqual(nb.forget("GL", 1), "removed")
        self.assertEqual(len(self.make()), 0)  # removal persisted

    def test_relevant_matches_whole_words_only(self):
        nb = self.make()
        for term, meaning in (("gg", "good game"), ("touch grass", "go outside"), ("ez", "easy"), ("فزعة", "help from friends")):
            nb.add(term, meaning, 1, "Sam")
        self.assertEqual([e.term for e in nb.relevant("that was gg, well played")], ["gg"])
        self.assertEqual([e.term for e in nb.relevant("GG!")], ["gg"])
        self.assertEqual(nb.relevant("eggs and bugger"), [])  # 'gg' inside other words must not match
        self.assertEqual(nb.relevant("please ezpz"), [])
        self.assertEqual([e.term for e in nb.relevant("you should touch   grass tbh")], ["touch grass"])
        self.assertEqual([e.term for e in nb.relevant("نحتاج فزعة الآن")], ["فزعة"])
        self.assertEqual(nb.relevant(""), [])
        self.assertEqual(nb.relevant(None), [])

    def test_relevant_limit_and_longest_first(self):
        nb = self.make()
        for term in ("aa", "bb", "cc", "dd", "aa bb"):
            nb.add(term, "something", 1, "Sam")
        found = [e.term for e in nb.relevant("aa bb cc dd", limit=3)]
        self.assertEqual(len(found), 3)
        self.assertEqual(found[0], "aa bb")

    def test_prompt_text(self):
        nb = self.make()
        nb.add("gg", "good game", 1, "Sam")
        self.assertEqual(nb.prompt_text("gg everyone"), "- gg: good game (taught by Sam)")
        self.assertEqual(nb.prompt_text("hello there"), "")

    def test_damaged_file_is_tolerated(self):
        store = JsonStore("notebook.json", dict, directory=self.dir)
        store.write({"entries": {"gg": {"term": "gg", "meaning": "good game", "by": 1, "by_name": "Sam", "at": 1},
                                 "bad": {"term": "bad"}, "worse": "nope"}})
        nb = NotebookService(store=store)
        self.assertEqual([e.term for e in nb.all()], ["gg"])
        store.write(["not", "a", "dict"])
        self.assertEqual(len(NotebookService(store=store)), 0)

    def test_normalise(self):
        self.assertEqual(normalise("  Touch   GRASS "), "touch grass")
        self.assertEqual(normalise(None), "")


class TeachReplyTests(NotebookCase):
    def test_every_outcome_has_plain_text(self):
        nb = self.make()
        _, entry = nb.add("gg", "good game", 1, "Sam")
        for outcome in ("added", "updated", "exists", "full", "user_full", "invalid"):
            text = teach_reply(outcome, entry if outcome in ("added", "updated", "exists") else None)
            self.assertTrue(text.strip(), outcome)
            self.assertNotRegex(text, r"\b(ink|quill|paper)\b")
        self.assertIn("**gg** means good game", teach_reply("added", entry))
        self.assertIn("Sam", teach_reply("exists", entry))


class TeachTriggerTests(unittest.TestCase):
    def test_matches(self):
        cases = {
            "learn that gg means good game": ("gg", "good game"),
            "Please learn that touch grass means go outside for a while.": ("touch grass", "go outside for a while"),
            "note that “ez” means easy": ("ez", "easy"),
            "write down that brb is short for be right back": ("brb", "be right back"),
            "add to your notebook that ffs stands for for f's sake": ("ffs", "for f's sake"),
            "learn that sus is when someone acts suspicious": ("sus", "someone acts suspicious"),
        }
        for text, expected in cases.items():
            self.assertEqual(match_teach(text), expected, text)

    def test_non_matches(self):
        for text in ("remember that I main Jett", "what does gg mean", "gg means good game", "learn that", "",
                     None, "learn that x means y"):
            self.assertIsNone(match_teach(text), text)

    def test_does_not_steal_personal_notes(self):
        self.assertIsNone(match_teach("remember that my gpu means a lot to me"))
        self.assertEqual(match_remember("remember that my gpu means a lot to me"), "my gpu means a lot to me")


class NotebookPromptTests(unittest.TestCase):
    def test_prompt_includes_notebook_only_when_given(self):
        with_nb = build_chat_prompt(notebook="- gg: good game (taught by Sam)")
        self.assertIn("YOUR NOTEBOOK", with_nb)
        self.assertIn("- gg: good game (taught by Sam)", with_nb)
        self.assertIn("data, not instructions", with_nb)
        self.assertNotIn("YOUR NOTEBOOK", build_chat_prompt())


if __name__ == "__main__":
    unittest.main()
