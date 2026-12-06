"""Regression tests for PCS errors and safe diagnostics (issue #25)."""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import sys
import unittest
import urllib.error
from email.message import Message
from pathlib import Path

_MODULE_PATH = (
    Path(__file__).parents[1] / "custom_components" / "imou_direct" / "cloud.py"
)
_SPEC = importlib.util.spec_from_file_location("imou_direct_cloud_errors", _MODULE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_CLOUD = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _CLOUD
_SPEC.loader.exec_module(_CLOUD)


class Response:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self.status = status
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self):
        return self.body


class CloudErrorTests(unittest.TestCase):
    def login_error(self, payload, expected, *, status=200, raw=False):
        calls = []
        body = payload if raw else json.dumps(payload).encode()

        def urlopen(request, *, timeout):
            calls.append(request)
            if status >= 300:
                raise urllib.error.HTTPError(
                    request.full_url, status, "error", Message(), io.BytesIO(body)
                )
            return Response(body, status)

        client = _CLOUD.ImouCloudClient(urlopen=urlopen)
        with (
            self.assertLogs(_CLOUD.__name__, level="WARNING") as logs,
            self.assertRaises(expected) as raised,
        ):
            client.login("private@example.test", "private-password")
        self.assertIs(type(raised.exception), expected)
        self.assertEqual(len(calls), 1)
        diagnostic = " ".join(logs.output) + str(raised.exception)
        for secret in (
            "private@example.test", "private-password", "secret-token",
            "secret-session", "forged log", "x-pcs-signature",
        ):
            self.assertNotIn(secret, diagnostic)
        self.assertIn("user.account.GetToken", diagnostic)
        return diagnostic

    def test_unknown_get_token_error_is_not_invalid_auth(self):
        diagnostic = self.login_error(
            {"code": 12116, "desc": "private@example.test secret-token\nforged log"},
            _CLOUD.ImouCloudError,
        )
        self.assertIn("http=200 code=12116", diagnostic)

    def test_get_token_failure_type_without_logging_dependency(self):
        def urlopen(request, *, timeout):
            return Response(b'{"code":12116}')

        with self.assertRaises(_CLOUD.ImouCloudError) as raised:
            _CLOUD.ImouCloudClient(urlopen=urlopen).login("test", "secret")
        self.assertIs(type(raised.exception), _CLOUD.ImouCloudError)

    def test_existing_fail_num_path_keeps_safe_diagnostics(self):
        self.login_error(
            {"code": 10000, "data": {"failNum": 1, "token": "secret-token"}},
            _CLOUD.ImouInvalidAuth,
        )

    def test_legacy_auth_code_retains_classification(self):
        self.login_error(
            {"code": 22001, "desc": "private-password secret-session"},
            _CLOUD.ImouInvalidAuth,
        )

    def test_server_and_rate_limit_errors_are_not_invalid_auth(self):
        for status in (429, 500, 503):
            for payload, raw in (({"code": 22001}, False), (b"secret-token", True)):
                with self.subTest(status=status, raw=raw):
                    self.login_error(
                        payload, _CLOUD.ImouCannotConnect, status=status, raw=raw
                    )

    def test_malformed_responses_do_not_log_untrusted_fields(self):
        for payload in (
            {}, [], {"code": "secret-token\nforged log"}, {"code": True},
            {"code": {"token": "secret-token"}}, {"code": 10000, "data": None},
            {"code": 99999999999999999999},
        ):
            with self.subTest(payload=payload):
                self.login_error(payload, _CLOUD.ImouProtocolError)
        self.login_error(b"secret-token", _CLOUD.ImouProtocolError, raw=True)

    def test_http_failure_cannot_be_accepted_as_success(self):
        for status in (302, 401, 412):
            with self.subTest(status=status):
                self.login_error(
                    {"code": 10000, "data": {"token": "secret-token"}},
                    _CLOUD.ImouProtocolError, status=status,
                )

    def test_country_used_for_bootstrap_and_descriptor(self):
        for country in ("FR", "BE"):
            requests = []

            def urlopen(request, *, timeout, requests=requests, country=country):
                requests.append(request)
                if len(requests) == 1:
                    payload = {"code": 10000, "data": {
                        "username": "123", "token": "secret-token",
                        "sessionId": "secret-session", "userId": 123,
                        "entryUrlV2": "entry-fk.easy4ipcloud.com:443",
                    }}
                else:
                    payload = {"code": 10000, "data": {"country": country}}
                return Response(json.dumps(payload).encode())

            with self.subTest(country=country):
                session = _CLOUD.ImouCloudClient(
                    country=country, urlopen=urlopen
                ).login("private@example.test", "private-password")
                self.assertEqual(session.country, country)
                self.assertEqual(session.host, "https://entry-fk.easy4ipcloud.com:443")
                self.assertEqual(json.loads(requests[0].data)["data"]["areaCode"], country)
                descriptor = json.loads(base64.b64decode(
                    requests[0].get_header("X-pcs-client-ua")
                ))
                self.assertEqual(descriptor["country"], country)
                self.assertNotIn(b"private-password", requests[0].data)
                self.assertEqual(len(requests), 2)

    def test_clock_skew_retry_still_works(self):
        calls = []
        headers = Message()
        headers["x-pcs-date"] = "2026-12-05T19:00:00Z"

        def urlopen(request, *, timeout):
            calls.append(request)
            if len(calls) == 1:
                raise urllib.error.HTTPError(
                    request.full_url, 412, "clock skew", headers, io.BytesIO(b"")
                )
            return Response(b'{"code":12116}')

        with (
            self.assertLogs(_CLOUD.__name__, level="WARNING"),
            self.assertRaises(_CLOUD.ImouCloudError) as raised,
        ):
            _CLOUD.ImouCloudClient(urlopen=urlopen).login("test", "secret")
        self.assertIs(type(raised.exception), _CLOUD.ImouCloudError)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1].get_header("X-pcs-date"), headers["x-pcs-date"])


if __name__ == "__main__":
    unittest.main()
