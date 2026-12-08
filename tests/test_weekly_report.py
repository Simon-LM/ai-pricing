"""Tests for the Monday receipt.

Standard library only: `python3 -m unittest discover tests`.

The thing being tested is a claim, not a computation: "every provider was refreshed".
It has to be false when it is false -- a report that says all is well whatever the
file says would be worse than no report, because it would replace silence, which is
at least honest, with a reassurance nobody should trust.

Deliberately synthetic documents, like tests/test_pricing_validate.py: this file must
keep working unchanged as providers are added, so it never names a real one.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
# The repository root too, so `tests.published` resolves both under
# `unittest discover` and when this file is run directly as a script.
sys.path.insert(0, str(REPO_ROOT))

import pricing_validate as validate  # noqa: E402
import weekly_report  # noqa: E402
from pricing_validate import JSONDict  # noqa: E402
from tests.published import published_file  # noqa: E402

NOW = "2026-08-17T08:00:00Z"
# Not REPO_ROOT / "pricing.json": a refresh points this at the candidate it is
# about to commit, so Monday's report is proven against the bytes about to be
# published rather than the ones being replaced.
PRICING_JSON = published_file()


def block(checked_utc: str, models: JSONDict | None = None) -> JSONDict:
    return {
        "checked_utc": checked_utc,
        "updated": checked_utc[:10],
        "source": "https://example.invalid/pricing",
        "currency": "USD",
        "models": models or {"some-model": {"in_per_mtok": 1.0, "display_name": "Some Model"}},
    }


class ReportTestCase(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.out_dir = self.tmp / "out"
        self.current = self.tmp / "pricing.json"

    def run_report(self, **providers: JSONDict) -> tuple[int, str]:
        doc = {"schema_version": validate.SCHEMA_VERSION, "providers": providers}
        validate.validate_document(doc)
        self.current.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")

        argv = ["--out-dir", str(self.out_dir), "--current", str(self.current), "--now", NOW]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = weekly_report.main(argv)
        return code, out.getvalue()

    def title(self) -> str:
        return (self.out_dir / "report-title.txt").read_text(encoding="utf-8").strip()

    def body(self) -> str:
        return (self.out_dir / "report-body.md").read_text(encoding="utf-8")


class TestEverythingFine(ReportTestCase):
    def test_all_fresh_says_so(self) -> None:
        code, _ = self.run_report(
            acme=block("2026-08-17T04:00:00Z"), beta=block("2026-08-17T07:00:00Z")
        )
        self.assertEqual(code, 0)
        self.assertIn("all providers refreshed", self.title())
        self.assertIn("Nothing needs doing", self.body())

    def test_the_report_names_every_provider(self) -> None:
        """A receipt that silently skipped a provider would be exactly the failure it
        exists to catch."""
        self.run_report(acme=block("2026-08-17T04:00:00Z"), beta=block("2026-08-17T07:00:00Z"))
        self.assertIn("| acme |", self.body())
        self.assertIn("| beta |", self.body())

    def test_a_stamp_just_inside_the_window_is_still_fresh(self) -> None:
        self.run_report(acme=block("2026-08-16T09:00:00Z"))
        self.assertIn("all providers refreshed", self.title())


class TestSomethingStale(ReportTestCase):
    def test_a_stale_provider_is_named_in_the_title(self) -> None:
        """The title is what lands in the email subject line, so the bad news has to be
        in it -- a subject that reads the same either way trains the reader to skip it."""
        code, _ = self.run_report(
            acme=block("2026-08-17T04:00:00Z"), beta=block("2026-07-01T05:00:00Z")
        )
        self.assertEqual(code, 0)
        self.assertIn("NOT refreshed", self.title())
        self.assertIn("beta did not refresh", self.body())

    def test_a_stamp_just_outside_the_window_is_stale(self) -> None:
        self.run_report(acme=block("2026-08-16T07:00:00Z"))
        self.assertIn("NOT refreshed", self.title())

    def test_one_stale_provider_is_reported_in_the_singular(self) -> None:
        """"1 provider(s)" and "1 days old" are how a reader learns to distrust the rest
        of the sentence. This text is an email subject line, not a log line."""
        self.run_report(acme=block("2026-08-16T07:00:00Z"))
        self.assertIn("1 provider NOT refreshed", self.title())
        self.assertIn("Its workflow did not run", self.body())
        self.assertNotIn("days old", self.body())
        self.assertIn("hours old", self.body())

    def test_several_stale_providers_are_reported_in_the_plural(self) -> None:
        self.run_report(
            acme=block("2026-07-01T05:00:00Z"), beta=block("2026-07-01T05:00:00Z")
        )
        self.assertIn("2 providers NOT refreshed", self.title())
        self.assertIn("Their workflows did not run", self.body())
        self.assertIn("47 days old", self.body())

    def test_a_working_provider_is_not_dragged_down_with_it(self) -> None:
        self.run_report(acme=block("2026-08-17T04:00:00Z"), beta=block("2026-07-01T05:00:00Z"))
        body = self.body()
        self.assertIn("| acme | yes |", body)
        self.assertIn("**NO", body)


class TestARefreshThatNoLongerRunsIsNotCalledStale(ReportTestCase):
    """Since 2026-11-25 Hugging Face's daily cron is gone (DISABLED_REFRESHES) and its
    stamp stands still on purpose -- but the receipt went on reading that as a provider
    that did not refresh, and emailed about it every Monday. An alarm about a silence the
    file asks for is how a receipt stops being read.

    So a provider whose refresh no longer runs is reported without a verdict: named,
    counted, listed, and never counted stale. The set is patched with a name no real
    provider has, so this file keeps working as providers come and go.
    """

    def setUp(self) -> None:
        super().setUp()
        original = weekly_report.DISABLED_REFRESHES
        weekly_report.DISABLED_REFRESHES = {"acme"}
        self.addCleanup(setattr, weekly_report, "DISABLED_REFRESHES", original)

    def test_a_frozen_stamp_is_not_reported_as_stale(self) -> None:
        self.run_report(acme=block("2026-07-01T05:00:00Z"), beta=block("2026-08-17T04:00:00Z"))
        self.assertIn("all providers refreshed", self.title())
        self.assertNotIn("NOT refreshed", self.title())

    def test_its_row_says_why_in_place_of_a_verdict(self) -> None:
        self.run_report(acme=block("2026-07-01T05:00:00Z"))
        body = self.body()
        self.assertIn("| acme | manual only |", body)
        self.assertIn("no longer refreshed on a schedule", body)
        # No age is quoted for it at all: the staleness arithmetic never runs.
        self.assertNotIn("days old", body)
        self.assertNotIn("hours old", body)

    def test_it_is_still_named_and_still_counted(self) -> None:
        """A receipt that stopped naming it would hide a provider that is still published,
        which is the failure this report exists to catch."""
        self.run_report(acme=block("2026-07-01T05:00:00Z"), beta=block("2026-08-17T04:00:00Z"))
        body = self.body()
        self.assertIn("| acme |", body)
        self.assertIn("| beta | yes |", body)
        self.assertIn("2 entries published in total.", body)

    def test_a_scheduled_provider_is_still_called_out(self) -> None:
        """The exception must not spread: only the named provider is exempt."""
        self.run_report(acme=block("2026-07-01T05:00:00Z"), beta=block("2026-07-01T05:00:00Z"))
        self.assertIn("1 provider NOT refreshed", self.title())
        self.assertIn("beta did not refresh on schedule", self.body())


class TestAbsentEntriesAreListed(ReportTestCase):
    def test_they_get_their_own_section_with_dates(self) -> None:
        """Someone reading the weekly mail is the person most likely to still be calling
        a model that went away, so the report says which ones and since when."""
        self.run_report(
            acme=block(
                "2026-08-17T04:00:00Z",
                {
                    "live-model": {"in_per_mtok": 1.0, "display_name": "Live"},
                    "gone-model": {
                        "in_per_mtok": 2.0,
                        "display_name": "Gone",
                        "absent_since": "2026-08-10",
                    },
                },
            )
        )
        body = self.body()
        self.assertIn("No longer offered", body)
        self.assertIn("`gone-model` — absent since 2026-08-10", body)
        self.assertNotIn("`live-model`", body)

    def test_no_section_when_nothing_is_absent(self) -> None:
        self.run_report(acme=block("2026-08-17T04:00:00Z"))
        self.assertNotIn("No longer offered", self.body())


class TestUnpricedEntriesAreListed(ReportTestCase):
    """The report exists so a human learns what changed without going to look. An
    entry the source still sells but has stopped pricing is exactly that kind of
    change, and it was invisible here until 2026-09-14."""

    def test_they_get_their_own_section_with_dates(self) -> None:
        self.run_report(
            acme=block(
                "2026-08-17T04:00:00Z",
                {
                    "live-model": {"in_per_mtok": 1.0, "display_name": "Live"},
                    "quiet-model": {
                        "in_per_mtok": 2.0,
                        "display_name": "Quiet",
                        "unpriced_since": "2026-08-12",
                    },
                },
            )
        )
        body = self.body()
        self.assertIn("Still sold, with no price stated", body)
        self.assertIn("`quiet-model` — unpriced since 2026-08-12", body)
        self.assertNotIn("`live-model`", body)

    def test_an_entry_that_never_had_a_price_is_listed_too(self) -> None:
        """The harder half: nothing about the entry says "price" at all, so a listing
        built by looking for price fields would miss it entirely."""
        self.run_report(
            acme=block(
                "2026-08-17T04:00:00Z",
                {"never-priced": {"display_name": "Never", "unpriced_since": "2026-08-12"}},
            )
        )
        self.assertIn("`never-priced` — unpriced since 2026-08-12", self.body())

    def test_it_is_counted_separately_from_absent(self) -> None:
        """Two different states, and conflating them in the table would tell a reader
        a model is gone when it is still on sale."""
        self.run_report(
            acme=block(
                "2026-08-17T04:00:00Z",
                {
                    "gone": {"in_per_mtok": 1.0, "display_name": "G", "absent_since": "2026-08-10"},
                    "quiet": {"in_per_mtok": 2.0, "display_name": "Q", "unpriced_since": "2026-08-12"},
                },
            )
        )
        body = self.body()
        self.assertIn("| entries | absent | unpriced |", body)
        self.assertIn("| 2 | 1 | 1 |", body)

    def test_no_section_when_everything_has_a_price(self) -> None:
        self.run_report(acme=block("2026-08-17T04:00:00Z"))
        self.assertNotIn("Still sold, with no price stated", self.body())


class TestCorruptInput(ReportTestCase):
    def test_an_invalid_published_file_fails_loudly(self) -> None:
        """More urgent than any staleness this script came to measure: the invalid file
        is the one consumers are reading right now."""
        self.current.write_text(json.dumps({"schema_version": 999, "providers": {}}), encoding="utf-8")
        argv = ["--out-dir", str(self.out_dir), "--current", str(self.current), "--now", NOW]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = weekly_report.main(argv)
        self.assertEqual(code, 1)
        self.assertIn("pricing.json is invalid", err.getvalue())


class TestAgainstTheRealFile(unittest.TestCase):
    def test_the_committed_file_produces_a_report(self) -> None:
        """Cheap end-to-end guard: the script reads the real schema, not a shape only
        these tests build."""
        doc = json.loads(PRICING_JSON.read_text(encoding="utf-8"))
        checked = max(b["checked_utc"] for b in doc["providers"].values())
        import datetime as dt

        now = dt.datetime.strptime(checked, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        all_fresh, title, body = weekly_report.build_report(doc, now)

        self.assertTrue(title)
        for provider_id in doc["providers"]:
            self.assertIn(f"| {provider_id} |", body)
        for provider_id in weekly_report.DISABLED_REFRESHES:
            self.assertIn(
                f"| {provider_id} | manual only |",
                body,
                "a provider whose refresh no longer runs has to be named as unchecked "
                "rather than as late, and has to be named at all.",
            )


if __name__ == "__main__":
    unittest.main()
