"""llm.py: LLMClient(spec, session, settings), ProviderChain failover, error typing and health checks.
All network traffic is scripted with FakeSession; nothing sleeps for real."""
import asyncio
import unittest

import aiohttp

from tests.fakes import FakeResponse, FakeSession, Sleeper, chat_ok
from tests.helpers import make_provider, make_settings
from violet.llm import (
    AUTH_REST,
    BREAKER_COOLDOWN,
    BREAKER_THRESHOLD,
    MAX_RETRY_AFTER,
    AllProvidersFailed,
    ChatResult,
    Health,
    LLMAuthError,
    LLMBadRequest,
    LLMBadResponse,
    LLMClient,
    LLMNotConfigured,
    LLMRateLimited,
    LLMUnavailable,
    ProviderChain,
    _has_model,
    _model_ids,
    _parse_retry_after,
    classify,
)

MSG = [{"role": "user", "content": "hi"}]


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def make_client(script=None, *, spec=None, clock=None, sleeper=None, **settings_kw):
    session = FakeSession(script or {"/chat/completions": chat_ok("hello")})
    sleeper = sleeper or Sleeper()
    clock = clock or Clock()
    client = LLMClient(spec or make_provider(), session, make_settings(**settings_kw), sleep=sleeper, clock=clock)
    return client, session, sleeper, clock


# =========================================================================== one provider
class ClientChatTests(unittest.IsolatedAsyncioTestCase):
    async def test_success_builds_the_right_request(self):
        client, session, _, clock = make_client(llm_max_tokens=321, llm_temperature=0.25)
        self.assertEqual(await client.chat(MSG), "hello")
        call = session.calls[0]
        self.assertEqual(call["url"], "http://127.0.0.1:0/v1/chat/completions")
        self.assertEqual(call["headers"]["Authorization"], "Bearer test-key")
        self.assertEqual(call["json"], {"model": "test-model", "messages": MSG, "max_tokens": 321, "temperature": 0.25, "stream": False})
        self.assertEqual((client.calls_total, client.errors_total), (1, 0))
        self.assertEqual(client.last_ok, clock())

    async def test_explicit_overrides(self):
        client, session, *_ = make_client()
        await client.chat(MSG, max_tokens=50, temperature=0.0)
        self.assertEqual((session.calls[0]["json"]["max_tokens"], session.calls[0]["json"]["temperature"]), (50, 0.0))

    async def test_vision_uses_the_vision_model(self):
        client, session, *_ = make_client(spec=make_provider(vision_model="vis-model"))
        await client.chat(MSG, vision=True)
        self.assertEqual(session.calls[0]["json"]["model"], "vis-model")

    async def test_vision_without_a_vision_model_is_not_configured(self):
        client, session, *_ = make_client()
        with self.assertRaises(LLMNotConfigured):
            await client.chat(MSG, vision=True)
        self.assertEqual(session.calls, [])

    async def test_reasoning_blocks_are_stripped(self):
        client, *_ = make_client({"/chat": chat_ok("<think>hmm</think>The answer.")})
        self.assertEqual(await client.chat(MSG), "The answer.")

    async def test_list_content_parts_are_joined(self):
        resp = FakeResponse(200, {"choices": [{"message": {"content": [{"text": "A"}, {"text": "B"}, "junk"]}}]})
        client, *_ = make_client({"/chat": resp})
        self.assertEqual(await client.chat(MSG), "AB")

    async def test_bad_shapes_are_bad_responses_and_not_retried(self):
        bodies = [
            {}, {"choices": []}, {"choices": [{}]}, {"choices": [{"message": {"content": None}}]},
            {"choices": [{"message": {"content": "   "}}]}, {"choices": [{"message": {"content": "<think>only</think>"}}]},
            None, [],
        ]
        for body in bodies:
            client, session, *_ = make_client({"/chat": FakeResponse(200, body)})
            with self.assertRaises(LLMBadResponse, msg=repr(body)):
                await client.chat(MSG)
            self.assertEqual(session.count(), 1, repr(body))

    async def test_error_body_with_status_200_shows_the_provider_message(self):
        client, *_ = make_client({"/chat": FakeResponse(200, {"error": {"message": "image input not supported"}})})
        with self.assertRaises(LLMBadResponse) as ctx:
            await client.chat(MSG)
        self.assertIn("image input not supported", str(ctx.exception))

    async def test_invalid_json_body_is_a_bad_response(self):
        client, session, *_ = make_client({"/chat": FakeResponse(200, bad_json=True)})
        with self.assertRaises(LLMBadResponse):
            await client.chat(MSG)
        self.assertEqual(session.count(), 1)

    # ---------------------------------------------------------------- errors & retries
    async def test_auth_error_is_immediate_and_rests_the_provider(self):
        client, session, _, clock = make_client({"/chat": FakeResponse(401, text="bad key")})
        with self.assertRaises(LLMAuthError):
            await client.chat(MSG)
        self.assertEqual(session.count(), 1)
        self.assertTrue(client.resting)
        self.assertIn("key rejected", client.last_error)
        clock.t += AUTH_REST + 1
        self.assertFalse(client.resting)

    async def test_403_is_also_auth(self):
        client, *_ = make_client({"/chat": FakeResponse(403, text="nope")})
        with self.assertRaises(LLMAuthError):
            await client.chat(MSG)

    async def test_bad_request_is_immediate_and_does_not_trip_the_breaker(self):
        client, session, *_ = make_client({"/chat": FakeResponse(404, text="model gone")})
        for _ in range(BREAKER_THRESHOLD + 2):
            with self.assertRaises(LLMBadRequest):
                await client.chat(MSG)
        self.assertEqual(session.count(), BREAKER_THRESHOLD + 2)  # one attempt each
        self.assertFalse(client.resting)
        self.assertIn("HTTP 404", client.last_error)

    async def test_422_and_400_are_bad_requests(self):
        for status in (400, 422):
            client, *_ = make_client({"/chat": FakeResponse(status, text="x")})
            with self.assertRaises(LLMBadRequest):
                await client.chat(MSG)

    async def test_server_errors_retry_with_backoff_then_give_up(self):
        client, session, sleeper, _ = make_client({"/chat": FakeResponse(503, text="down")})
        with self.assertRaises(LLMUnavailable):
            await client.chat(MSG)
        self.assertEqual(session.count(), 3)
        self.assertEqual(len(sleeper.delays), 2)  # no sleep after the last attempt
        self.assertTrue(1.0 <= sleeper.delays[0] <= 1.3)
        self.assertTrue(2.0 <= sleeper.delays[1] <= 2.3)

    async def test_recovers_after_a_transient_error(self):
        client, session, *_ = make_client({"/chat": [FakeResponse(500, text="oops"), chat_ok("fine")]})
        self.assertEqual(await client.chat(MSG), "fine")
        self.assertEqual(session.count(), 2)
        self.assertEqual(client.errors_total, 0)  # the call as a whole succeeded

    async def test_timeouts_and_network_errors_are_retried(self):
        for exc in (asyncio.TimeoutError(), aiohttp.ClientError("reset")):
            client, session, *_ = make_client({"/chat": [exc, exc, chat_ok("ok")]})
            self.assertEqual(await client.chat(MSG), "ok")
            self.assertEqual(session.count(), 3)

    async def test_persistent_network_errors_become_unavailable(self):
        client, session, *_ = make_client({"/chat": asyncio.TimeoutError()})
        with self.assertRaises(LLMUnavailable) as ctx:
            await client.chat(MSG)
        self.assertIn("TimeoutError", str(ctx.exception))

    async def test_408_and_409_are_retried(self):
        for status in (408, 409):
            client, session, *_ = make_client({"/chat": [FakeResponse(status, text=""), chat_ok("ok")]})
            self.assertEqual(await client.chat(MSG), "ok")

    async def test_rate_limit_honours_retry_after_and_ends_as_rate_limited(self):
        client, session, sleeper, _ = make_client({"/chat": FakeResponse(429, text="slow", headers={"Retry-After": "2"})})
        with self.assertRaises(LLMRateLimited):
            await client.chat(MSG)
        self.assertEqual(session.count(), 3)
        self.assertEqual(sleeper.delays, [2.0, 2.0])

    async def test_retry_after_is_capped(self):
        client, _, sleeper, _ = make_client({"/chat": [FakeResponse(429, headers={"Retry-After": "300"}), chat_ok("ok")]})
        await client.chat(MSG)
        self.assertEqual(sleeper.delays, [MAX_RETRY_AFTER])

    async def test_rate_limit_without_header_uses_backoff(self):
        client, _, sleeper, _ = make_client({"/chat": [FakeResponse(429), chat_ok("ok")]})
        await client.chat(MSG)
        self.assertTrue(1.0 <= sleeper.delays[0] <= 1.3)

    async def test_single_attempt_mode(self):
        client, session, sleeper, _ = make_client({"/chat": FakeResponse(500, text="x")})
        with self.assertRaises(LLMUnavailable):
            await client.chat(MSG, attempts=1)
        self.assertEqual((session.count(), sleeper.delays), (1, []))

    # ---------------------------------------------------------------- circuit breaker
    async def test_breaker_opens_after_consecutive_failures_and_closes_later(self):
        client, session, _, clock = make_client({"/chat": FakeResponse(500, text="x")})
        for _ in range(BREAKER_THRESHOLD):
            self.assertFalse(client.breaker_open)
            with self.assertRaises(LLMUnavailable):
                await client.chat(MSG, attempts=1)
        self.assertTrue(client.breaker_open)
        self.assertTrue(client.resting)
        self.assertFalse(client.usable(vision=False))
        clock.t += BREAKER_COOLDOWN + 1
        self.assertFalse(client.breaker_open)
        self.assertTrue(client.usable(vision=False))

    async def test_a_success_resets_the_failure_count(self):
        outcomes = [FakeResponse(500, text="x")] * (BREAKER_THRESHOLD - 1) + [chat_ok("ok")] + [FakeResponse(500, text="x")] * 3
        client, *_ = make_client({"/chat": outcomes})
        for _ in range(BREAKER_THRESHOLD - 1):
            with self.assertRaises(LLMUnavailable):
                await client.chat(MSG, attempts=1)
        await client.chat(MSG, attempts=1)
        for _ in range(3):
            with self.assertRaises(LLMUnavailable):
                await client.chat(MSG, attempts=1)
        self.assertFalse(client.breaker_open)

    async def test_usable_requires_vision_model_when_asked(self):
        plain, *_ = make_client()
        seeing, *_ = make_client(spec=make_provider(vision_model="v"))
        self.assertTrue(plain.usable(vision=False))
        self.assertFalse(plain.usable(vision=True))
        self.assertTrue(seeing.usable(vision=True))


# =========================================================================== diagnostics
class ClientHealthTests(unittest.IsolatedAsyncioTestCase):
    def models(self, *ids):
        return FakeResponse(200, {"data": [{"id": i} for i in ids]})

    async def test_ready(self):
        client, session, *_ = make_client({"/models": self.models("test-model", "other")})
        health = await client.check_models()
        self.assertEqual((health.ok, health.detail), (True, "ready"))
        self.assertEqual(client.health, health)
        self.assertEqual(session.calls[0]["url"], "http://127.0.0.1:0/v1/models")
        self.assertEqual(session.count("/chat"), 0)  # costs no quota

    async def test_prefixed_ids_and_org_prefixed_model_names_match(self):
        client, *_ = make_client({"/models": self.models("models/gemini-x")}, spec=make_provider(model="gemini-x"))
        self.assertTrue((await client.check_models()).ok)
        client, *_ = make_client({"/models": self.models("meta/llama-3")}, spec=make_provider(model="meta/llama-3"))
        self.assertTrue((await client.check_models()).ok)

    async def test_missing_model_is_reported_by_name(self):
        client, *_ = make_client({"/models": self.models("something-else")})
        health = await client.check_models()
        self.assertFalse(health.ok)
        self.assertIn("test-model", health.detail)

    async def test_missing_vision_model_is_reported(self):
        client, *_ = make_client({"/models": self.models("test-model")}, spec=make_provider(vision_model="vis-gone"))
        health = await client.check_models()
        self.assertFalse(health.ok)
        self.assertIn("vis-gone", health.detail)

    async def test_empty_model_list_is_not_a_failure(self):
        client, *_ = make_client({"/models": FakeResponse(200, {"data": []})})
        self.assertTrue((await client.check_models()).ok)

    async def test_http_statuses(self):
        for status, expected_ok in ((401, False), (403, False), (404, None), (500, None)):
            client, *_ = make_client({"/models": FakeResponse(status)})
            health = await client.check_models()
            self.assertIs(health.ok, expected_ok, status)
            self.assertIn(str(status), health.detail)

    async def test_unreachable(self):
        for exc in (asyncio.TimeoutError(), aiohttp.ClientError("dns")):
            client, *_ = make_client({"/models": exc})
            health = await client.check_models()
            self.assertIsNone(health.ok)
            self.assertIn("unreachable", health.detail)

    async def test_live_test(self):
        client, session, *_ = make_client({"/chat": chat_ok("ok")})
        health = await client.live_test()
        self.assertEqual((health.ok, health.detail), (True, "answered"))
        self.assertEqual(session.calls[0]["json"]["max_tokens"], 64)

    async def test_live_test_failure_is_a_health_not_an_exception(self):
        client, session, *_ = make_client({"/chat": FakeResponse(401, text="bad key")})
        health = await client.live_test()
        self.assertFalse(health.ok)
        self.assertIn("401", health.detail)
        self.assertEqual(session.count(), 1)  # attempts=1


# =========================================================================== the chain
def chain_settings(*names, vision=(), **kw):
    providers = tuple(
        make_provider(n, base_url=f"http://{n}.test/v1", api_key=f"key-{n}", model=f"{n}-model",
                      vision_model=f"{n}-vision" if n in vision else "")
        for n in names
    )
    return make_settings(providers=providers, **kw)


def make_chain(script, *names, vision=(), clock=None, **kw):
    session = FakeSession(script)
    sleeper = Sleeper()
    clock = clock or Clock()
    chain = ProviderChain(chain_settings(*names, vision=vision, **kw), session, sleep=sleeper, clock=clock)
    return chain, session, sleeper, clock


class ChainTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_provider_answers(self):
        chain, session, *_ = make_chain({"a.test": chat_ok("from a"), "b.test": chat_ok("from b")}, "a", "b")
        result = await chain.chat(MSG)
        self.assertEqual(result, ChatResult("from a", "a"))
        self.assertEqual(session.count("b.test"), 0)
        self.assertEqual(chain.stats.served, {"a": 1})
        self.assertEqual(chain.last_provider, "a")

    async def test_failover_when_the_first_is_down(self):
        chain, session, *_ = make_chain({"a.test": FakeResponse(503, text="down"), "b.test": chat_ok("from b")}, "a", "b")
        result = await chain.chat(MSG)
        self.assertEqual((result.text, result.provider), ("from b", "b"))
        self.assertEqual(session.count("a.test"), 2)  # a non-final provider gets 2 attempts
        self.assertEqual(chain.stats.served, {"b": 1})

    async def test_last_provider_gets_three_attempts(self):
        chain, session, *_ = make_chain({"a.test": FakeResponse(503), "b.test": FakeResponse(503)}, "a", "b")
        with self.assertRaises(AllProvidersFailed):
            await chain.chat(MSG)
        self.assertEqual((session.count("a.test"), session.count("b.test")), (2, 3))

    async def test_failover_on_auth_error_then_a_rests(self):
        chain, session, _, clock = make_chain({"a.test": FakeResponse(401, text="bad"), "b.test": chat_ok("b ok")}, "a", "b")
        self.assertEqual((await chain.chat(MSG)).provider, "b")
        self.assertEqual(session.count("a.test"), 1)
        self.assertEqual((await chain.chat(MSG)).provider, "b")
        self.assertEqual(session.count("a.test"), 1)  # a is resting: no wasted call
        clock.t += AUTH_REST + 1
        await chain.chat(MSG)
        self.assertEqual(session.count("a.test"), 2)  # tried again after the rest

    async def test_failover_on_retired_model(self):
        chain, *_ = make_chain({"a.test": FakeResponse(404, text="model retired"), "b.test": chat_ok("b ok")}, "a", "b")
        self.assertEqual((await chain.chat(MSG)).provider, "b")

    async def test_failover_on_bad_response(self):
        chain, *_ = make_chain({"a.test": FakeResponse(200, {"choices": []}), "b.test": chat_ok("b ok")}, "a", "b")
        self.assertEqual((await chain.chat(MSG)).provider, "b")

    async def test_all_fail_reports_every_provider(self):
        chain, *_ = make_chain({"a.test": FakeResponse(401, text="bad"), "b.test": FakeResponse(404, text="gone")}, "a", "b")
        with self.assertRaises(AllProvidersFailed) as ctx:
            await chain.chat(MSG)
        err = ctx.exception
        self.assertEqual(set(err.failures), {"a", "b"})
        self.assertIsInstance(err.failures["a"], LLMAuthError)
        self.assertIsInstance(err.failures["b"], LLMBadRequest)
        self.assertEqual(classify(err), "needs_attention")
        self.assertIn("a:", str(err))

    async def test_skips_resting_providers_without_calling_them(self):
        chain, session, *_ = make_chain({"a.test": FakeResponse(500), "b.test": chat_ok("b")}, "a", "b")
        for _ in range(BREAKER_THRESHOLD):
            await chain.chat(MSG)
        calls_to_a = session.count("a.test")
        self.assertTrue(chain.clients[0].breaker_open)
        await chain.chat(MSG)
        self.assertEqual(session.count("a.test"), calls_to_a)

    async def test_everyone_resting_raises_unavailable(self):
        chain, session, *_ = make_chain({"a.test": FakeResponse(401, text="x")}, "a")
        with self.assertRaises(AllProvidersFailed):
            await chain.chat(MSG)
        self.assertTrue(chain.all_resting)
        before = session.count()
        with self.assertRaises(AllProvidersFailed) as ctx:
            await chain.chat(MSG)
        self.assertEqual(session.count(), before)
        self.assertEqual(classify(ctx.exception), "unavailable")

    async def test_vision_skips_text_only_providers(self):
        chain, session, *_ = make_chain({"a.test": chat_ok("a"), "b.test": chat_ok("b sees")}, "a", "b", vision=("b",))
        result = await chain.chat(MSG, vision=True)
        self.assertEqual(result.provider, "b")
        self.assertEqual(session.count("a.test"), 0)
        self.assertEqual(session.calls[0]["json"]["model"], "b-vision")

    async def test_vision_with_no_vision_provider(self):
        chain, session, *_ = make_chain({"a.test": chat_ok("a")}, "a")
        self.assertFalse(chain.vision_available)
        with self.assertRaises(LLMNotConfigured):
            await chain.chat(MSG, vision=True)
        self.assertEqual(session.calls, [])

    async def test_no_providers(self):
        chain, *_ = make_chain({})
        self.assertFalse(chain.configured)
        self.assertFalse(chain.all_resting)
        with self.assertRaises(LLMNotConfigured):
            await chain.chat(MSG)

    async def test_status_properties(self):
        chain, *_ = make_chain({"a.test": FakeResponse(401, text="bad key"), "b.test": chat_ok("b")}, "a", "b", vision=("b",))
        self.assertTrue(chain.configured)
        self.assertTrue(chain.vision_available)
        self.assertIsNone(chain.last_error)
        await chain.chat(MSG)
        self.assertIn("a: key rejected", chain.last_error)
        self.assertFalse(chain.all_resting)

    async def test_concurrency_is_bounded(self):
        active, peak = 0, 0

        class Ctx:
            async def __aenter__(self):
                nonlocal active, peak
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0.01)
                return chat_ok("ok")

            async def __aexit__(self, *exc):
                nonlocal active
                active -= 1
                return False

        class SlowSession(FakeSession):
            def post(self, url, **kw):
                self.calls.append({"url": url})
                return Ctx()

        chain = ProviderChain(chain_settings("a", llm_max_concurrent=2), SlowSession(), sleep=Sleeper())
        await asyncio.gather(*(chain.chat(MSG) for _ in range(8)))
        self.assertLessEqual(peak, 2)
        self.assertEqual(chain.stats.served["a"], 8)

    async def test_check_all_and_live_test_all(self):
        script = {
            "a.test/v1/models": FakeResponse(200, {"data": [{"id": "a-model"}]}),
            "b.test/v1/models": FakeResponse(401),
            "a.test/v1/chat": chat_ok("ok"),
            "b.test/v1/chat": FakeResponse(401, text="no"),
        }
        chain, *_ = make_chain(script, "a", "b")
        checks = await chain.check_all()
        self.assertEqual((checks["a"].ok, checks["b"].ok), (True, False))
        tests = await chain.live_test_all()
        self.assertEqual((tests["a"].ok, tests["b"].ok), (True, False))

    async def test_check_all_survives_a_crashing_check(self):
        chain, *_ = make_chain({"a.test": chat_ok("ok")}, "a")

        async def boom():
            raise RuntimeError("kaput")

        chain.clients[0].check_models = boom
        chain.clients[0].live_test = boom
        checks = await chain.check_all()
        self.assertIsNone(checks["a"].ok)
        self.assertIn("kaput", checks["a"].detail)
        tests = await chain.live_test_all()
        self.assertFalse(tests["a"].ok)

    async def test_injected_clients(self):
        client, *_ = make_client()
        chain = ProviderChain(make_settings(providers=()), FakeSession(), clients=[client])
        self.assertTrue(chain.configured)
        self.assertEqual((await chain.chat(MSG)).text, "hello")


# =========================================================================== classify & helpers
class ClassifyTests(unittest.TestCase):
    def failed(self, **errors):
        return AllProvidersFailed(errors)

    def test_single_errors(self):
        self.assertEqual(classify(LLMNotConfigured("x")), "not_configured")
        self.assertEqual(classify(LLMAuthError("x")), "needs_attention")
        self.assertEqual(classify(LLMBadRequest("x")), "needs_attention")
        self.assertEqual(classify(LLMRateLimited("x")), "rate_limited")
        self.assertEqual(classify(LLMBadResponse("x")), "bad")
        self.assertEqual(classify(LLMUnavailable("x")), "unavailable")

    def test_chain_errors(self):
        self.assertEqual(classify(self.failed(a=LLMAuthError("x"), b=LLMBadRequest("y"))), "needs_attention")
        self.assertEqual(classify(self.failed(a=LLMRateLimited("x"), b=LLMRateLimited("y"))), "rate_limited")
        self.assertEqual(classify(self.failed(a=LLMRateLimited("x"), b=LLMAuthError("y"))), "rate_limited")
        self.assertEqual(classify(self.failed(a=LLMRateLimited("x"), b=LLMUnavailable("y"))), "unavailable")
        self.assertEqual(classify(self.failed(a=LLMBadResponse("x"), b=LLMBadResponse("y"))), "bad")
        self.assertEqual(classify(self.failed(a=LLMBadResponse("x"), b=LLMAuthError("y"))), "bad")
        self.assertEqual(classify(self.failed(a=LLMUnavailable("x"), b=LLMAuthError("y"))), "unavailable")
        self.assertEqual(classify(self.failed()), "unavailable")

    def test_every_class_maps_to_a_known_persona_error(self):
        from violet.persona import ERRORS
        for key in ("needs_attention", "not_configured", "rate_limited", "bad", "unavailable"):
            self.assertIn(key, ERRORS)

    def test_all_providers_failed_is_unavailable_subclass(self):
        self.assertTrue(issubclass(AllProvidersFailed, LLMUnavailable))
        self.assertEqual(str(AllProvidersFailed({})), "no provider could answer")


class HelperTests(unittest.TestCase):
    def test_model_ids(self):
        self.assertEqual(_model_ids({"data": [{"id": "a"}, {"name": "models/b"}, {"x": 1}, "junk"]}), ["a", "models/b"])
        self.assertEqual(_model_ids([{"id": "a"}]), ["a"])
        for bad in (None, "x", {"data": "x"}, {}, 5):
            self.assertEqual(_model_ids(bad), [])

    def test_has_model(self):
        self.assertTrue(_has_model(["models/gemini-x"], "gemini-x"))
        self.assertTrue(_has_model(["gemini-x"], "models/gemini-x"))
        self.assertTrue(_has_model(["meta/llama"], "llama"))
        self.assertFalse(_has_model(["gemini-y"], "gemini-x"))
        self.assertFalse(_has_model([], "x"))

    def test_parse_retry_after(self):
        self.assertEqual(_parse_retry_after("3"), 3.0)
        self.assertEqual(_parse_retry_after("0.5"), 0.5)
        self.assertEqual(_parse_retry_after("-4"), 0.0)
        for bad in (None, "", "soon", "Wed, 21 Oct 2026 07:28:00 GMT"):
            self.assertIsNone(_parse_retry_after(bad))

    def test_health_dataclass_defaults(self):
        self.assertIsNone(Health(True, "ok").latency_ms)


if __name__ == "__main__":
    unittest.main()
