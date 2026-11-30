"""Tests for the shared reader, with the socket and the clock replaced.

Two failures look the same in a log and are not: a source that did not answer, which is
worth asking again, and a source that answered something unpublishable, which will answer
the same way three times over. These tests pin down which is which, that a retry is
bounded, and that a transient failure stays a FetchError for the caller that catches it.

Synthetic on purpose, like tests/test_provider_runner.py: no real provider, no network.
"""

from __future__ import annotations

import email.message
import sys
import unittest
import urllib.error
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import fetch  # noqa: E402

URL = "https://example.test/prices"
BIG_PAGE = "x" * fetch.MIN_PAGE_BYTES


class _Headers:
    """The one method fetch_page asks a response for."""

    def __init__(self, charset: str | None) -> None:
        self._charset = charset

    def get_content_charset(self) -> str | None:
        return self._charset


class _Response:
    """As much of an HTTP response as fetch_page reads: status, charset, body."""

    def __init__(self, body: str, status: int = 200) -> None:
        self.status = status
        self.headers = _Headers("utf-8")
        self._body = body.encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class _Source:
    """A urlopen stand-in: serves the answers in turn, then repeats the last one."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers) or [_Response(BIG_PAGE)]
        self.calls = 0

    def __call__(self, request: Any, timeout: int = 0) -> Any:
        self.calls += 1
        answer = self.answers[min(self.calls - 1, len(self.answers) - 1)]
        if isinstance(answer, BaseException):
            raise answer
        return answer


def _refusal(url: str, code: int, reason: str) -> urllib.error.HTTPError:
    """What urlopen raises for a 4xx or a 5xx, as fetch_page catches it."""
    return urllib.error.HTTPError(url, code, reason, email.message.Message(), None)


class _FetchCase(unittest.TestCase):
    """Replaces the two seams for one test and restores them afterwards."""

    def setUp(self) -> None:
        self.pauses: list[float] = []
        self._open = fetch.OPEN
        self._sleep = fetch.SLEEP
        fetch.SLEEP = self.pauses.append
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        fetch.OPEN = self._open
        fetch.SLEEP = self._sleep

    def source(self, *answers: Any) -> _Source:
        source = _Source(*answers)
        fetch.OPEN = source
        return source

    def read(self) -> str:
        return fetch.fetch_page(URL, min_bytes=fetch.MIN_PAGE_BYTES, accept="text/html")


class TestASourceThatDidNotAnswer(_FetchCase):
    def test_a_504_is_read_again_and_can_still_succeed(self) -> None:
        source = self.source(
            _refusal(URL, 504, "Gateway Timeout"), _Response(BIG_PAGE)
        )
        self.assertEqual(self.read(), BIG_PAGE)
        self.assertEqual(source.calls, 2)
        self.assertEqual(len(self.pauses), 1)

    def test_a_timeout_is_read_again(self) -> None:
        source = self.source(TimeoutError("timed out"), _Response(BIG_PAGE))
        self.assertEqual(self.read(), BIG_PAGE)
        self.assertEqual(source.calls, 2)

    def test_a_connection_that_never_opened_is_read_again(self) -> None:
        source = self.source(
            urllib.error.URLError("connection refused"), _Response(BIG_PAGE)
        )
        self.assertEqual(self.read(), BIG_PAGE)
        self.assertEqual(source.calls, 2)

    def test_the_pause_between_reads_grows(self) -> None:
        self.source(TimeoutError("first"), TimeoutError("second"), _Response(BIG_PAGE))
        self.read()
        self.assertEqual(
            self.pauses,
            [fetch.RETRY_PAUSE_SECONDS, fetch.RETRY_PAUSE_SECONDS * 2],
        )

    def test_a_source_that_never_answers_is_asked_a_bounded_number_of_times(self) -> None:
        source = self.source(_refusal(URL, 503, "Service Unavailable"))
        with self.assertRaises(fetch.FetchError) as caught:
            self.read()
        self.assertEqual(source.calls, fetch.RETRY_ATTEMPTS)
        self.assertEqual(len(self.pauses), fetch.RETRY_ATTEMPTS - 1)
        self.assertIn("did not answer on any of 3 reads", str(caught.exception))
        self.assertIn("503", str(caught.exception))

    def test_a_transient_failure_stays_a_fetch_error(self) -> None:
        """Every caller catches FetchError, so the distinction must not escape them."""
        self.assertTrue(issubclass(fetch.TransientFetchError, fetch.FetchError))


class TestAnAnswerThatWillNotChange(_FetchCase):
    def test_a_404_is_reported_without_asking_again(self) -> None:
        source = self.source(_refusal(URL, 404, "Not Found"))
        with self.assertRaises(fetch.FetchError) as caught:
            self.read()
        self.assertEqual(source.calls, 1)
        self.assertEqual(self.pauses, [])
        self.assertIn("404", str(caught.exception))

    def test_a_page_under_the_floor_is_reported_without_asking_again(self) -> None:
        source = self.source(_Response("<html>a consent wall, not a price page</html>"))
        with self.assertRaises(fetch.FetchError) as caught:
            self.read()
        self.assertEqual(source.calls, 1)
        self.assertEqual(self.pauses, [])
        self.assertIn("too short", str(caught.exception))

    def test_a_body_that_is_not_json_is_reported_without_asking_again(self) -> None:
        source = self.source(
            _Response("<html>an error page</html>" + "x" * fetch.MIN_JSON_BYTES)
        )
        with self.assertRaises(fetch.FetchError) as caught:
            fetch.fetch_json(URL, min_bytes=fetch.MIN_JSON_BYTES)
        self.assertEqual(source.calls, 1)
        self.assertEqual(self.pauses, [])
        self.assertIn("did not return JSON", str(caught.exception))

    def test_a_response_that_is_not_a_200_is_reported_without_asking_again(self) -> None:
        """Opened, but not the page: a redirect left unfollowed, for instance."""
        source = self.source(_Response(BIG_PAGE, status=302))
        with self.assertRaises(fetch.FetchError) as caught:
            self.read()
        self.assertEqual(source.calls, 1)
        self.assertEqual(self.pauses, [])
        self.assertIn("302", str(caught.exception))
