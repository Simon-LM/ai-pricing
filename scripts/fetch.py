"""Fetch a public pricing page. Nothing provider-specific lives here.

Shared by every provider's own scrape.py, so the "no credentials, ever" rule, the
"too short to be a real page" guard and the retry on a source that did not answer are
enforced once, not reimplemented per provider with a chance to drift.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Callable


class FetchError(Exception):
    """The page could not be retrieved. Callers turn this into their own error type."""


class TransientFetchError(FetchError):
    """The source did not answer *this time*.

    Kept apart from FetchError so that fetch_page can tell a source that was briefly
    unavailable from one that answered something unpublishable. Only the first kind is
    worth asking again: the second would answer the same way.
    """


USER_AGENT = "ai-pricing-bot/1 (+https://github.com/Simon-LM/ai-pricing)"
FETCH_TIMEOUT_SECONDS = 30

# Getting no answer is not the same as getting a bad one. A daily check is one sample of
# a service that is not always up: on 2026-11-30 OVH's catalog API answered HTTP 504 to
# the 05:06 run, the first failure in thirty runs, and that single missed sample left the
# block a week behind (an unchanged provider is only re-stamped on Mondays) and opened a
# failure issue. Asking twice more, seconds apart, turns that into a shrug.
#
# What is NOT retried is just as deliberate: a 4xx, a body under the floor and a body
# that is not JSON are answers -- about the source's content, or about our own request --
# and a second identical read would only delay a report nobody should miss.
RETRY_ATTEMPTS = 3
RETRY_PAUSE_SECONDS = 5

# Both are replaced in tests: a retry test must not open a socket, nor take 15 seconds.
# Declared as callables so that a stand-in can be assigned without a type: ignore.
OPEN: Callable[..., Any] = urllib.request.urlopen
SLEEP: Callable[[float], None] = time.sleep

# Below this, the response is not a pricing page -- it is an error page, a consent
# wall, or a redirect stub. Fail rather than parse it and find nothing.
MIN_PAGE_BYTES = 10_000

# A JSON endpoint's whole body is data, so it is legitimately far smaller than a
# marketing page. The 10 kB floor above would reject a perfectly good response.
MIN_JSON_BYTES = 100

# The shapes a source comes in, and what each implies for the request. A source
# is declared once, in its provider's mapping.json, rather than each scraper guessing
# from the URL: `html` is the fail-safe default, because reading a JSON endpoint as a
# page fails loudly on the size floor instead of quietly accepting a wrong answer.
#
# Both JSON endpoints this repository reads happen to ignore `Accept` today and serve
# JSON either way, so this is hardening rather than a fix for a live fault. What it
# removes is the pair of assumptions underneath that luck: that a server will keep
# ignoring a header asking it for HTML, and that a data endpoint's answer will always
# be bigger than a marketing page's.
SOURCE_FORMATS: dict[str, dict[str, Any]] = {
    "html": {"accept": "text/html", "min_bytes": MIN_PAGE_BYTES},
    "json": {"accept": "application/json", "min_bytes": MIN_JSON_BYTES},
    # A documentation page served as Markdown: a page all the same, with a page's floor.
    # OpenAI publishes one beside each of its docs pages (append `.md` to the URL).
    "markdown": {"accept": "text/markdown", "min_bytes": MIN_PAGE_BYTES},
}


def _status_error(url: str, status: int) -> FetchError:
    """A 5xx is the server saying "not now"; any other status is an answer.

    The distinction is the whole retry policy, in one place: 500-599 is the source
    telling us it is unwell, and it may well have recovered by the next read, while a
    4xx is about the request itself and will read the same way three times over.
    """
    message = f"{url} returned HTTP {status}"
    if 500 <= status <= 599:
        return TransientFetchError(message)
    return FetchError(message)


def _read_once(url: str, *, min_bytes: int, accept: str) -> str:
    """One GET. Raises TransientFetchError when the source did not answer, FetchError
    when it answered with something unpublishable."""
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": accept}
    )
    try:
        with OPEN(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            if response.status != 200:
                raise _status_error(url, response.status)
            charset = response.headers.get_content_charset() or "utf-8"
            body = response.read().decode(charset, errors="replace")
    except urllib.error.HTTPError as exc:
        raise _status_error(url, exc.code) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TransientFetchError(f"{url} could not be fetched: {exc}") from exc

    if len(body) < min_bytes:
        raise FetchError(
            f"{url} returned only {len(body)} characters, too short to be the pricing "
            f"page. Probably an error or consent page."
        )
    return body


def fetch_page(url: str, *, min_bytes: int = MIN_PAGE_BYTES, accept: str = "text/html") -> str:
    """GET a public page. No credentials of any kind are sent, ever.

    A source that does not answer is asked again, up to RETRY_ATTEMPTS reads separated
    by a growing pause, so that one 5xx or one timeout does not cost a whole day's
    check. A source that answers something unpublishable is reported on the spot: the
    raise below is not reached, and the caller hears about it once.
    """
    errors: list[str] = []
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            return _read_once(url, min_bytes=min_bytes, accept=accept)
        except TransientFetchError as exc:
            errors.append(str(exc))
            if attempt < RETRY_ATTEMPTS:
                SLEEP(RETRY_PAUSE_SECONDS * attempt)
    raise FetchError(
        f"the source did not answer on any of {RETRY_ATTEMPTS} reads: {errors[-1]}"
    )


def fetch_json(url: str, *, min_bytes: int = MIN_JSON_BYTES) -> Any:
    """GET a public JSON endpoint. No credentials of any kind are sent, ever.

    Returns whatever the endpoint parses to, asserting nothing about its shape --
    a caller that needs a particular structure checks for it itself. Raises
    FetchError, not a JSON error, so a caller has one failure type to handle
    whether the endpoint was unreachable or answered with something that is not
    JSON at all.
    """
    body = fetch_page(url, min_bytes=min_bytes, accept=SOURCE_FORMATS["json"]["accept"])
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise FetchError(f"{url} did not return JSON: {exc}") from exc
