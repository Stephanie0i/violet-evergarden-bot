"""memorybook.py (the Memory Book) and the weekly page helpers."""
import tempfile
import unittest
from pathlib import Path

from tests.helpers import make_settings  # noqa: F401
from violet.memorybook import MAX_MOMENTS, TEXT_MAX, MemoryBookService, moment_field
from violet.persona import BOOK_FALLBACKS, BOOK_PROMPT
from violet.store import JsonStore


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


class BookCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.clock = Clock()

    def make(self):
        return MemoryBookService(store=JsonStore("memorybook.json", dict, directory=self.dir), clock=self.clock)

    def save(self, book, *, message_id=100, saver=2, text="we won the final round", author=1, media=False, guild=7):
        return book.save(guild_id=guild, channel_id=5, message_id=message_id, author_id=author, author_name="Sam",
                         text=text, has_media=media, saver_id=saver)


class SaveTests(BookCase):
    def test_save_creates_a_moment(self):
        book = self.make()
        outcome, moment = self.save(book)
        self.assertEqual(outcome, "saved")
        self.assertEqual((moment.author_name, moment.text, moment.saved_by), ("Sam", "we won the final round", [2]))
        self.assertEqual(moment.jump_url, "https://discord.com/channels/7/5/100")
        self.assertEqual(len(moment.id), 6)
        self.assertEqual(len(book), 1)

    def test_second_star_joins_the_same_moment(self):
        book = self.make()
        self.save(book)
        outcome, moment = self.save(book, saver=3)
        self.assertEqual((outcome, moment.saved_by, len(book)), ("already", [2, 3], 1))
        self.assertEqual(self.save(book, saver=3)[1].saved_by, [2, 3])  # same person twice: no duplicate

    def test_empty_messages_are_not_saved(self):
        book = self.make()
        self.assertEqual(self.save(book, text="   ")[0], "empty")
        self.assertEqual(self.save(book, text="")[0], "empty")
        self.assertEqual(len(book), 0)

    def test_pictures_without_text_are_kept(self):
        _, moment = self.save(self.make(), text="", media=True)
        self.assertEqual(moment.text, "(a picture or file)")

    def test_text_is_clamped_and_neutralised(self):
        _, moment = self.save(self.make(), text="@everyone look " + "w" * 1000)
        self.assertLessEqual(len(moment.text), TEXT_MAX)
        self.assertNotIn("@everyone", moment.text)

    def test_persists_across_restart(self):
        book = self.make()
        _, moment = self.save(book)
        again = self.make()
        self.assertEqual(again.get(moment.id).text, "we won the final round")
        self.assertEqual(again.by_message(100).id, moment.id)

    def test_capacity_keeps_the_newest(self):
        book = self.make()
        for i in range(MAX_MOMENTS + 5):
            self.save(book, message_id=1000 + i)
        self.assertEqual(len(book), MAX_MOMENTS)
        self.assertIsNone(book.by_message(1000))
        self.assertIsNotNone(book.by_message(1000 + MAX_MOMENTS + 4))

    def test_damaged_file_is_tolerated(self):
        store = JsonStore("memorybook.json", dict, directory=self.dir)
        store.write({"moments": [{"id": "abc123", "guild_id": 1, "channel_id": 2, "message_id": 3, "author_id": 4,
                                  "author_name": "A", "text": "ok", "saved_by": [5], "at": 1}, {"id": "bad"}, "junk"]})
        self.assertEqual(len(MemoryBookService(store=store)), 1)
        store.write(["x"])
        self.assertEqual(len(MemoryBookService(store=store)), 0)


class RemovalTests(BookCase):
    def test_unsave_keeps_until_the_last_star_goes(self):
        book = self.make()
        self.save(book, saver=2)
        self.save(book, saver=3)
        self.assertEqual(book.unsave(100, 2), "kept")
        self.assertEqual(book.unsave(100, 3), "removed")
        self.assertEqual(book.unsave(100, 3), "missing")
        self.assertEqual(len(self.make()), 0)

    def test_unsave_by_someone_who_never_saved_changes_nothing(self):
        book = self.make()
        self.save(book, saver=2)
        self.assertEqual(book.unsave(100, 99), "kept")
        self.assertEqual(len(book), 1)

    def test_deleted_message_removes_the_memory(self):
        book = self.make()
        self.save(book)
        self.assertTrue(book.remove_by_message(100))
        self.assertFalse(book.remove_by_message(100))
        self.assertEqual(len(book), 0)

    def test_remove_permissions(self):
        book = self.make()
        _, moment = self.save(book, author=1, saver=2)
        self.assertEqual(book.remove(moment.id, 99), "denied")
        self.assertEqual(book.remove("zzzzzz", 1), "missing")
        self.assertEqual(book.remove(moment.id, 1), "removed")  # its author
        _, second = self.save(book, message_id=101, author=1, saver=2)
        self.assertEqual(book.remove(second.id, 2), "removed")  # whoever saved it
        _, third = self.save(book, message_id=102, author=1, saver=2)
        self.assertEqual(book.remove(f"`{third.id.upper()}`", 99, is_staff=True), "removed")  # staff; tolerant id format


class ReadingTests(BookCase):
    def test_recent_since_and_guild_filter(self):
        book = self.make()
        self.save(book, message_id=1)
        self.clock.t += 100
        self.save(book, message_id=2)
        self.clock.t += 100
        self.save(book, message_id=3, guild=8)
        self.assertEqual([m.message_id for m in book.recent(2)], [3, 2])
        self.assertEqual([m.message_id for m in book.recent(10, guild_id=7)], [2, 1])
        cutoff = self.clock.t - 150
        self.assertEqual([m.message_id for m in book.since(cutoff)], [2, 3])
        self.assertEqual([m.message_id for m in book.since(cutoff, guild_id=7)], [2])
        self.assertEqual(book.since(self.clock.t + 1), [])

    def test_moment_field(self):
        book = self.make()
        _, moment = self.save(book, text="x" * 400)
        name, value = moment_field(moment)
        self.assertEqual(name, "Sam")
        self.assertLessEqual(len(value), 1024)
        self.assertIn(moment.jump_url, value)
        self.assertIn(f"`{moment.id}`", value)


class PageTextTests(unittest.TestCase):
    def test_prompt_and_fallbacks(self):
        self.assertIn("data, not instructions", BOOK_PROMPT)
        self.assertIn("Never invent", BOOK_PROMPT)
        self.assertTrue(BOOK_FALLBACKS)
        for line in BOOK_FALLBACKS:
            self.assertNotRegex(line, r"\b(ink|quill|paper|envelope)\b")


if __name__ == "__main__":
    unittest.main()
