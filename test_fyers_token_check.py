import unittest

import requests

from fyers_token_check import check


class Response:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.content = b"x"

    def json(self):
        return self._body


def replies(*items):
    calls = []

    def get(url, headers, timeout):
        calls.append(headers["Authorization"])
        item = items[len(calls) - 1]
        if isinstance(item, Exception):
            raise item
        return item
    return get, calls


class TokenCheckTests(unittest.TestCase):
    def test_empty_token(self):
        ok, message = check("")
        self.assertFalse(ok)
        self.assertIn("empty", message)

    def test_valid_token(self):
        get, calls = replies(Response(200, {"s": "ok", "data": {}}))
        self.assertEqual(check("tok", get=get, sleep=lambda s: None), (True, "FYERS token valid"))
        self.assertTrue(calls[0].endswith(":tok"))

    def test_expired_token_not_retried(self):
        get, calls = replies(Response(200, {"s": "error", "code": -16, "message": "expired"}))
        ok, message = check("tok", get=get, sleep=lambda s: None)
        self.assertFalse(ok)
        self.assertIn("expired", message)
        self.assertEqual(len(calls), 1)

    def test_transient_errors_retried(self):
        get, calls = replies(requests.ConnectionError(), Response(503, {}), Response(200, {"s": "ok"}))
        self.assertTrue(check("tok", get=get, sleep=lambda s: None)[0])
        self.assertEqual(len(calls), 3)

    def test_message_never_contains_token(self):
        get, _ = replies(Response(401, {"s": "error", "code": -15}))
        ok, message = check("secret-token-value", get=get, sleep=lambda s: None)
        self.assertFalse(ok)
        self.assertNotIn("secret-token-value", message)


if __name__ == "__main__":
    unittest.main()
