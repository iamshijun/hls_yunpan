"""app/services/token_policy.py —— 覆盖 token 的准入与作用域。

三条规则：空值走默认 token；等于默认 token 的也算没指定；其余必须在白名单里。
"""
import unittest

from app.services.token_policy import (
    DEFAULT_CHOICE,
    PlaybackAuthError,
    TokenChoice,
    TokenPolicy,
    TokenRejected,
    resolve_for_request,
    scope_for,
)

DEFAULT_TOKEN = "default-token-value"
OTHER = "other-token-value"


class ScopeForTest(unittest.TestCase):
    def test_is_stable(self):
        self.assertEqual(scope_for(OTHER), scope_for(OTHER))

    def test_is_short_and_url_safe(self):
        scope = scope_for(OTHER)
        self.assertEqual(len(scope), 12)
        self.assertTrue(scope.isalnum())
        self.assertTrue(scope.islower())

    def test_differs_per_token(self):
        self.assertNotEqual(scope_for(OTHER), scope_for(DEFAULT_TOKEN + "x"))

    def test_does_not_leak_the_token(self):
        self.assertNotIn(OTHER, scope_for(OTHER))


class TokenPolicyTest(unittest.TestCase):
    def _policy(self, allowed=(OTHER,)):
        return TokenPolicy(default_token=DEFAULT_TOKEN, allowed=frozenset(allowed))

    def test_absent_falls_back_to_default(self):
        self.assertEqual(self._policy().resolve(None), DEFAULT_CHOICE)

    def test_empty_string_falls_back_to_default(self):
        self.assertEqual(self._policy().resolve(""), DEFAULT_CHOICE)

    def test_whitespace_only_falls_back_to_default(self):
        self.assertEqual(self._policy().resolve("   "), DEFAULT_CHOICE)

    def test_value_wrapped_in_whitespace_is_trimmed(self):
        choice = self._policy().resolve(f"  {OTHER}  ")
        self.assertEqual(choice.token, OTHER)
        self.assertTrue(choice.is_override)

    def test_equal_to_default_pins_the_default_account(self):
        """点名默认账号：用默认账号、不注入 token，且不去探测别人的盘。"""
        choice = self._policy().resolve(DEFAULT_TOKEN)
        self.assertEqual(choice.token, None)
        self.assertEqual(choice.scope, "")
        self.assertTrue(choice.pinned)
        self.assertFalse(choice.is_override)

    def test_allowlisted_token_is_an_override_with_its_scope(self):
        choice = self._policy().resolve(OTHER)
        self.assertEqual(choice.token, OTHER)
        self.assertEqual(choice.scope, scope_for(OTHER))
        self.assertTrue(choice.is_override)

    def test_empty_allowlist_rejects_any_override(self):
        with self.assertRaises(TokenRejected):
            TokenPolicy(default_token=DEFAULT_TOKEN).resolve(OTHER)

    def test_unknown_token_is_rejected(self):
        with self.assertRaises(TokenRejected):
            self._policy().resolve("not-in-the-list")

    def test_rejection_message_does_not_echo_the_token(self):
        with self.assertRaises(TokenRejected) as ctx:
            self._policy().resolve("sekrit-not-allowed")
        self.assertNotIn("sekrit-not-allowed", str(ctx.exception))
        self.assertIn("允许列表", str(ctx.exception))

    def test_scope_of_different_tokens_differs(self):
        policy = self._policy(allowed=(OTHER, "third-token"))
        self.assertNotEqual(
            policy.resolve(OTHER).scope, policy.resolve("third-token").scope
        )


class AuthErrorTest(unittest.TestCase):
    """覆盖 token 失效属用户问题（401），默认 token 失效属运维问题（5xx）。"""

    def _policy(self, default_token=DEFAULT_TOKEN):
        return TokenPolicy(default_token=default_token, allowed=frozenset({OTHER}))

    def test_override_failure_is_401(self):
        policy = self._policy()
        err = policy.auth_error(policy.resolve(OTHER))
        self.assertIsInstance(err, PlaybackAuthError)
        self.assertEqual(err.status_code, 401)
        self.assertIn("请求传入", err.detail)
        self.assertNotIn(OTHER, err.detail)

    def test_default_failure_is_5xx(self):
        policy = self._policy()
        err = policy.auth_error(DEFAULT_CHOICE)
        self.assertGreaterEqual(err.status_code, 500)
        self.assertIn("默认", err.detail)
        self.assertNotIn(DEFAULT_TOKEN, err.detail)

    def test_missing_default_is_reported_as_such(self):
        policy = self._policy(default_token=None)
        err = policy.auth_error(DEFAULT_CHOICE)
        self.assertGreaterEqual(err.status_code, 500)
        self.assertIn("未配置", err.detail)


class OpenModeTest(unittest.TestCase):
    """ALLOW_ANY_ACCESS_TOKEN：白名单失效，任何非空 token 都接受。

    这是给「不对公网开放的实例」留的逃生门，不是默认行为。
    """

    def _policy(self, **kwargs):
        kwargs.setdefault("default_token", DEFAULT_TOKEN)
        return TokenPolicy(allow_any=True, **kwargs)

    def test_any_token_is_accepted(self):
        choice = self._policy().resolve("never-listed-anywhere")
        self.assertTrue(choice.is_override)
        self.assertEqual(choice.token, "never-listed-anywhere")
        self.assertEqual(choice.scope, scope_for("never-listed-anywhere"))

    def test_it_does_not_disable_scope_isolation(self):
        policy = self._policy()
        self.assertNotEqual(policy.resolve("tok-a").scope, policy.resolve("tok-b").scope)

    def test_empty_still_falls_back_to_default(self):
        self.assertEqual(self._policy().resolve(""), DEFAULT_CHOICE)

    def test_equal_to_default_still_pins_the_default_account(self):
        self.assertEqual(self._policy().resolve(DEFAULT_TOKEN).scope, "")
        self.assertTrue(self._policy().resolve(DEFAULT_TOKEN).pinned)

    def test_whitelist_becomes_irrelevant(self):
        policy = self._policy(allowed=frozenset({OTHER}))
        self.assertEqual(policy.resolve("unlisted").token, "unlisted")

    def test_closed_mode_is_still_the_default(self):
        self.assertFalse(TokenPolicy(default_token=DEFAULT_TOKEN).allow_any)
        with self.assertRaises(TokenRejected):
            TokenPolicy(default_token=DEFAULT_TOKEN).resolve("unlisted")


class ResolveForRequestTest(unittest.TestCase):
    """本地模式这条规则只有一份，两个服务共用。"""

    def _policy(self):
        return TokenPolicy(default_token=DEFAULT_TOKEN, allowed=frozenset({OTHER}))

    def test_local_mode_ignores_the_parameter(self):
        self.assertEqual(
            resolve_for_request(self._policy(), True, "anything-at-all"), DEFAULT_CHOICE
        )

    def test_local_mode_does_not_reject_unknown_token(self):
        # 不抛 TokenRejected 就是结论
        resolve_for_request(TokenPolicy(), True, "unknown")

    def test_cloud_mode_delegates_to_the_policy(self):
        choice = resolve_for_request(self._policy(), False, OTHER)
        self.assertEqual(choice.token, OTHER)
        self.assertTrue(choice.is_override)

    def test_cloud_mode_rejects_unknown_token(self):
        with self.assertRaises(TokenRejected):
            resolve_for_request(self._policy(), False, "unknown")


class TrustedTokenTest(unittest.TestCase):
    """池里的 token 不需要再进白名单 —— 它们会被注入到分片 URL 上再回来。"""

    def _policy(self, trusted=("pool-token",)):
        return TokenPolicy(
            default_token=DEFAULT_TOKEN,
            allowed=frozenset(),
            trusted=frozenset(trusted),
        )

    def test_pool_token_is_accepted_without_whitelisting(self):
        choice = self._policy().resolve("pool-token")
        self.assertEqual(choice.token, "pool-token")
        self.assertTrue(choice.is_override)

    def test_trusted_tokens_join_the_allowed_set(self):
        self.assertIn("pool-token", self._policy().allowed)

    def test_untrusted_unlisted_token_is_still_rejected(self):
        with self.assertRaises(TokenRejected):
            self._policy().resolve("someone-elses-token")

    def test_empty_strings_in_trusted_are_ignored(self):
        self.assertEqual(self._policy(trusted=("",)).allowed, frozenset())


class TokenChoiceTest(unittest.TestCase):
    def test_default_choice_is_not_an_override(self):
        self.assertEqual(DEFAULT_CHOICE.scope, "")
        self.assertFalse(DEFAULT_CHOICE.is_override)
        self.assertIsNone(DEFAULT_CHOICE.token)

    def test_choice_is_frozen(self):
        choice = TokenChoice(token="t", scope="abc")
        with self.assertRaises(Exception):
            choice.token = "other"


if __name__ == "__main__":
    unittest.main()
