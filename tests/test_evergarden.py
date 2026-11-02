"""Server-care logic: durations, auto-moderation, moderation safety rules, warnings, roles, theme, welcome, voice keeper."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helpers import make_settings  # noqa: F401  (also sets DISCORD_TOKEN for imports)
from violet.config import ServerSettings
from violet.evergarden import automod
from violet.config import parse_escalation
from violet.evergarden.moderation import WarningStore, bot_limit_error, escalation_for, guard_error
from violet.evergarden.roles import PENDING_TTL_SECONDS, RoleRequests, role_problem
from violet.evergarden.theme import ThemeStore, is_hex_color, is_http_url, is_valid_emoji, normalize_hex
from violet.evergarden.ui import fill, format_span, parse_duration, stamp
from violet.evergarden.voice import MAX_RETRY, VoiceKeeper
from violet.evergarden.welcome import build_welcome_embed, welcome_voice_channel
from violet.store import JsonStore


def store(tmp: str, name: str, default=dict) -> JsonStore:
    return JsonStore(name, default, directory=Path(tmp))


class UiHelpers(unittest.TestCase):
    def test_parse_duration(self):
        self.assertEqual(parse_duration("10m"), 600)
        self.assertEqual(parse_duration(" 2H "), 7200)
        self.assertEqual(parse_duration("1w"), 604800)
        self.assertEqual(parse_duration("2 days 3 hours"), 2 * 86400 + 3 * 3600)  # the friendly forms work too
        for bad in ("", "10", "m", "-5m", "soon", "10 parsecs"):
            self.assertIsNone(parse_duration(bad), bad)

    def test_format_span(self):
        self.assertEqual(format_span(0), "0s")
        self.assertEqual(format_span(45), "45s")
        self.assertEqual(format_span(3600 + 300), "1h 5m")
        self.assertEqual(format_span(90000), "1d 1h")

    def test_fill_leaves_unknown_placeholders(self):
        self.assertEqual(fill("Hi {user} in {server} {nope}", {"user": "A", "server": "B"}), "Hi A in B {nope}")

    def test_stamp(self):
        self.assertEqual(stamp(1700000000), "<t:1700000000:R>")
        self.assertEqual(stamp(1700000000.9, "F"), "<t:1700000000:F>")


class AutoMod(unittest.TestCase):
    KW = ("free nitro", "t.me/")

    def test_invites(self):
        for text in ("join discord.gg/abc123", "https://discord.com/invite/xyz", "DISCORD.GG/Abc", "discordapp.com/invite/q", "see discord.io/foo"):
            v = automod.check_message(text, anti_invite=True, keywords=())
            self.assertIsNotNone(v, text)
            self.assertEqual(v.kind, "invite")

    def test_invite_off_and_clean_text(self):
        self.assertIsNone(automod.check_message("join discord.gg/abc", anti_invite=False, keywords=()))
        self.assertIsNone(automod.check_message("I love discord, it is nice", anti_invite=True, keywords=self.KW))
        self.assertIsNone(automod.check_message("discord.gg/", anti_invite=True, keywords=()))  # nothing after the slash
        self.assertIsNone(automod.check_message("", anti_invite=True, keywords=self.KW))

    def test_keywords_case_insensitive(self):
        v = automod.check_message("Get FREE Nitro here", anti_invite=True, keywords=self.KW)
        self.assertEqual((v.kind, v.hit), ("keyword", "free nitro"))

    def test_invite_wins_over_keyword(self):
        v = automod.check_message("free nitro discord.gg/x", anti_invite=True, keywords=self.KW)
        self.assertEqual(v.kind, "invite")

    def test_blank_keywords_ignored(self):
        self.assertIsNone(automod.check_message("hello", anti_invite=False, keywords=("", "  ")))


class ModerationRules(unittest.TestCase):
    base = dict(owner_id=1, moderator_id=10, moderator_top=5, target_id=20, target_top=3, bot_id=99, needs_member=True)

    def g(self, **kw):
        return guard_error(**{**self.base, **kw})

    def test_allowed(self):
        self.assertIsNone(self.g())

    def test_self_bot_owner(self):
        self.assertIn("yourself", self.g(target_id=10))
        self.assertIn("myself", self.g(target_id=99))
        self.assertIn("owner", self.g(target_id=1))

    def test_hierarchy(self):
        self.assertIn("higher", self.g(target_top=5))  # equal is not enough
        self.assertIn("higher", self.g(target_top=9))

    def test_owner_may_act_on_anyone_below(self):
        self.assertIsNone(self.g(moderator_id=1, moderator_top=1, target_top=50))

    def test_not_in_server(self):
        self.assertIn("not in the server", self.g(target_top=None))
        self.assertIsNone(self.g(target_top=None, needs_member=False))  # warn / ban may target outsiders

    def test_bot_limits(self):
        ok = dict(bot_has_permission=True, bot_top=9, target_top=3, target_is_owner=False)
        self.assertIsNone(bot_limit_error("kick", **ok))
        self.assertIn("Kick Members", bot_limit_error("kick", **{**ok, "bot_has_permission": False}))
        self.assertIn("ban", bot_limit_error("ban", **{**ok, "bot_top": 3}))
        self.assertIn("time out", bot_limit_error("timeout", **{**ok, "target_is_owner": True}))
        self.assertIsNone(bot_limit_error("ban", **{**ok, "target_top": None}))  # outsider: nothing to compare


class Escalation(unittest.TestCase):
    RULES = ((3, 3600), (5, 86400))

    def test_fires_exactly_when_the_step_is_reached(self):
        self.assertEqual([escalation_for(n, self.RULES) for n in range(1, 7)], [None, None, 3600, None, 86400, None])

    def test_no_rules_no_escalation(self):
        self.assertIsNone(escalation_for(3, ()))

    def test_parse(self):
        d = ((3, 3600), (5, 86400))
        self.assertEqual(parse_escalation("", d), d)  # nothing set = defaults
        self.assertEqual(parse_escalation("2:30m, 4:2h", d), ((2, 1800), (4, 7200)))
        self.assertEqual(parse_escalation("off", d), ())
        self.assertEqual(parse_escalation("x:1h, 3:soon, 0:1h, 2:10m", d), ((2, 600),))  # bad pieces are skipped
        self.assertEqual(parse_escalation("1:99w", d), ((1, 28 * 86400),))  # capped at Discord's 28-day limit


class Warnings(unittest.TestCase):
    def test_add_list_clear_and_persist(self):
        with tempfile.TemporaryDirectory() as tmp:
            w = WarningStore(store(tmp, "warnings.json"))
            self.assertEqual(w.add(5, "spam", 1, "mod#1", now_ms=1000), 1)
            self.assertEqual(w.add(5, "again", 2, "mod#2", now_ms=2000), 2)
            self.assertEqual([e["reason"] for e in WarningStore(store(tmp, "warnings.json")).list(5)], ["spam", "again"])  # survives a restart
            entry = w.list(5)[0]
            self.assertEqual(set(entry), {"id", "reason", "moderatorId", "moderatorTag", "at"})  # Evergarden's format
            self.assertEqual(w.clear(5), 2)
            self.assertEqual(w.list(5), [])
            self.assertEqual(w.clear(5), 0)

    def test_list_is_a_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            w = WarningStore(store(tmp, "warnings.json"))
            w.add(1, "x", 2, "m")
            w.list(1).clear()
            self.assertEqual(len(w.list(1)), 1)


def fake_role(rid, *, position=1, managed=False, **perms):
    return SimpleNamespace(id=rid, position=position, managed=managed, permissions=SimpleNamespace(**perms))


class Roles(unittest.TestCase):
    KW = dict(guild_id=1, protected_ids={7, 8}, bot_top=10)

    def test_ok_role(self):
        self.assertIsNone(role_problem(fake_role(100, position=3), **self.KW))

    def test_each_problem(self):
        self.assertIn("@everyone", role_problem(fake_role(1), **self.KW))
        self.assertIn("integration", role_problem(fake_role(100, managed=True), **self.KW))
        self.assertIn("verification", role_problem(fake_role(7), **self.KW))
        self.assertIn("above", role_problem(fake_role(100, position=10), **self.KW))
        self.assertIn("above", role_problem(fake_role(100, position=11), **self.KW))

    def test_dangerous_permissions(self):
        for perm in ("administrator", "manage_roles", "kick_members", "ban_members", "moderate_members", "mention_everyone", "manage_messages"):
            self.assertIn("permissions", role_problem(fake_role(100, **{perm: True}), **self.KW), perm)
        self.assertIsNone(role_problem(fake_role(100, send_messages=True), **self.KW))

    def test_loads_a_roles_file_in_the_legacy_format(self):
        legacy = {"roleIds": ["111111111111111111"], "reviewChannelId": "222222222222222222",
                  "portal": {"channelId": "333333333333333333", "messageId": "444444444444444444"}, "pending": {}}
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "roles.json").write_text(json.dumps(legacy))
            r = RoleRequests(store=store(tmp, "roles.json"))
            self.assertEqual(r.role_ids, [111111111111111111])
            self.assertEqual(r.review_channel_id, 222222222222222222)
            self.assertEqual(r.portal, (333333333333333333, 444444444444444444))

    def test_review_channel_fallback_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = RoleRequests(555, store=store(tmp, "roles.json"))
            self.assertEqual(r.review_channel_id, 555)
            r.set_review_channel(777)
            r.set_role_ids([1, 2])
            r.set_portal(3, 4)
            again = RoleRequests(555, store=store(tmp, "roles.json"))
            self.assertEqual((again.review_channel_id, again.role_ids, again.portal), (777, [1, 2], (3, 4)))

    def test_single_requestable_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = RoleRequests(store=store(tmp, "roles.json"))
            self.assertIsNone(r.role_id)
            r.set_role(42)
            self.assertEqual((r.role_id, r.role_ids), (42, [42]))
            r.set_role(43)  # choosing another REPLACES, never adds
            self.assertEqual(RoleRequests(store=store(tmp, "roles.json")).role_ids, [43])
            r.set_role(None)
            self.assertEqual(r.role_ids, [])

    def test_older_file_with_several_roles_uses_the_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "roles.json").write_text(json.dumps({"roleIds": ["7", "8", "9"]}))
            self.assertEqual(RoleRequests(store=store(tmp, "roles.json")).role_id, 7)

    def test_pending_expires_after_72h(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = RoleRequests(store=store(tmp, "roles.json"))
            self.assertFalse(r.has_pending(1, 2, now=0))
            r.mark_pending(1, 2, now=1000)
            self.assertTrue(r.has_pending(1, 2, now=1000 + PENDING_TTL_SECONDS))
            self.assertFalse(r.has_pending(1, 2, now=1000 + PENDING_TTL_SECONDS + 1))
            r.mark_pending(1, 2, now=5000)
            r.clear_pending(1, 2)
            self.assertFalse(r.has_pending(1, 2, now=5001))

    def test_corrupt_file_is_tolerated(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "roles.json").write_text('{"roleIds": "oops", "pending": 5, "portal": {"channelId": "1"}}')
            r = RoleRequests(store=store(tmp, "roles.json"))
            self.assertEqual((r.role_ids, r.portal), ([], None))


class Theme(unittest.TestCase):
    def make(self, tmp, saved=None, **server):
        if saved is not None:
            (Path(tmp) / "theme.json").write_text(json.dumps(saved), encoding="utf-8")
        return ThemeStore(ServerSettings(**server), default_status_minutes=5, store=store(tmp, "theme.json"))

    def test_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = self.make(tmp).current
            self.assertEqual((t.brand_name, t.status_interval_min), ("Violet Evergarden", 5))
            self.assertEqual(t.colors["primary"], "#9B7EDE")
            self.assertEqual(t.footer_line, "Violet Evergarden • Auto Memory Doll Service")

    def test_reads_a_theme_file_in_the_legacy_format(self):
        legacy = {"brandName": "My Bot", "footerText": "Made with care",
                  "welcome": {"title": "Welcome!", "description": "We are thrilled.", "gifUrl": "https://x/y.gif"},
                  "colors": {}, "verification": {}, "bannerUrl": "", "logoUrl": "",
                  "statuses": ["a", "b {members}"], "statusIntervalMin": 60}
        with tempfile.TemporaryDirectory() as tmp:
            t = self.make(tmp, legacy).current
            self.assertEqual((t.brand_name, t.footer_text, t.status_interval_min), ("My Bot", "Made with care", 60))
            self.assertEqual((t.welcome_title, t.welcome_gif_url), ("Welcome!", "https://x/y.gif"))
            self.assertEqual(t.statuses, ("a", "b {members}"))
            self.assertEqual(t.verification_title, ServerSettings().verification_portal_title)  # empty group -> env default

    def test_bad_values_are_ignored(self):
        bad = {"colors": {"primary": "nope", "danger": "#FF0000", "bogus": "#000000"}, "statuses": [], "statusIntervalMin": 0}
        with tempfile.TemporaryDirectory() as tmp:
            t = self.make(tmp, bad).current
            self.assertEqual(t.colors["primary"], "#9B7EDE")
            self.assertEqual(t.colors["danger"], "#ff0000")
            self.assertNotIn("bogus", t.colors)
            self.assertTrue(t.statuses)
            self.assertEqual(t.status_interval_min, 5)

    def test_update_persists_and_merges_groups(self):
        with tempfile.TemporaryDirectory() as tmp:
            ts = self.make(tmp)
            ts.update({"brandName": "Doll", "colors": {"primary": "#112233"}})
            ts.update({"colors": {"success": "#445566"}, "welcome": {"title": "Hi"}})
            again = self.make(tmp).current
            self.assertEqual(again.brand_name, "Doll")
            self.assertEqual((again.colors["primary"], again.colors["success"]), ("#112233", "#445566"))
            self.assertEqual(again.welcome_title, "Hi")
            self.assertEqual(ts.color("primary"), 0x112233)

    def test_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            ts = self.make(tmp)
            ts.update({"brandName": "Doll"})
            ts.reset()
            self.assertEqual(ts.current.brand_name, "Violet Evergarden")
            self.assertEqual(self.make(tmp).current.brand_name, "Violet Evergarden")

    def test_embed_uses_theme_color_and_footer(self):
        with tempfile.TemporaryDirectory() as tmp:
            e = self.make(tmp).embed("danger", title="T", description="D")
            self.assertEqual((e.title, e.description, e.color), ("T", "D", int("D96C7B", 16)))
            self.assertEqual(e.footer.text, "Violet Evergarden • Auto Memory Doll Service")

    def test_validators(self):
        self.assertTrue(is_hex_color("#9B7EDE") and is_hex_color("9b7ede"))
        self.assertFalse(is_hex_color("#9B7ED") or is_hex_color("purple"))
        self.assertEqual(normalize_hex(" #ABCDEF "), "#abcdef")
        self.assertTrue(is_http_url("https://a.b/c.png") and is_http_url("http://x.y"))
        self.assertFalse(is_http_url("ftp://x.y") or is_http_url("not a url") or is_http_url("javascript:alert(1)"))
        self.assertTrue(is_valid_emoji("✉️") and is_valid_emoji("🌸") and is_valid_emoji("<:wave:123456789012345678>"))
        self.assertFalse(is_valid_emoji("abc") or is_valid_emoji("") or is_valid_emoji("a b"))


class Welcome(unittest.TestCase):
    def build(self, **server):
        with tempfile.TemporaryDirectory() as tmp:
            s = ServerSettings(**server)
            theme = ThemeStore(s, store=store(tmp, "theme.json"))
            return build_welcome_embed(theme, s, mention="<@5>", display_name="Rin", avatar_url="http://a/b.png", guild_name="Garden", member_count=42)

    def test_fills_placeholders(self):
        e = self.build(verification_channel_id=77)
        self.assertIn("Welcome to Garden, <@5>.", e.description)
        self.assertIn("<#77>", e.description)
        self.assertEqual(e.footer.text, "Violet Evergarden • Guest #42")

    def test_greeting_added_when_template_has_no_user_placeholder(self):
        e = self.build(welcome_description="We are glad you are here.")
        self.assertTrue(e.description.startswith("Hey <@5>, we are glad"))

    def test_nothing_is_mentioned_that_is_not_set_up(self):
        e = self.build(welcome_show_member_count=False)
        self.assertNotIn("verification", e.description.lower())  # no verification channel configured
        self.assertNotIn("voice", e.description.lower())
        self.assertIn("Welcome to Garden, <@5>.", e.description)
        self.assertEqual(e.footer.text, "Violet Evergarden • Auto Memory Doll Service")

    def test_voice_line_links_the_channel(self):
        e = self.build(voice_channel_id=99, verification_channel_id=77)
        self.assertIn("Visit <#99>", e.description)
        self.assertIn("letter of introduction in <#77>", e.description)

    def test_the_voice_room_can_be_another_room_or_hidden(self):
        self.assertEqual(welcome_voice_channel(ServerSettings(voice_channel_id=99)), 99)  # default: the 24/7 room
        self.assertEqual(welcome_voice_channel(ServerSettings(voice_channel_id=99, welcome_voice="123")), 123)  # .env: another room
        self.assertIsNone(welcome_voice_channel(ServerSettings(voice_channel_id=99, welcome_voice="off")))  # .env: hidden
        self.assertEqual(welcome_voice_channel(ServerSettings(voice_channel_id=99, welcome_voice="123"), "456"), 456)  # /theme wins over .env
        self.assertIsNone(welcome_voice_channel(ServerSettings(voice_channel_id=99, welcome_voice="123"), "OFF"))
        self.assertEqual(welcome_voice_channel(ServerSettings(voice_channel_id=99), "not-a-number"), 99)  # junk is ignored
        self.assertIsNone(welcome_voice_channel(ServerSettings()))  # no 24/7 room and nothing chosen: no line

    def test_card_uses_the_chosen_room_and_the_theme_can_change_it_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = ServerSettings(voice_channel_id=99)
            theme = ThemeStore(s, store=store(tmp, "theme.json"))
            build = lambda: build_welcome_embed(theme, s, mention="<@5>", display_name="Rin", avatar_url="http://a/b.png", guild_name="G", member_count=1).description  # noqa: E731
            self.assertIn("Visit <#99>", build())
            theme.update({"welcome": {"voiceChannel": "456"}})
            self.assertIn("Visit <#456>", build())
            theme.update({"welcome": {"voiceChannel": "off"}})
            self.assertNotIn("Visit", build())
            self.assertEqual(ThemeStore(s, store=store(tmp, "theme.json")).current.welcome_voice, "off")  # survives a restart
            theme.update({"welcome": {"voiceChannel": ""}})
            self.assertIn("Visit <#99>", build())  # empty = back to the default

    def test_env_value_is_cleaned(self):
        from violet.config import _welcome_voice
        self.assertEqual([_welcome_voice(x) for x in ("", " OFF ", "123456", '"789"', "abc", "12 34")], ["", "off", "123456", "789", "", ""])

    def test_custom_text_keeps_the_verify_fallback(self):
        e = self.build(welcome_description="Hello {user}! Go to {verify}.")
        self.assertIn("Go to the verification channel.", e.description)

    def test_gif_becomes_the_image(self):
        self.assertEqual(self.build(welcome_gif_url="http://g/i.gif").image.url, "http://g/i.gif")


# ----------------------------------------------------------------------------- voice keeper
class FakeAdapter:
    def __init__(self, outcomes, *, configured=True):
        self.outcomes = list(outcomes)  # each: "ok" or an exception to raise
        self._configured = configured
        self.connected = False
        self.connects = 0
        self.dropped = 0
        self.gate = None  # an asyncio.Event a test can use to hold a connect() open

    def configured(self):
        return self._configured

    def healthy(self):
        return self.connected

    async def connect(self):
        self.connects += 1
        if self.gate is not None:
            await self.gate.wait()
        outcome = self.outcomes.pop(0) if self.outcomes else "ok"
        if outcome != "ok":
            self.connected = False
            raise outcome
        self.connected = True
        return "Lounge"

    async def drop(self):
        self.dropped += 1
        self.connected = False


async def instant(_seconds):
    await asyncio.sleep(0)


class Voice(unittest.IsolatedAsyncioTestCase):
    def keeper(self, adapter, **kw):
        return VoiceKeeper(adapter, sleep=instant, **kw)

    async def test_connects_once(self):
        a = FakeAdapter(["ok"])
        k = self.keeper(a)
        await k.ensure_connected()
        self.assertEqual((a.connects, k.status()), (1, "Connected"))
        await k.ensure_connected()  # already healthy: nothing to do
        self.assertEqual(a.connects, 1)

    async def test_single_flight_under_a_burst_of_triggers(self):
        a = FakeAdapter(["ok"])
        a.gate = asyncio.Event()
        k = self.keeper(a)
        tasks = [asyncio.create_task(k.ensure_connected()) for _ in range(10)]
        await asyncio.sleep(0.01)
        self.assertEqual(k.status(), "Reconnecting")
        a.gate.set()
        await asyncio.gather(*tasks)
        self.assertEqual(a.connects, 1)  # ten triggers, ONE attempt: this is the loop bug that is fixed

    async def test_failure_schedules_a_retry_and_recovers(self):
        a = FakeAdapter([RuntimeError("udp blocked"), RuntimeError("again"), "ok"])
        recovered = []

        async def on_recovered(name):
            recovered.append(name)

        k = self.keeper(a, on_recovered=on_recovered)
        await k.ensure_connected()
        self.assertEqual((k.attempts, k.status()), (1, "Reconnecting"))  # a retry is waiting
        for _ in range(20):
            await asyncio.sleep(0)
        self.assertEqual((a.connects, k.status(), k.attempts), (3, "Connected", 0))
        self.assertEqual(recovered, ["Lounge"])

    async def test_recovery_is_logged_at_most_once_per_cooldown(self):
        a = FakeAdapter([RuntimeError("x"), "ok", RuntimeError("y"), "ok"])
        seen = []

        async def on_recovered(name):
            seen.append(name)

        k = self.keeper(a, on_recovered=on_recovered)
        await k.ensure_connected()
        for _ in range(10):
            await asyncio.sleep(0)
        a.connected = False  # dropped again
        await k.ensure_connected()
        for _ in range(10):
            await asyncio.sleep(0)
        self.assertEqual(a.connects, 4)
        self.assertEqual(len(seen), 1)

    async def test_no_new_attempt_while_a_retry_is_pending(self):
        a = FakeAdapter([RuntimeError("x")] + ["ok"])
        k = VoiceKeeper(a, sleep=lambda s: asyncio.sleep(3600))  # the retry will wait "an hour"
        await k.ensure_connected()
        for _ in range(5):
            await k.ensure_connected()
        self.assertEqual(a.connects, 1)
        await k.stop()

    async def test_reconnect_now_cancels_the_pending_retry(self):
        a = FakeAdapter([RuntimeError("x"), "ok"])
        k = VoiceKeeper(a, sleep=lambda s: asyncio.sleep(3600))
        await k.ensure_connected()
        await k.reconnect_now()
        self.assertEqual((a.connects, k.status(), k.attempts), (2, "Connected", 0))
        await k.stop()

    async def test_unconfigured_does_nothing(self):
        a = FakeAdapter([], configured=False)
        k = self.keeper(a)
        await k.start()
        self.assertEqual(a.connects, 0)
        await k.stop()

    async def test_stop_prevents_further_attempts(self):
        a = FakeAdapter([RuntimeError("x")])
        k = VoiceKeeper(a, sleep=lambda s: asyncio.sleep(3600))
        await k.ensure_connected()
        await k.stop()
        await k.ensure_connected()
        self.assertEqual((a.connects, a.dropped), (1, 1))
        self.assertEqual(k.status(), "Disconnected")

    async def test_guard_request_collapses_bursts(self):
        a = FakeAdapter(["ok"])
        k = self.keeper(a)
        for _ in range(8):
            k.request_check(0)
        for _ in range(10):
            await asyncio.sleep(0)
        self.assertEqual(a.connects, 1)

    async def test_watchdog_reconnects_a_silent_drop(self):
        a = FakeAdapter(["ok", "ok"])
        k = self.keeper(a)
        await k.start()
        self.assertEqual(a.connects, 1)
        a.connected = False  # the host silently dropped us
        for _ in range(20):
            await asyncio.sleep(0)
        self.assertEqual(a.connects, 2)
        await k.stop()

    def test_backoff_curve(self):
        k = VoiceKeeper(FakeAdapter([]), base_delay_ms=2000)
        delays = [k.retry_delay(n) for n in (1, 2, 3, 4)]
        self.assertEqual(delays[0], 5.0)  # never faster than 5 s
        self.assertEqual([round(d, 2) for d in delays], [5.0, 7.5, 11.25, 16.88])
        self.assertEqual(k.retry_delay(99), MAX_RETRY)
        self.assertEqual(VoiceKeeper(FakeAdapter([]), base_delay_ms=20000).retry_delay(1), 20.0)  # a larger setting is respected


if __name__ == "__main__":
    unittest.main()
