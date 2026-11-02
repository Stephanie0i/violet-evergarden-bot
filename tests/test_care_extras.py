"""Spam & raid shield, backups, birthdays, polls & giveaways, usage counters, setup doctor."""
from __future__ import annotations

import random
import tempfile
import unittest
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from tests import helpers  # noqa: F401
from violet.evergarden import doctor
from violet.evergarden.backup import list_backups, make_backup
from violet.evergarden.birthdays import BirthdayStore, celebration_date, next_celebration, valid_day_month
from violet.evergarden.engage import GiveawayStore, PollStore, bar, pick_winners, split_options
from violet.evergarden.verification import account_note, decision_text
from violet.evergarden.shield import JoinTracker, SpamShield
from violet.evergarden.usage import KEEP_DAYS, UsageStats
from violet.store import JsonStore


def store(tmp: str, name: str) -> JsonStore:
    return JsonStore(name, dict, directory=Path(tmp))


class Shield(unittest.TestCase):
    def shield(self, **kw):
        return SpamShield(**{"max_messages": 6, "window": 8, "duplicate_limit": 4, "mass_mentions": 6, **kw})

    def test_normal_chat_is_never_flagged(self):
        s = self.shield()
        for i in range(40):  # one message every 3 seconds, all different
            self.assertIsNone(s.check(1, f"message number {i}", now=i * 3.0))

    def test_flood(self):
        s = self.shield()
        results = [s.check(1, f"different text {i}", now=i * 0.5) for i in range(8)]
        self.assertTrue(all(r is None for r in results[:6]))  # six in 8 seconds is allowed
        self.assertEqual(results[6].kind, "flood")  # the seventh is not

    def test_duplicates_before_flood(self):
        s = self.shield(max_messages=20)
        out = [s.check(1, "buy cheap stuff now!!", now=i * 1.0) for i in range(4)]
        self.assertEqual([o and o.kind for o in out], [None, None, None, "duplicate"])

    def test_duplicates_ignore_case_and_spacing(self):
        s = self.shield(max_messages=20)
        out = [s.check(1, t, now=i) for i, t in enumerate(["Free  Gift here", "free gift   HERE", " free gift here", "FREE GIFT HERE"])]
        self.assertEqual(out[-1].kind, "duplicate")

    def test_short_repeats_are_fine(self):
        s = self.shield(max_messages=20)
        for i in range(10):
            self.assertIsNone(s.check(1, "lol", now=i * 0.5))

    def test_mass_mentions(self):
        s = self.shield()
        self.assertIsNone(s.check(1, "hi all", 5, now=0))
        self.assertEqual(s.check(1, "hi all", 6, now=1).kind, "mentions")

    def test_after_a_verdict_the_same_burst_is_not_punished_again(self):
        s = self.shield()
        verdicts = [s.check(1, f"spam {i}", now=i * 0.2) for i in range(20)]
        self.assertEqual(sum(v is not None for v in verdicts), 1)
        self.assertIsNotNone(s.check(1, "x", 100, now=30))  # much later, rules apply again

    def test_users_are_independent(self):
        s = self.shield()
        for i in range(7):
            s.check(1, f"a{i}", now=i * 0.1)
        self.assertIsNone(s.check(2, "hello", now=1))

    def test_memory_stays_bounded(self):
        s = self.shield(max_users=100)
        for uid in range(5000):
            s.check(uid, "hello there", now=uid * 0.01)
        self.assertLess(len(s._seen), 400)


class Raids(unittest.TestCase):
    def tracker(self, **kw):
        return JoinTracker(**{"limit": 6, "window": 30, "new_account_days": 7, "mode_seconds": 600, **kw})

    def test_alert_on_the_sixth_join(self):
        t = self.tracker()
        for i in range(5):
            self.assertIsNone(t.record(i, 1.0, now=i))
        alert = t.record(99, 1.0, now=6)
        self.assertEqual((alert.joins, alert.new_accounts), (6, 6))
        self.assertIn(99, alert.user_ids)
        self.assertTrue(t.in_raid_mode(now=7))

    def test_only_one_alert_per_raid_then_it_calms_down(self):
        t = self.tracker()
        alerts = [t.record(i, 1.0, now=i * 0.5) for i in range(40)]
        self.assertEqual(sum(a is not None for a in alerts), 1)
        self.assertTrue(t.in_raid_mode(now=20))
        self.assertFalse(t.in_raid_mode(now=700))
        for i in range(6):  # a second wave after the mode ended alerts again
            last = t.record(1000 + i, 1.0, now=800 + i)
        self.assertIsNotNone(last)

    def test_slow_trickle_is_not_a_raid(self):
        t = self.tracker()
        for i in range(50):
            self.assertIsNone(t.record(i, 1.0, now=i * 10.0))

    def test_old_accounts_are_not_counted_as_new(self):
        t = self.tracker()
        for i in range(5):
            t.record(i, 400.0, now=i)
        alert = t.record(5, 2.0, now=5)
        self.assertEqual((alert.joins, alert.new_accounts), (6, 1))


class Backups(unittest.TestCase):
    def test_zip_holds_every_json_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "letters.json").write_text('{"a": 1}')
            (d / "theme.json").write_text("{}")
            (d / "notes.txt").write_text("not data")
            out = make_backup(d, now=datetime(2026, 11, 1, 9, 30, tzinfo=timezone.utc))
            self.assertEqual(out.name, "backup-20261101-093000.zip")
            with zipfile.ZipFile(out) as z:
                self.assertEqual(sorted(z.namelist()), ["letters.json", "theme.json"])
                self.assertEqual(z.read("letters.json"), b'{"a": 1}')

    def test_nothing_to_back_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(make_backup(Path(tmp)))
            self.assertEqual(list_backups(Path(tmp)), [])

    def test_only_the_newest_are_kept_and_backups_are_not_nested(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "a.json").write_text("{}")
            for hour in range(5):
                make_backup(d, keep=3, now=datetime(2026, 11, 1, hour, 0, tzinfo=timezone.utc))
            names = [p.name for p in list_backups(d)]
            self.assertEqual(names, ["backup-20261101-040000.zip", "backup-20261101-030000.zip", "backup-20261101-020000.zip"])
            with zipfile.ZipFile(list_backups(d)[0]) as z:
                self.assertEqual(z.namelist(), ["a.json"])  # earlier zips are not inside the new one

    def test_no_half_written_file_is_left_behind(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "a.json").write_text("{}")
            make_backup(d)
            self.assertEqual([p.name for p in (d / "backups").iterdir() if p.suffix == ".part"], [])


class Birthdays(unittest.TestCase):
    def test_valid_dates(self):
        self.assertTrue(valid_day_month(29, 2) and valid_day_month(31, 12) and valid_day_month(1, 1))
        for bad in ((30, 2), (31, 4), (0, 5), (5, 0), (5, 13), (32, 1)):
            self.assertFalse(valid_day_month(*bad), bad)

    def test_leap_day(self):
        self.assertEqual(celebration_date(29, 2, 2028), date(2028, 2, 29))
        self.assertEqual(celebration_date(29, 2, 2027), date(2027, 2, 28))

    def test_next_celebration_rolls_over(self):
        self.assertEqual(next_celebration(5, 11, date(2026, 11, 1)), date(2026, 11, 5))
        self.assertEqual(next_celebration(1, 11, date(2026, 11, 1)), date(2026, 11, 1))  # today counts
        self.assertEqual(next_celebration(31, 10, date(2026, 11, 1)), date(2027, 10, 31))

    def test_store_roundtrip_and_queries(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = BirthdayStore(store(tmp, "birthdays.json"))
            self.assertTrue(b.set(1, 1, 11) and b.set(2, 15, 11) and b.set(3, 1, 11) and b.set(4, 29, 2))
            self.assertFalse(b.set(5, 31, 4))  # invalid: nothing stored
            self.assertIsNone(b.get(5))
            again = BirthdayStore(store(tmp, "birthdays.json"))
            self.assertEqual(again.get(2), (15, 11))
            self.assertEqual(again.due_on(date(2026, 11, 1)), [1, 3])
            self.assertEqual(again.due_on(date(2027, 2, 28)), [4])  # leap-day member on the 28th in a common year
            self.assertEqual([uid for _, uid in again.upcoming(date(2026, 11, 2), 3)], [2, 4, 1])
            self.assertTrue(again.remove(2) and not again.remove(2))
            self.assertEqual(len(again), 3)

    def test_posted_marker_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = BirthdayStore(store(tmp, "birthdays.json"))
            b.set(1, 1, 11)
            b.mark_posted(date(2026, 11, 1))
            self.assertEqual(BirthdayStore(store(tmp, "birthdays.json")).last_posted, "2026-11-01")

    def test_garbage_in_the_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "birthdays.json").write_text('{"people": {"1": {"d": 31, "m": 2}, "2": "x", "3": {"d": 5, "m": 6}}}')
            b = BirthdayStore(store(tmp, "birthdays.json"))
            self.assertEqual((len(b), b.get(3)), (1, (5, 6)))


class PollsAndGiveaways(unittest.TestCase):
    def test_bar(self):
        self.assertEqual(bar(0, 0), "░" * 10)
        self.assertEqual(bar(5, 10), "█████░░░░░")
        self.assertEqual(bar(10, 10), "█" * 10)

    def test_split_options(self):
        self.assertEqual(split_options("Pizza; Burgers ;pizza;; Sushi"), ["Pizza", "Burgers", "Sushi"])
        self.assertEqual(split_options("a|b\nc"), ["a", "b", "c"])
        self.assertEqual(len(split_options("x" * 200)[0]), 80)
        self.assertEqual(split_options("  ;; "), [])

    def test_pick_winners(self):
        rng = random.Random(7)
        w = pick_winners([1, 2, 3, 4, 5, 5, 5], 3, rng)
        self.assertEqual((len(w), len(set(w))), (3, 3))
        self.assertEqual(sorted(pick_winners([1, 2, 3], 5, rng)), [1, 2, 3])  # fewer entries than winners: everybody
        self.assertEqual(pick_winners([1, 2, 3], 2, rng, exclude=(1, 2)), [3])
        self.assertEqual(pick_winners([], 2, rng), [])
        self.assertEqual(pick_winners([1], 0, rng), [])

    def test_poll_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            ps = PollStore(store(tmp, "polls.json"))
            with self.assertRaises(ValueError):
                ps.create("q?", ["only one"], channel_id=1, author_id=2, ends_at=100)
            with self.assertRaises(ValueError):
                ps.create("q?", list("abcdef"), channel_id=1, author_id=2, ends_at=100)
            poll = ps.create("Pizza or burgers?", ["Pizza", "Burgers"], channel_id=1, author_id=2, ends_at=100)
            pid = poll["id"]
            self.assertEqual(ps.vote(pid, 10, 0), "voted")
            self.assertEqual(ps.vote(pid, 10, 0), "same")
            self.assertEqual(ps.vote(pid, 10, 1), "changed")  # one vote each: switching moves it
            self.assertEqual(ps.vote(pid, 11, 1), "voted")
            self.assertEqual(ps.tally(pid), [0, 2])
            self.assertEqual(ps.vote(pid, 12, 9), "missing")
            self.assertEqual(ps.vote("nope", 12, 0), "missing")
            self.assertEqual([p["id"] for p in ps.due(now=99)], [])
            self.assertEqual([p["id"] for p in ps.due(now=101)], [pid])
            self.assertTrue(ps.close(pid))
            self.assertFalse(ps.close(pid))
            self.assertEqual(ps.vote(pid, 13, 0), "closed")
            self.assertEqual(ps.due(now=500), [])  # closed polls are never "due" again
            self.assertEqual(PollStore(store(tmp, "polls.json")).tally(pid), [0, 2])  # survives a restart

    def test_old_finished_polls_are_pruned(self):
        with tempfile.TemporaryDirectory() as tmp:
            ps = PollStore(store(tmp, "polls.json"))
            a = ps.create("a?", ["x", "y"], channel_id=1, author_id=2, ends_at=10)["id"]
            b = ps.create("b?", ["x", "y"], channel_id=1, author_id=2, ends_at=10)["id"]
            ps.close(a)
            self.assertEqual(ps.prune(now=10 + 15 * 86400), 1)
            self.assertIsNone(ps.get(a))
            self.assertIsNotNone(ps.get(b))  # still open: never pruned

    def test_giveaway_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            gs = GiveawayStore(store(tmp, "giveaways.json"))
            gv = gs.create("Nitro", 2, channel_id=1, author_id=9, ends_at=100)
            gid = gv["id"]
            self.assertEqual(gs.enter(gid, 1), "entered")
            self.assertEqual(gs.enter(gid, 1), "already")
            for uid in (2, 3, 4):
                gs.enter(gid, uid)
            self.assertTrue(gs.leave(gid, 4) and not gs.leave(gid, 4))
            self.assertEqual(gs.reroll(gid), [])  # cannot reroll before it ended
            winners = gs.end(gid, random.Random(3))
            self.assertEqual((len(winners), len(set(winners))), (2, 2))
            self.assertTrue(set(winners) <= {1, 2, 3})
            self.assertEqual(gs.end(gid), winners)  # ending twice never redraws
            self.assertEqual(gs.enter(gid, 50), "closed")
            fresh = gs.reroll(gid, 1, random.Random(4))
            self.assertEqual(len(fresh), 1)
            self.assertNotIn(fresh[0], winners)
            self.assertEqual(gs.reroll(gid, 5), [])  # everybody who could win already has
            self.assertEqual(GiveawayStore(store(tmp, "giveaways.json")).get(gid)["won"], winners + fresh)

    def test_giveaway_with_no_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            gs = GiveawayStore(store(tmp, "giveaways.json"))
            gid = gs.create("Prize", 1, channel_id=1, author_id=9, ends_at=1)["id"]
            self.assertEqual(gs.end(gid), [])

    def test_winner_count_is_clamped(self):
        with tempfile.TemporaryDirectory() as tmp:
            gs = GiveawayStore(store(tmp, "giveaways.json"))
            self.assertEqual(gs.create("p", 99, channel_id=1, author_id=1, ends_at=1)["winners"], 10)
            self.assertEqual(gs.create("p", 0, channel_id=1, author_id=1, ends_at=1)["winners"], 1)


class Usage(unittest.TestCase):
    NOW = 1_800_000_000.0  # fixed clock

    def test_counts_top_and_quiet(self):
        with tempfile.TemporaryDirectory() as tmp:
            u = UsageStats(store(tmp, "usage.json"))
            for _ in range(5):
                u.record("letter", now=self.NOW)
            u.record("remind add", now=self.NOW)
            u.record("memory", now=self.NOW - 40 * 86400)  # used, but long ago
            self.assertEqual(u.top(30, now=self.NOW), [("letter", 5), ("remind add", 1)])
            self.assertEqual(u.count("memory", 30, now=self.NOW), 0)
            self.assertEqual(u.count("memory", 60, now=self.NOW), 1)
            self.assertEqual(u.quiet(["letter", "memory", "gamenight", "notebook"], 30, now=self.NOW), ["gamenight", "memory", "notebook"])
            self.assertEqual(u.total("letter"), 5)
            self.assertEqual(UsageStats(store(tmp, "usage.json")).total("letter"), 5)  # persisted

    def test_old_days_are_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            u = UsageStats(store(tmp, "usage.json"))
            for d in range(KEEP_DAYS + 20):
                u.record("x", now=self.NOW - d * 86400)
            self.assertLessEqual(len(u._db["x"]["days"]), KEEP_DAYS)
            self.assertEqual(u.total("x"), KEEP_DAYS + 20)  # the lifetime total is never lost


class Cards(unittest.TestCase):
    NOW = 1_800_000_000.0

    def test_new_accounts_are_flagged_old_ones_are_not(self):
        self.assertEqual(account_note(self.NOW - 3600, self.NOW), "🆕 **created today**")
        self.assertEqual(account_note(self.NOW - 3 * 86400 - 5, self.NOW), "🆕 **only 3 days old**")
        self.assertEqual(account_note(self.NOW - 1.5 * 86400, self.NOW), "🆕 **only 1 day old**")
        self.assertEqual(account_note(self.NOW - 7 * 86400, self.NOW), "")
        self.assertEqual(account_note(self.NOW - 900 * 86400, self.NOW), "")

    def test_decision_line(self):
        approved = decision_text(True, 42, 125, now=self.NOW)
        self.assertEqual(approved, f"✅ **Approved** by <@42> · <t:{int(self.NOW)}:R> · answered in 2m")
        rejected = decision_text(False, 7, 3 * 3600 + 60, now=self.NOW)
        self.assertIn("🚫 **Rejected** by <@7>", rejected)
        self.assertIn("answered in 3h 1m", rejected)

    def test_no_wait_time_when_unknown_or_instant(self):
        for seconds in (None, 0, 0.4):
            self.assertNotIn("answered in", decision_text(True, 1, seconds, now=self.NOW))


class Doctor(unittest.TestCase):
    def perms(self, **kw):
        return SimpleNamespace(**{"view_channel": True, "send_messages": True, "embed_links": True, **kw})

    def test_channel(self):
        c = doctor.check_channel("Welcome", None, None, None)
        self.assertEqual(c.status, doctor.OFF)
        self.assertEqual(doctor.check_channel("Welcome", 5, None, None).status, doctor.FAIL)
        bad = doctor.check_channel("Welcome", 5, object(), self.perms(send_messages=False, embed_links=False))
        self.assertEqual(bad.status, doctor.FAIL)
        self.assertIn("send messages", bad.text)
        self.assertIn("embed links", bad.text)
        self.assertEqual(doctor.check_channel("Welcome", 5, object(), self.perms()).status, doctor.OK)

    def test_role(self):
        role = SimpleNamespace(position=3, managed=False)
        self.assertEqual(doctor.check_role("Verified", None, None, 10, can_manage_roles=True).status, doctor.OFF)
        self.assertEqual(doctor.check_role("Verified", 7, None, 10, can_manage_roles=True).status, doctor.FAIL)
        self.assertEqual(doctor.check_role("Verified", 7, role, 10, can_manage_roles=True).status, doctor.OK)
        self.assertEqual(doctor.check_role("Verified", 7, role, 10, can_manage_roles=False).status, doctor.FAIL)
        above = doctor.check_role("Verified", 7, SimpleNamespace(position=10, managed=False), 10, can_manage_roles=True)
        self.assertEqual(above.status, doctor.FAIL)
        self.assertIn("above or equal to my highest role", above.text)  # the #1 first-run mistake gets a clear message
        self.assertEqual(doctor.check_role("Verified", 7, SimpleNamespace(position=1, managed=True), 10, can_manage_roles=True).status, doctor.FAIL)

    def test_permissions(self):
        wanted = {"kick_members": "kick", "ban_members": "ban"}
        ok = doctor.check_permissions(SimpleNamespace(kick_members=True, ban_members=True), wanted)
        self.assertEqual([c.status for c in ok], [doctor.OK])
        missing = doctor.check_permissions(SimpleNamespace(kick_members=True, ban_members=False), wanted)
        self.assertEqual([(c.status, "ban members" in c.text) for c in missing], [(doctor.WARN, True)])

    def test_summary(self):
        C = doctor.Check
        self.assertEqual(doctor.summary([C("a", doctor.OK, ""), C("b", doctor.OFF, "")])[0], "success")
        self.assertEqual(doctor.summary([C("a", doctor.WARN, "")])[0], "warning")
        kind, text = doctor.summary([C("a", doctor.FAIL, ""), C("b", doctor.FAIL, ""), C("c", doctor.WARN, "")])
        self.assertEqual(kind, "danger")
        self.assertIn("2 problem(s)", text)

    def test_line_has_icon_and_area(self):
        self.assertTrue(doctor.Check("Voice", doctor.FAIL, "broken").line.startswith("❌ **Voice**"))


if __name__ == "__main__":
    unittest.main()
