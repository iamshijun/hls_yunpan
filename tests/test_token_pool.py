"""app/services/token_pool.py —— 有序池、默认 token、两档冷却。"""
import unittest

from app.services.baiduyun_service import YunAPIError, YunAuthError
from app.services.token_policy import DEFAULT_CHOICE, scope_for
from app.services.token_pool import ProbeFailed, TokenPool, probe

TOK_A, TOK_B, TOK_C = "token-a", "token-b", "token-c"


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class TokenPoolTest(unittest.TestCase):
    def _pool(self, tokens=(TOK_A, TOK_B, TOK_C)):
        self.clock = FakeClock()
        return TokenPool(tokens, clock=self.clock)

    # ---- 顺序与默认 token ----

    def test_order_is_preserved(self):
        self.assertEqual(self._pool().tokens, [TOK_A, TOK_B, TOK_C])

    def test_first_token_is_the_default(self):
        self.assertEqual(self._pool().default_token, TOK_A)

    def test_duplicates_are_dropped_keeping_order(self):
        pool = self._pool((TOK_A, TOK_B, TOK_A))
        self.assertEqual(pool.tokens, [TOK_A, TOK_B])

    def test_blank_entries_are_dropped(self):
        self.assertEqual(self._pool(("", TOK_A, "  ")).tokens, [TOK_A])

    def test_empty_pool_has_no_default(self):
        pool = self._pool(())
        self.assertIsNone(pool.default_token)
        self.assertEqual(pool.choices(), [])

    # ---- choices ----

    def test_first_choice_is_the_default_scope(self):
        choices = self._pool().choices()
        self.assertEqual(choices[0], DEFAULT_CHOICE)

    def test_other_choices_carry_their_own_scope(self):
        choices = self._pool().choices()
        self.assertEqual(choices[1].token, TOK_B)
        self.assertEqual(choices[1].scope, scope_for(TOK_B))
        self.assertTrue(choices[1].is_override)

    def test_choices_follow_configured_order(self):
        self.assertEqual([c.token for c in self._pool().choices()], [None, TOK_B, TOK_C])

    # ---- 冷却 ----

    def test_auth_failure_cools_the_token_for_ten_minutes(self):
        pool = self._pool()
        pool.cool_auth_failure(TOK_B)
        self.assertTrue(pool.is_cooling(TOK_B))
        self.assertEqual([c.token for c in pool.choices()], [None, TOK_C])
        self.clock.advance(599)
        self.assertTrue(pool.is_cooling(TOK_B))
        self.clock.advance(2)
        self.assertFalse(pool.is_cooling(TOK_B))
        self.assertEqual([c.token for c in pool.choices()], [None, TOK_B, TOK_C])

    def test_transient_failure_cools_for_one_minute(self):
        pool = self._pool()
        pool.cool_transient_failure(TOK_C)
        self.clock.advance(59)
        self.assertNotIn(TOK_C, [c.token for c in pool.choices()])
        self.clock.advance(2)
        self.assertIn(TOK_C, [c.token for c in pool.choices()])

    def test_cooling_the_default_token_removes_it_from_probing(self):
        pool = self._pool()
        pool.cool_auth_failure(TOK_A)
        self.assertEqual([c.token for c in pool.choices()], [TOK_B, TOK_C])

    def test_all_tokens_cooling_yields_no_choices(self):
        pool = self._pool((TOK_A,))
        pool.cool_auth_failure(TOK_A)
        self.assertEqual(pool.choices(), [])

    def test_unknown_token_is_never_cooling(self):
        self.assertFalse(self._pool().is_cooling("not-in-the-pool"))


class SettingsTokenPoolTest(unittest.TestCase):
    """配置解析：ACCESS_TOKENS 优先，回退到 ACCESS_TOKEN。"""

    def _settings(self, **kwargs):
        from config.settings import Settings

        return Settings(_env_file=None, **kwargs)

    def test_single_access_token_becomes_a_one_element_pool(self):
        self.assertEqual(self._settings(access_token="only").token_pool, ["only"])

    def test_access_tokens_is_ordered_and_deduplicated(self):
        settings = self._settings(access_tokens="b, a ,b,,")
        self.assertEqual(settings.token_pool, ["b", "a"])

    def test_access_tokens_wins_over_access_token(self):
        settings = self._settings(access_token="legacy", access_tokens="x,y")
        self.assertEqual(settings.token_pool, ["x", "y"])

    def test_no_token_at_all_yields_an_empty_pool(self):
        self.assertEqual(self._settings(access_token=None, access_tokens="").token_pool, [])

    def test_blank_access_tokens_still_falls_back_to_access_token(self):
        settings = self._settings(access_token="legacy", access_tokens=" , ,")
        self.assertEqual(settings.token_pool, ["legacy"])


class ProbeTest(unittest.IsolatedAsyncioTestCase):
    """probe()：池的失败分治逻辑只有这一份。"""

    def setUp(self):
        self.clock = FakeClock()
        self.pool = TokenPool((TOK_A, TOK_B), clock=self.clock)

    async def test_first_hit_wins(self):
        seen = []

        async def attempt(choice):
            seen.append(choice)
            return None if choice.token is None else "hit"

        outcome = await probe(self.pool, attempt)
        self.assertTrue(outcome.found)
        self.assertEqual(outcome.result, "hit")
        self.assertEqual(outcome.choice.token, TOK_B)
        self.assertEqual(len(seen), 2)

    async def test_nothing_found_yields_no_choice_and_no_errors(self):
        async def attempt(choice):
            return None

        outcome = await probe(self.pool, attempt)
        self.assertFalse(outcome.found)
        self.assertEqual(outcome.errors, [])

    async def test_auth_failure_cools_and_is_skipped(self):
        failures = []

        async def attempt(choice):
            if choice.token is None:
                failures.append(choice)
                raise YunAuthError(-6, "身份验证失败")
            return "hit"

        outcome = await probe(self.pool, attempt)
        self.assertTrue(outcome.found)
        self.assertTrue(self.pool.is_cooling(TOK_A))
        self.assertEqual(outcome.errors, [])

    async def test_transient_error_raises_probe_failed_and_cools(self):
        async def attempt(choice):
            raise YunAPIError(-7, "限流")

        with self.assertRaises(ProbeFailed) as ctx:
            await probe(self.pool, attempt)
        self.assertIsInstance(ctx.exception.cause, YunAPIError)
        self.assertTrue(self.pool.is_cooling(TOK_A))
        self.assertTrue(self.pool.is_cooling(TOK_B))

    async def test_cooled_tokens_are_not_attempted(self):
        self.pool.cool_auth_failure(TOK_A)
        seen = []

        async def attempt(choice):
            seen.append(choice.token)
            return None

        await probe(self.pool, attempt)
        self.assertEqual(seen, [TOK_B])


if __name__ == "__main__":
    unittest.main()
