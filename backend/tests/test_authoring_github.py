"""GitHub snapshot acquisition never needs network access during tests."""

import io
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import httpx
from fastapi import HTTPException

from app.authoring import sources

SHA = "0123456789abcdef" * 2 + "01234567"


def archive(commit=SHA):
    sink = io.BytesIO()
    with ZipFile(sink, "w") as out:
        out.comment = commit.encode()
        out.writestr("package-" + SHA + "/core.py", "a = 1")
    return httpx.Response(200, content=sink.getvalue())


class GithubTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.replies = []
        client = httpx.Client
        self.enterContext(
            patch.object(
                sources.httpx,
                "Client",
                side_effect=lambda **kwargs: client(
                    transport=httpx.MockTransport(self.respond), **kwargs
                ),
            )
        )
        self.enterContext(patch.object(sources.time, "sleep"))

    def respond(self, req):
        self.calls.append(req)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def fetch(self, *replies, ref=SHA, token=None):
        self.replies = list(replies)
        return sources.fetch_github(
            sources.Github(repository="demo/pkg", ref=ref, token=token)
        )

    def test_pin_without_api_checks_resolved_commit(self):
        repo, version, raw = self.fetch(archive(), ref=SHA.upper())
        self.assertEqual((repo, version), ("demo/pkg", SHA))
        self.assertEqual(sources.extract(raw, strip_root=True)[0], {"core.py": "a = 1"})
        self.assertEqual(
            [str(r.url) for r in self.calls],
            ["https://codeload.github.com/demo/pkg/zip/" + SHA],
        )
        for comment in ("", "a" * 40):
            with self.assertRaisesRegex(HTTPException, "提交不一致"):
                self.fetch(archive(comment))

    def test_recover_once_without_resolving_a_moving_ref_twice(self):
        with self.assertLogs(sources.__name__) as logs:
            self.fetch(
                httpx.Response(200, json={"sha": SHA}),
                httpx.Response(503),
                archive(),
                ref="stable/v1",
            )
        self.assertIn("stage=archive status=503", str(logs.output))
        self.assertEqual(
            self.calls[0].url.raw_path, b"/repos/demo/pkg/commits/stable%2Fv1"
        )
        self.assertEqual(self.calls[1].url, self.calls[2].url)
        self.assertEqual(len(self.calls), 3)
        with (
            self.assertLogs(sources.__name__),
            self.assertRaisesRegex(HTTPException, "自动重试一次"),
        ):
            self.fetch(httpx.ReadTimeout("timeout"), httpx.Response(502))
        self.assertEqual(len(self.calls), 5)

    def test_limited_forbidden_and_missing_are_not_transient(self):
        for status, headers, label in [
            (401, {}, "拒绝访问"),
            (403, {}, "拒绝访问"),
            (403, {"X-RateLimit-Remaining": "0"}, "限流"),
            (429, {}, "限流"),
            (404, {}, "指定版本"),
            (301, {}, "跳转"),
            (503, {"Retry-After": "30"}, "503"),
        ]:
            with (
                self.subTest(status=status),
                self.assertLogs(sources.__name__),
                self.assertRaisesRegex(HTTPException, label),
            ):
                self.fetch(httpx.Response(status, headers=headers))
        self.assertEqual(len(self.calls), 7)

    def test_accidental_password_never_leaves_service(self):
        for token in (
            "",
            "autofilled_password_123",
            "ghp_invalid token",
            "ghr_refresh_only",
            "ghs_tiny",
        ):
            with (
                self.subTest(token_length=len(token)),
                self.assertRaises(HTTPException) as error,
            ):
                self.fetch(ref="main", token=token)
            self.assertEqual(error.exception.status_code, 422)
            if token:
                self.assertNotIn(token, error.exception.detail)
            self.assertFalse(self.calls)

    def test_private_auth_is_single_use_and_denial_cannot_fall_back_to_public(self):
        for prefix in ("ghp_", "github_pat_", "gho_", "ghu_", "ghs_1234_abc.def."):
            with self.subTest(prefix=prefix), self.assertLogs(sources.__name__) as logs:
                token = prefix + "test_credential"
                before = len(self.calls)
                with self.assertRaisesRegex(HTTPException, "拒绝访问"):
                    self.fetch(httpx.Response(401), token=token)
                self.assertEqual(len(self.calls), before + 1)
                self.assertNotIn(token, str(logs.output))
            self.fetch(archive())
            self.assertNotIn("authorization", self.calls[-1].headers)

    def test_retry_reacquires_private_ticket_without_forwarding_secrets(self):
        token = "ghp_test_only"
        url = "https://codeload.github.com/demo/pkg/zip/" + SHA + "?token=signed_secret"

        def ticket():
            return httpx.Response(302, headers={"Location": url})

        with self.assertLogs(sources.__name__) as logs:
            self.fetch(
                ticket(), httpx.ConnectError(url), ticket(), archive(), token=token
            )
        self.assertEqual(
            ["authorization" in r.headers for r in self.calls],
            [True, False, True, False],
        )
        for secret in (token, "signed_secret", "demo/pkg"):
            self.assertNotIn(secret, str(logs.output))
        with self.assertRaisesRegex(HTTPException, "私有仓库下载地址"):
            self.fetch(
                httpx.Response(302, headers={"Location": "https://evil.invalid/"}),
                token=token,
            )

    def test_timeout_discard_and_truncated_archive(self):
        with self.assertLogs(sources.__name__):
            self.fetch(httpx.Response(200, content=b"truncated"), archive())
        self.assertEqual(len(self.calls), 2)
        with (
            patch.object(sources.time, "monotonic", side_effect=[0, 71]),
            self.assertRaisesRegex(HTTPException, "超时"),
        ):
            self.fetch(archive())
        self.assertEqual(len(self.calls), 2)
