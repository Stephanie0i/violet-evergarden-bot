"""Data layer and pure helpers: store, runtime settings, profiles, reminders, game nights, letters, limits,
conversation memory, utils, config. None of these need a Discord connection."""
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from tests.helpers import make_settings  # noqa: F401  (also sets DISCORD_TOKEN)
from violet import config
from violet.gamenights import CLOSE_AFTER_CREATE, CLOSE_AFTER_START, MAX_ACTIVE_PER_HOST, GameNightService
from violet.letters import MAX_KEPT_PER_USER, OCCASIONS, LetterService, occasion_info
from violet.limits import UsageGuard
from violet.memory import ConversationMemory
from violet.profiles import MAX_NOTES, ProfileStore
from violet.reminders import MAX_PER_USER, MAX_SECONDS, MIN_SECONDS, ReminderService
from violet.runtime import RuntimeSettings
from violet.store import JsonStore
from violet.utils import (
    as_str,
    as_str_list,
    clean_model_text,
    extract_json,
    format_duration,
    neutralize_mentions,
    strip_bot_mention,
    strip_reasoning,
    truncate,
)


class TmpDirCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def store(self, name, default):
        return JsonStore(name, default, directory=self.dir)


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


# --------------------------------------------------------------------------- store
class JsonStoreTests(TmpDirCase):
    def test_missing_file_gives_default(self):
        self.assertEqual(self.store("a.json", dict).read(), {})
        self.assertEqual(self.store("b.json", list).read(), [])

    def test_roundtrip_unicode(self):
        s = self.store("a.json", dict)
        s.write({"name": "فيوليت", "n": 3})
        self.assertEqual(s.read(), {"name": "فيوليت", "n": 3})
        self.assertIn("فيوليت", s.path.read_text(encoding="utf-8"))  # not escaped

    def test_write_leaves_no_temp_file(self):
        s = self.store("a.json", dict)
        s.write({"x": 1})
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["a.json"])

    def test_creates_missing_directory(self):
        s = JsonStore("a.json", dict, directory=self.dir / "deep" / "er")
        s.write({"x": 1})
        self.assertEqual(s.read(), {"x": 1})

    def test_corrupt_file_is_kept_and_default_returned(self):
        s = self.store("a.json", dict)
        s.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(s.read(), {})
        self.assertTrue((self.dir / "a.corrupt").exists())
        self.assertFalse(s.path.exists())

    def test_write_failure_does_not_raise(self):
        s = JsonStore("a.json", dict, directory=self.dir / "x")
        with mock.patch.object(Path, "mkdir", side_effect=OSError("disk full")):
            s.write({"x": 1})  # logged, not raised

    def test_default_factory_gives_fresh_objects(self):
        s = self.store("a.json", list)
        a = s.read()
        a.append(1)
        self.assertEqual(s.read(), [])

    def test_data_dir_follows_env(self):
        with mock.patch.dict(os.environ, {"DATA_DIR": "/somewhere"}):
            from violet.store import data_dir
            self.assertEqual(data_dir(), Path("/somewhere"))


# --------------------------------------------------------------------------- runtime settings
class RuntimeSettingsTests(TmpDirCase):
    def make(self, **kw):
        return RuntimeSettings(make_settings(**kw), store=self.store("settings.json", dict))

    def test_defaults_come_from_settings(self):
        rt = self.make(allowed_channel_ids=frozenset({5, 3}), followup_seconds=0)
        self.assertEqual(rt.get("chat_channels"), [3, 5])
        self.assertFalse(rt.get("followups"))
        self.assertTrue(rt.get("name_detection"))
        self.assertEqual(rt.reply_style, "auto")
        self.assertTrue(rt.get("memory_book"))

    def test_set_persists_across_instances(self):
        rt = self.make()
        rt.set("reply_style", "plain")
        rt.set("digest_channel_id", 99)
        again = self.make()
        self.assertEqual(again.reply_style, "plain")
        self.assertEqual(again.get("digest_channel_id"), 99)

    def test_unknown_key_rejected(self):
        with self.assertRaises(KeyError):
            self.make().set("nonsense", 1)

    def test_toggle(self):
        rt = self.make()
        self.assertFalse(rt.toggle("vision"))
        self.assertTrue(rt.toggle("vision"))

    def test_bad_style_falls_back_to_auto(self):
        rt = self.make()
        rt.set("reply_style", "neon")
        self.assertEqual(rt.reply_style, "auto")

    def test_channel_allowed(self):
        rt = self.make()
        self.assertTrue(rt.channel_allowed(123))  # empty list = everywhere
        rt.set("chat_channels", [1, 2])
        self.assertTrue(rt.channel_allowed(2))
        self.assertFalse(rt.channel_allowed(3))
        self.assertEqual(rt.chat_channels, frozenset({1, 2}))

    def test_non_dict_file_is_ignored(self):
        self.store("settings.json", dict).write([1, 2, 3])
        self.assertEqual(self.make().reply_style, "auto")


# --------------------------------------------------------------------------- profiles
class ProfileTests(TmpDirCase):
    def make(self):
        return ProfileStore(store=self.store("profiles.json", dict))

    def test_empty_profile(self):
        p = self.make()
        self.assertFalse(p.has_data(1))
        self.assertEqual(p.prompt_text(1), "")
        self.assertEqual(p.get(1), {})

    def test_set_fields_and_prompt_text(self):
        p = self.make()
        p.set_fields(1, platform="PC", hardware="RTX 3060", favorites="", about="")
        self.assertTrue(p.has_data(1))
        text = p.prompt_text(1)
        self.assertIn("Platform(s): PC", text)
        self.assertIn("Hardware: RTX 3060", text)
        self.assertNotIn("Favourite", text)

    def test_blank_field_clears_it_and_prunes_empty_profile(self):
        p = self.make()
        p.set_fields(1, platform="PC")
        p.set_fields(1, platform="  ")
        self.assertFalse(p.has_data(1))
        self.assertNotIn("1", p._data)

    def test_fields_are_clamped_and_neutralised(self):
        p = self.make()
        p.set_fields(1, about="@everyone " + "x" * 500)
        stored = p.get(1)["about"]
        self.assertLessEqual(len(stored), 200)
        self.assertNotIn("@everyone", stored)

    def test_unknown_fields_ignored(self):
        p = self.make()
        p.set_fields(1, password="hunter2")
        self.assertFalse(p.has_data(1))

    def test_notes(self):
        p = self.make()
        self.assertTrue(p.add_note(1, "I main Jett"))
        self.assertTrue(p.add_note(1, "I main Jett"))  # duplicate is accepted, not doubled
        self.assertEqual(p.get(1)["notes"], ["I main Jett"])
        self.assertIn("Note: I main Jett", p.prompt_text(1))

    def test_note_rejections(self):
        p = self.make()
        self.assertFalse(p.add_note(1, "  "))
        self.assertFalse(p.add_note(1, "ab"))
        self.assertFalse(p.add_note(1, "see https://example.com"))
        self.assertFalse(p.add_note(1, "see HTTP://example.com"))
        self.assertFalse(p.has_data(1))

    def test_note_limit(self):
        p = self.make()
        for i in range(MAX_NOTES):
            self.assertTrue(p.add_note(1, f"note number {i}"))
        self.assertFalse(p.add_note(1, "one too many"))
        self.assertEqual(len(p.get(1)["notes"]), MAX_NOTES)

    def test_clear_notes_keeps_fields(self):
        p = self.make()
        p.set_fields(1, platform="PC")
        p.add_note(1, "a note")
        p.clear_notes(1)
        self.assertEqual(p.get(1), {"platform": "PC"})
        p.clear_notes(2)  # unknown user: no error

    def test_delete_and_persistence(self):
        p = self.make()
        p.set_fields(1, platform="PC")
        self.assertEqual(self.make().get(1), {"platform": "PC"})
        self.assertTrue(p.delete(1))
        self.assertFalse(p.delete(1))
        self.assertFalse(self.make().has_data(1))

    def test_users_are_isolated(self):
        p = self.make()
        p.set_fields(1, platform="PC")
        p.set_fields(2, platform="Switch")
        self.assertEqual(p.get(1)["platform"], "PC")
        self.assertEqual(p.get(2)["platform"], "Switch")


# --------------------------------------------------------------------------- reminders
class ReminderTests(TmpDirCase):
    def setUp(self):
        super().setUp()
        self.clock = Clock()

    def make(self):
        return ReminderService(store=self.store("reminders.json", list), clock=self.clock)

    def add(self, svc, user=1, seconds=60, text="stretch"):
        return svc.add(user_id=user, channel_id=7, text=text, seconds=seconds)

    def test_add_and_list_sorted(self):
        svc = self.make()
        late = self.add(svc, seconds=3600)
        soon = self.add(svc, seconds=60)
        self.assertEqual([r.id for r in svc.list_for(1)], [soon.id, late.id])
        self.assertEqual(svc.list_for(2), [])

    def test_seconds_are_clamped(self):
        svc = self.make()
        self.assertEqual(self.add(svc, seconds=1).due - self.clock(), MIN_SECONDS)
        self.assertEqual(self.add(svc, seconds=10**9).due - self.clock(), MAX_SECONDS)

    def test_per_user_limit(self):
        svc = self.make()
        for _ in range(MAX_PER_USER):
            self.assertIsNotNone(self.add(svc))
        self.assertIsNone(self.add(svc))
        self.assertIsNotNone(self.add(svc, user=2))

    def test_due_and_complete(self):
        svc = self.make()
        r = self.add(svc, seconds=60)
        self.assertEqual(svc.due(), [])
        self.clock.t += 61
        self.assertEqual([x.id for x in svc.due()], [r.id])
        svc.complete(r.id)
        self.assertEqual(svc.due(), [])

    def test_cancel_only_own(self):
        svc = self.make()
        r = self.add(svc)
        self.assertFalse(svc.cancel(2, r.id))
        self.assertTrue(svc.cancel(1, r.id))
        self.assertFalse(svc.cancel(1, r.id))

    def test_text_is_clamped_and_neutralised(self):
        svc = self.make()
        r = self.add(svc, text="@here " + "y" * 1000)
        self.assertLessEqual(len(r.text), 300)
        self.assertNotIn("@here", r.text)

    def test_survives_restart_and_skips_bad_rows(self):
        svc = self.make()
        r = self.add(svc)
        raw = svc._store.read()
        raw.append({"bogus": True})
        svc._store.write(raw)
        again = self.make()
        self.assertEqual([x.id for x in again.list_for(1)], [r.id])

    def test_when_phrase(self):
        r = self.add(self.make(), seconds=60)
        self.assertEqual(ReminderService.when_phrase(r), f"<t:{int(r.due)}:R>")


# --------------------------------------------------------------------------- game nights
class GameNightTests(TmpDirCase):
    def setUp(self):
        super().setUp()
        self.clock = Clock()

    def make(self):
        return GameNightService(store=self.store("gamenights.json", dict), clock=self.clock)

    def night(self, svc, *, slots=2, host=1, starts_at=0.0):
        return svc.create(host_id=host, host_name="Host", game="Valorant", when_text="tonight", slots=slots,
                          note="bring snacks", channel_id=5, starts_at=starts_at)

    def test_host_is_first_player(self):
        svc = self.make()
        n = self.night(svc)
        self.assertEqual(n.players, [1])
        self.assertEqual(svc.hosted_since(0), 1)

    def test_slots_are_clamped(self):
        svc = self.make()
        self.assertEqual(self.night(svc, slots=1).slots, 2)
        self.assertEqual(self.night(svc, slots=999, host=2).slots, 25)

    def test_active_limit_per_host(self):
        svc = self.make()
        for _ in range(MAX_ACTIVE_PER_HOST):
            self.assertIsNotNone(self.night(svc))
        self.assertIsNone(self.night(svc))
        self.assertIsNotNone(self.night(svc, host=2))

    def test_join_waitlist_already(self):
        svc = self.make()
        n = self.night(svc, slots=2)
        self.assertEqual(svc.join(n.id, 2), "joined")
        self.assertEqual(svc.join(n.id, 2), "already")
        self.assertEqual(svc.join(n.id, 3), "waitlisted")
        self.assertEqual(svc.join(n.id, 3), "waitlisted")
        self.assertEqual(n.players, [1, 2])
        self.assertEqual(n.waitlist, [3])

    def test_leave_promotes_first_in_waitlist(self):
        svc = self.make()
        n = self.night(svc, slots=2)
        svc.join(n.id, 2)
        svc.join(n.id, 3)
        svc.join(n.id, 4)
        self.assertEqual(svc.leave(n.id, 2), ("left", 3))
        self.assertEqual(n.players, [1, 3])
        self.assertEqual(n.waitlist, [4])

    def test_leaving_the_waitlist_promotes_nobody(self):
        svc = self.make()
        n = self.night(svc, slots=2)
        svc.join(n.id, 2)
        svc.join(n.id, 3)
        self.assertEqual(svc.leave(n.id, 3), ("left", None))
        self.assertEqual(n.waitlist, [])

    def test_maybe_frees_a_slot_for_the_waitlist(self):
        svc = self.make()
        n = self.night(svc, slots=2)
        svc.join(n.id, 2)
        svc.join(n.id, 3)
        self.assertEqual(svc.mark_maybe(n.id, 2), "maybe")
        self.assertEqual(n.players, [1, 3])
        self.assertEqual(n.maybe, [2])

    def test_joining_removes_maybe(self):
        svc = self.make()
        n = self.night(svc, slots=3)
        svc.mark_maybe(n.id, 2)
        svc.join(n.id, 2)
        self.assertEqual((n.players, n.maybe), ([1, 2], []))

    def test_unknown_and_closed(self):
        svc = self.make()
        self.assertEqual(svc.join("nope", 1), "missing")
        self.assertEqual(svc.mark_maybe("nope", 1), "missing")
        self.assertEqual(svc.leave("nope", 1), ("missing", None))
        n = self.night(svc)
        svc.cancel(n.id)
        self.assertEqual(svc.join(n.id, 2), "closed")
        self.assertEqual(svc.mark_maybe(n.id, 2), "closed")
        self.assertEqual(svc.leave(n.id, 1), ("closed", None))
        self.assertIsNone(svc.cancel(n.id))  # already cancelled
        self.assertIsNone(svc.cancel("nope"))

    def test_text_is_neutralised(self):
        svc = self.make()
        n = svc.create(host_id=1, host_name="H", game="@everyone game", when_text="@here", slots=4, note="@everyone",
                       channel_id=1)
        for value in (n.game, n.when_text, n.note):
            self.assertNotIn("@everyone", value)
            self.assertNotIn("@here", value)

    def test_tick_starts_then_closes(self):
        svc = self.make()
        n = self.night(svc, starts_at=self.clock() + 120)
        self.assertEqual(svc.tick(), ([], []))
        self.clock.t += 121
        starting, closing = svc.tick()
        self.assertEqual([g.id for g in starting], [n.id])
        self.assertEqual(closing, [])
        self.assertEqual(svc.tick(), ([], []))  # only announced once
        self.clock.t += CLOSE_AFTER_START
        starting, closing = svc.tick()
        self.assertEqual(starting, [])
        self.assertEqual([g.id for g in closing], [n.id])
        self.assertEqual(n.state, "closed")

    def test_unscheduled_night_closes_after_a_day(self):
        svc = self.make()
        n = self.night(svc)
        self.clock.t += CLOSE_AFTER_CREATE - 1
        self.assertEqual(svc.tick(), ([], []))
        self.clock.t += 2
        self.assertEqual([g.id for g in svc.tick()[1]], [n.id])

    def test_old_closed_nights_are_forgotten(self):
        svc = self.make()
        n = self.night(svc)
        svc.cancel(n.id)
        self.clock.t += 4 * 86400
        svc.tick()
        self.assertIsNone(svc.get(n.id))

    def test_persistence_and_message_id(self):
        svc = self.make()
        n = self.night(svc)
        svc.set_message(n.id, 4242)
        svc.set_message("nope", 1)  # ignored
        again = self.make()
        self.assertEqual(again.get(n.id).message_id, 4242)
        self.assertEqual(again.hosted_since(0), 1)


# --------------------------------------------------------------------------- letters
class LetterTests(TmpDirCase):
    def setUp(self):
        super().setUp()
        self.clock = Clock()

    def make(self):
        return LetterService(store=self.store("letters.json", dict), clock=self.clock)

    def write(self, svc, *, frm=1, to=2, anonymous=False, **kw):
        return svc.create(from_id=frm, from_name="Ann", to_id=to, to_name="Bob", text="Dear Bob, thank you.",
                          sign_off="Ann", occasion=kw.pop("occasion", "thanks"), tone="heartfelt",
                          anonymous=anonymous, **kw)

    def test_numbering_and_labels(self):
        svc = self.make()
        a, b = self.write(svc), self.write(svc)
        self.assertEqual((a.no, b.no), (1, 2))
        self.assertEqual(a.number, "№ 0001")
        self.assertEqual(svc.total_written, 2)
        self.assertEqual(a.sender_label, "Ann")
        self.assertEqual(self.write(svc, anonymous=True).sender_label, "An anonymous friend")

    def test_numbering_survives_restart(self):
        svc = self.make()
        self.write(svc)
        self.assertEqual(self.write(self.make()).no, 2)

    def test_rate_limit_window(self):
        svc = self.make()
        for _ in range(3):
            self.write(svc)
        self.assertEqual(svc.sent_today(1), 3)
        self.assertEqual(svc.sent_today(2), 0)
        self.clock.t += 86401
        self.assertEqual(svc.sent_today(1), 0)

    def test_open_is_first_time_only(self):
        svc = self.make()
        letter = self.write(svc)
        self.assertEqual(svc.unopened_count(2), 1)
        opened, first = svc.mark_opened(letter.id)
        self.assertTrue(first)
        self.assertGreater(opened.opened_at, 0)
        self.assertFalse(svc.mark_opened(letter.id)[1])
        self.assertEqual(svc.unopened_count(2), 0)
        self.assertEqual(svc.mark_opened("nope"), (None, False))

    def test_delivery_info(self):
        svc = self.make()
        letter = self.write(svc)
        updated = svc.set_delivery(letter.id, via="channel", channel_id=9, message_id=77)
        self.assertEqual((updated.via, updated.channel_id, updated.message_id), ("channel", 9, 77))
        self.assertIsNone(svc.set_delivery("nope", via="dm"))

    def test_keep_limit(self):
        svc = self.make()
        first = self.write(svc)
        self.assertEqual(svc.keep(first.id, 2), "ok")
        self.assertEqual(svc.keep(first.id, 2), "ok")  # idempotent
        for _ in range(MAX_KEPT_PER_USER - 1):
            self.assertEqual(svc.keep(self.write(svc).id, 2), "ok")
        self.assertEqual(svc.keep(self.write(svc).id, 2), "full")
        self.assertEqual(svc.keep("nope", 2), "missing")

    def test_burn(self):
        svc = self.make()
        letter = self.write(svc)
        self.assertEqual(svc.burn(letter.id).id, letter.id)
        self.assertIsNone(svc.get(letter.id))
        self.assertIsNone(svc.burn(letter.id))

    def test_inbox_and_sent_newest_first(self):
        svc = self.make()
        one = self.write(svc)
        self.clock.t += 10
        two = self.write(svc)
        self.write(svc, frm=3, to=4)
        self.assertEqual([l.id for l in svc.inbox(2)], [two.id, one.id])
        self.assertEqual([l.id for l in svc.sent(1)], [two.id, one.id])
        self.assertEqual(svc.inbox(1), [])

    def test_purge_keeps_kept_letters(self):
        svc = self.make()
        old_kept, old_unkept = self.write(svc), self.write(svc)
        svc.keep(old_kept.id, 2)
        self.clock.t += 31 * 86400
        fresh = self.write(svc)
        gone = svc.purge_expired(30)
        self.assertEqual([l.id for l in gone], [old_unkept.id])
        self.assertIsNotNone(svc.get(old_kept.id))
        self.assertIsNotNone(svc.get(fresh.id))

    def test_delivered_stats_and_log_trim(self):
        svc = self.make()
        self.write(svc)
        self.clock.t += 8 * 86400
        self.write(svc)
        self.assertEqual(svc.delivered_since(self.clock() - 7 * 86400), 1)
        self.assertEqual(svc.delivered_since(0), 2)
        self.clock.t += 40 * 86400
        svc.purge_expired(30)
        self.assertEqual(svc.delivered_since(0), 0)

    def test_corrupt_store_shapes_are_tolerated(self):
        store = self.store("letters.json", dict)
        store.write({"counter": 5, "letters": [], "sends": "x", "delivered_log": {}})
        svc = LetterService(store=store, clock=self.clock)
        self.assertEqual(self.write(svc).no, 6)

    def test_occasions_have_complete_info(self):
        for key, (label, emoji, color, phrase) in OCCASIONS.items():
            self.assertTrue(label and emoji and phrase, key)
            self.assertIsInstance(color, int)
        self.assertEqual(occasion_info("unknown"), OCCASIONS["friendship"])
        self.assertEqual(len(OCCASIONS), 10)


# --------------------------------------------------------------------------- limits & memory
class UsageGuardTests(unittest.TestCase):
    def setUp(self):
        self.t = 0.0
        self.day = date(2026, 10, 19)
        self.guard = UsageGuard(5, 3, 5, clock=lambda: self.t, utc_day=lambda: self.day)

    def test_cooldown(self):
        self.assertTrue(self.guard.begin(1).ok)
        v = self.guard.begin(1)
        self.assertEqual((v.ok, v.kind), (False, "cooldown"))
        self.assertAlmostEqual(v.retry_after, 5)
        self.t += 5
        self.assertTrue(self.guard.begin(1).ok)

    def test_cooldown_is_per_user(self):
        self.guard.begin(1)
        self.assertTrue(self.guard.begin(2).ok)

    def test_hourly_limit_then_recovers(self):
        for _ in range(3):
            self.assertTrue(self.guard.begin(1).ok)
            self.t += 6
        v = self.guard.begin(1)
        self.assertEqual((v.ok, v.kind), (False, "hourly"))
        self.assertGreater(v.retry_after, 0)
        self.t += 3600
        self.assertTrue(self.guard.begin(1).ok)

    def test_daily_limit_and_rollover(self):
        for uid in range(5):
            self.assertTrue(self.guard.begin(uid).ok)
        self.assertEqual(self.guard.begin(99).kind, "daily")
        self.day = date(2026, 10, 20)
        self.assertTrue(self.guard.begin(99).ok)
        self.assertEqual(self.guard.daily_used, 1)

    def test_check_does_not_count(self):
        for _ in range(10):
            self.assertTrue(self.guard.check(1).ok)
        self.assertEqual(self.guard.daily_used, 0)

    def test_refund(self):
        self.guard.begin(1)
        self.guard.refund(1)
        self.assertEqual(self.guard.daily_used, 0)
        self.assertTrue(self.guard.begin(1).ok)  # cooldown also refunded
        self.guard.refund(2)  # refunding an unknown user must not raise or go negative
        self.assertGreaterEqual(self.guard.daily_used, 0)

    def test_prune_runs(self):
        for uid in range(200):
            self.guard._daily = 10**6
            self.guard._hourly = 10**6
            self.guard.commit(uid)
            self.t += 0.001
        self.t += 4000
        self.guard.commit(10_000)  # not a multiple of 200, so call prune directly
        self.guard._prune(self.t)
        self.assertLess(len(self.guard._last), 5)


class ConversationMemoryTests(unittest.TestCase):
    def setUp(self):
        self.t = 0.0
        self.mem = ConversationMemory(2, 100, max_keys=3, clock=lambda: self.t)

    def test_history_in_order_and_bounded(self):
        for i in range(10):
            self.mem.add("k", "user" if i % 2 == 0 else "assistant", f"m{i}")
        history = self.mem.history("k")
        self.assertEqual(len(history), 4)  # turns * 2
        self.assertEqual(history[-1], {"role": "assistant", "content": "m9"})

    def test_ttl(self):
        self.mem.add("k", "user", "hello")
        self.t += 101
        self.assertEqual(self.mem.history("k"), [])
        self.assertNotIn("k", self.mem._data)

    def test_lru_eviction(self):
        for key in "abcd":
            self.mem.add(key, "user", key)
        self.assertEqual(self.mem.history("a"), [])
        self.assertEqual(len(self.mem.history("d")), 1)

    def test_disabled(self):
        mem = ConversationMemory(0, 100)
        mem.add("k", "user", "x")
        self.assertFalse(mem.enabled)
        self.assertEqual(mem.history("k"), [])

    def test_clear_and_truncation(self):
        self.mem.add("k", "user", "x" * 5000)
        self.assertLessEqual(len(self.mem.history("k")[0]["content"]), 1200)
        self.assertTrue(self.mem.clear("k"))
        self.assertFalse(self.mem.clear("k"))


# --------------------------------------------------------------------------- utils
class UtilsTests(unittest.TestCase):
    def test_truncate(self):
        self.assertEqual(truncate("hello", 10), "hello")
        self.assertEqual(truncate("hello world", 6), "hello…")
        self.assertEqual(truncate("hello  world", 7), "hello…")  # no trailing space before the ellipsis
        self.assertEqual(truncate("abc", 0), "")
        self.assertEqual(truncate(None, 5), "")

    def test_extract_json(self):
        self.assertEqual(extract_json('{"a": 1}'), {"a": 1})
        self.assertEqual(extract_json('```json\n{"a": 2}\n```'), {"a": 2})
        self.assertEqual(extract_json('Sure! {"a": 3} hope it helps'), {"a": 3})
        self.assertEqual(extract_json('{"s": "a } brace", "n": {"x": [1, {"y": 3}]}}')["n"]["x"][1]["y"], 3)
        self.assertEqual(extract_json('{broken {"ok": true}'), {"ok": True})
        for bad in ("", None, "plain words", "{unterminated", "[1, 2]"):
            self.assertIsNone(extract_json(bad), bad)

    def test_strip_reasoning(self):
        self.assertEqual(strip_reasoning("<think>hmm</think>Hello"), "Hello")
        self.assertEqual(strip_reasoning("planning</think>Hello"), "Hello")
        self.assertEqual(strip_reasoning("<THINK>x</THINK> Hi"), "Hi")
        self.assertEqual(strip_reasoning(""), "")

    def test_neutralize_mentions(self):
        out = neutralize_mentions("@everyone @here <@&123> <@42>")
        self.assertNotIn("@everyone", out)
        self.assertNotIn("@here", out)
        self.assertNotIn("<@&123>", out)
        self.assertIn("(role)", out)
        self.assertIn("<@42>", out)  # user mentions are handled by AllowedMentions, not rewritten
        self.assertEqual(clean_model_text("<think>x</think>@everyone hi"), "@\u200beveryone hi")

    def test_strip_bot_mention(self):
        self.assertEqual(strip_bot_mention("<@123> hello", 123), "hello")
        self.assertEqual(strip_bot_mention("<@!123> <@456> hello"), "hello")
        self.assertEqual(strip_bot_mention("hello <@123> there", 123), "hello  there")
        self.assertEqual(strip_bot_mention(None), "")

    def test_as_str_and_list(self):
        self.assertEqual(as_str("  x "), "x")
        self.assertEqual(as_str(3), "3")
        self.assertEqual(as_str(True, "d"), "d")
        self.assertEqual(as_str(None, "d"), "d")
        self.assertEqual(as_str_list("one"), ["one"])
        self.assertEqual(as_str_list(["a", "", None, " b "]), ["a", "b"])
        self.assertEqual(as_str_list({"a": 1}), [])
        self.assertEqual(len(as_str_list(list("abcdefghijkl"), limit=3)), 3)
        self.assertEqual(len(as_str_list(["x" * 500], item_limit=50)[0]), 50)

    def test_format_duration(self):
        self.assertEqual(format_duration(0), "0s")
        self.assertEqual(format_duration(59), "59s")
        self.assertEqual(format_duration(61), "1m")
        self.assertEqual(format_duration(3700), "1h 1m")
        self.assertEqual(format_duration(90061), "1d 1h 1m")
        self.assertEqual(format_duration(-5), "0s")


# --------------------------------------------------------------------------- config
class ConfigTests(unittest.TestCase):
    def env(self, **values):
        clean = {k: v for k, v in os.environ.items()
                 if not k.startswith(("LLM_", "GEMINI_", "GROQ_", "NVIDIA_", "OPENROUTER_", "PROVIDER_"))}
        clean.update(values)
        return mock.patch.dict(os.environ, clean, clear=True)

    def test_no_providers_by_default(self):
        with self.env():
            self.assertEqual(config.build_providers(), ())

    def test_classic_llm_vars_for_gemini_get_vision(self):
        with self.env(LLM_API_KEY="k", LLM_BASE_URL="https://generativelanguage.googleapis.com/v1beta/openai/",
                      LLM_MODEL="gemini-x"):
            (p,) = config.build_providers()
        self.assertEqual((p.name, p.model, p.vision_model), ("gemini", "gemini-x", "gemini-x"))
        self.assertTrue(p.supports_vision)
        self.assertEqual(p.chat_url, "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
        self.assertTrue(p.models_url.endswith("/openai/models"))

    def test_other_hosts_have_no_vision_by_default(self):
        with self.env(LLM_API_KEY="k", LLM_BASE_URL="https://example.org/v1", LLM_MODEL="m"):
            (p,) = config.build_providers()
        self.assertEqual((p.name, p.vision_model), ("custom", ""))
        self.assertFalse(p.supports_vision)

    def test_fallbacks_in_order_and_models_required(self):
        with self.env(LLM_API_KEY="k1", LLM_BASE_URL="https://generativelanguage.googleapis.com/v1beta/openai/",
                      LLM_MODEL="g", GROQ_API_KEY="k2", NVIDIA_API_KEY="k3", OPENROUTER_API_KEY="k4",
                      OPENROUTER_MODEL="some/model"):
            names = [p.name for p in config.build_providers()]
        # NVIDIA has no default model, so without NVIDIA_MODEL it is skipped
        self.assertEqual(names, ["gemini", "groq", "openrouter"])

    def test_same_key_is_not_duplicated(self):
        with self.env(LLM_API_KEY="same", LLM_BASE_URL="https://generativelanguage.googleapis.com/v1beta/openai",
                      LLM_MODEL="g", GEMINI_API_KEY="same"):
            self.assertEqual(len(config.build_providers()), 1)

    def test_second_key_for_same_provider_is_renamed(self):
        with self.env(LLM_API_KEY="a", LLM_BASE_URL="https://generativelanguage.googleapis.com/v1beta/openai/",
                      LLM_MODEL="g", GEMINI_API_KEY="b"):
            self.assertEqual([p.name for p in config.build_providers()], ["gemini", "gemini-2"])

    def test_provider_order_override(self):
        with self.env(GEMINI_API_KEY="a", GROQ_API_KEY="b", PROVIDER_ORDER="groq, gemini"):
            self.assertEqual([p.name for p in config.build_providers()], ["groq", "gemini"])

    def test_provider_order_with_renamed_provider_and_unlisted(self):
        with self.env(LLM_API_KEY="a", LLM_BASE_URL="https://generativelanguage.googleapis.com/v1beta/openai/",
                      LLM_MODEL="g", GEMINI_API_KEY="b", GROQ_API_KEY="c", PROVIDER_ORDER="groq"):
            names = [p.name for p in config.build_providers()]
        self.assertEqual(names[0], "groq")
        self.assertEqual(set(names), {"groq", "gemini", "gemini-2"})

    def test_helpers(self):
        with self.env(X_INT="7", X_BAD="zz", X_BOOL="Yes", X_IDS="1, 2;x;3", X_WORDS="Violet،Vi , ", X_FLOAT="2.5"):
            self.assertEqual(config._int("X_INT", 1), 7)
            self.assertEqual(config._int("X_BAD", 4), 4)
            self.assertEqual(config._int("X_MISSING", 4), 4)
            self.assertEqual(config._int("X_INT", 1, minimum=10), 10)
            self.assertTrue(config._bool("X_BOOL", False))
            self.assertFalse(config._bool("X_BAD", True))
            self.assertTrue(config._bool("X_MISSING", True))
            self.assertEqual(config._ids("X_IDS"), frozenset({1, 2, 3}))
            self.assertEqual(config._words("X_WORDS", "d"), ("Violet", "Vi"))
            self.assertEqual(config._words("X_MISSING", "A, B"), ("A", "B"))
            self.assertEqual(config._float("X_FLOAT", 0.0), 2.5)

    def test_provider_name_for(self):
        self.assertEqual(config.provider_name_for("https://api.groq.com/openai/v1"), "groq")
        self.assertEqual(config.provider_name_for("https://integrate.api.nvidia.com/v1"), "nvidia")
        self.assertEqual(config.provider_name_for("https://openrouter.ai/api/v1"), "openrouter")
        self.assertEqual(config.provider_name_for("not a url"), "custom")

    def test_load_settings_validation(self):
        with self.env(DISCORD_TOKEN=""):
            with self.assertRaises(SystemExit):
                config.load_settings()
        with self.env(DISCORD_TOKEN="only.two"):
            with self.assertRaises(SystemExit):
                config.load_settings()

    def test_load_settings_defaults_and_parsing(self):
        token = "A" * 24 + "." + "B" * 6 + "." + "C" * 27
        with self.env(DISCORD_TOKEN=f'"{token}"', GUILD_ID="123", SYNC_COMMANDS="bogus", MOD_LOG_CHANNEL_ID="55",
                      ENABLE_MESSAGE_CONTENT="true", ALLOWED_CHANNEL_IDS="1,2"):
            s = config.load_settings()
        self.assertEqual(s.discord_token, token)  # quotes stripped
        self.assertEqual((s.guild_id, s.mod_log_channel_id), (123, 55))
        self.assertEqual(s.sync_mode, "auto")  # invalid value falls back
        self.assertTrue(s.enable_message_content)
        self.assertEqual(s.allowed_channel_ids, frozenset({1, 2}))
        self.assertEqual(s.name_aliases, ("Violet", "فيوليت"))
        self.assertEqual((s.followup_seconds, s.letters_per_day, s.letter_retention_days), (150, 5, 30))
        self.assertFalse(s.llm_configured)


if __name__ == "__main__":
    unittest.main()
