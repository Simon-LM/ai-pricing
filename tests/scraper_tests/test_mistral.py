"""Tests for the Mistral scraper, and for what happens when things break.

Standard library only: `python3 -m unittest discover tests`.

Every scenario asserts the same thing at the end, through `assert_current_untouched`:
pricing.json is byte-for-byte what it was. That is the property the whole design
exists to protect -- a stale price whose date the user can see is far better than a
wrong one they cannot.

This provider reads THREE PAGES: docs.mistral.ai for the models, the batch API page for
one sentence, and the API pricing page, whose Voice Agents table the page no longer
carries (see `TestVoiceAgents`).
Models come from docs.mistral.ai, which states a machine-readable model object per model:
its name, the ids to call, a `status` and a `pricing` list with the unit on each row. The
batch API page is read for one sentence -- the discount Mistral states on batch calls --
and the batch figures every entry carries are worked out from it rather than read off it,
which each entry says in `batch_derived`. The billable non-models used to come from
mistral.ai/pricing/api, once the only place they were priced; Mistral retired that page
in October 2026 and nothing states a product price any more. The products stay published
from the mapping's hand-held `products` list, sold-but-unpriced, with the last prices
observed kept beside the marker -- and the scraper does not read any page for them at all.

Every scenario runs against committed fixtures through `--offline`, which serves each
URL from disk and refuses any URL the manifest does not name. A test that forgets a
fixture therefore fails loudly instead of quietly reaching the network and passing for
the wrong reason.

This provider also has an OPTIONAL second source, read only when MISTRAL_API_KEY is set:
Mistral's own model list, which states no price and so decides the inventory and never a
figure. `TestApiModelList` covers it, and covers the guard-rail that matters most -- a
request that did not answer contributes nothing at all. Everything else in this file
describes the key-free run, which is the run the environment must be in for them to mean
what they say, so the base class takes the variable out of it.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
# The repository root too, so `tests.published` resolves both under
# `unittest discover` and when this file is run directly as a script.
sys.path.insert(0, str(REPO_ROOT))

# Imported via the providers.mistral package, not a flat `import scrape` off a
# directly-inserted directory: OVH's scraper is also a module literally named
# scrape.py, and a flat import would collide in sys.modules the moment both test
# files run in the same process (as `unittest discover` does) -- whichever loads
# first wins the name, and the other file silently gets the wrong module.
from providers.mistral import scrape  # noqa: E402
import pricing_validate as validate  # noqa: E402
from pricing_validate import JSONDict  # noqa: E402
from tests.published import (  # noqa: E402
    assert_price_fields_are_producible,
    published_file,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "mistral"

# The scrape scenarios compare the fixtures against a baseline pinned to that same
# capture, never against the live pricing.json. Otherwise every genuine price change
# would fail the test suite until somebody re-captured the fixtures, which would put
# friction on exactly the path that must stay quick: a price correction reaching
# consumers. The two only move together when the fixtures are deliberately re-captured.
BASELINE_JSON = FIXTURES / "baseline.json"

# Not REPO_ROOT / "pricing.json": a refresh points this at the candidate it is
# about to commit, so these checks run on the bytes about to be published.
PRICING_JSON = published_file()
MAPPING_JSON = REPO_ROOT / "scripts" / "providers" / "mistral" / "mapping.json"

FIXED_NOW = "2026-08-18T04:00:00Z"

DOCS_INDEX = "https://docs.mistral.ai/models"
PRICING_PAGE = "https://mistral.ai/pricing/api"

# The batch API page, read for one sentence: the discount every `_batch` figure in the
# block is worked out from. Nothing else on it is read, and nothing else is read for it.
BATCH_DOCS = "https://docs.mistral.ai/inference/batch-processing"

# The API pricing page, read for one table: the Voice Agents API's prices per minute of
# conversation, which no model page states. Its other sections list the models by
# family, already priced on the model pages, and are not read.
API_PRICING = "https://docs.mistral.ai/inference/pricing"

# The optional second source: a trimmed capture of GET
# https://api.mistral.ai/v1/models, the list Mistral's own API serves. Read only when
# MISTRAL_API_KEY is set, and read from this file by `--offline-api` so that a test
# exercises the real read path without opening a socket. It is a faithful subset of the
# capture, envelope and all: eight models, not the sixty-two the endpoint served -- which
# is why the union below it has an inventory to correct, and asserts as precisely as it
# does.
API_PAYLOAD = "models_api.json"

# What an entry's `batch_derived` says. Matched as a pattern rather than compared to a
# literal so that the rate is read from the figure and not from the wording. Two forms:
# one for a run that read the rate off the page, one for a run that could not and fell
# back on the rate the block records. A consumer tells them apart by exactly this.
BATCH_MARKER = re.compile(
    r"^(?P<percent>\d+(?:\.\d+)?)% off the stated rate, "
    r"(?:as Mistral's batch API documentation states"
    r"|the rate Mistral last stated: this run could not confirm it against the batch API page)$"
)


def mutate(source: str, old: str, new: str, expected_count: int | None = 1) -> str:
    """Replace `old` with `new`, checking first that there was something to replace.

    `expected_count` is an exact number where uniqueness is the point of the test --
    a price mutation that silently hit two rows would prove nothing. Pass None for
    structural mutations that sweep a whole page, where the count is incidental; those
    still refuse to run against zero matches, which is the failure that would leave a
    test testing nothing.
    """
    found = source.count(old)
    if found == 0 or (expected_count is not None and found != expected_count):
        raise AssertionError(
            f"fixture drift: expected {expected_count or 'at least one'} occurrence(s) of "
            f"{old!r}, found {found}. Re-capture the fixtures under tests/fixtures/mistral/."
        )
    return source.replace(old, new)


class ScrapeTestCase(unittest.TestCase):
    """Base class: each test gets its own copy of every fixture, free to mutate."""

    maxDiff = None

    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

        # Every scenario in this file but TestApiModelList describes the key-free run, and
        # the variable is what decides whether the API is read at all: left in the
        # environment of the machine running these tests, an unrelated Mistral key would
        # send them to the network and make them pass or fail by what it answers. So it is
        # taken out here, through the environment rather than around it, and put back with
        # the rest of the environment when the test ends.
        self._env = mock.patch.dict(os.environ)
        self._env.start()
        self.addCleanup(self._env.stop)
        os.environ.pop(scrape.API_KEY_ENV, None)

        self.sources = self.tmp / "sources"
        shutil.copytree(FIXTURES, self.sources)
        self.manifest = json.loads((self.sources / "offline.json").read_text(encoding="utf-8"))

        self.out_dir = self.tmp / "out"
        self.current = self.tmp / "pricing.json"
        shutil.copy2(BASELINE_JSON, self.current)
        self.current_bytes = self.current.read_bytes()

    # -- fixture helpers -----------------------------------------------------------

    def path_for(self, url: str) -> Path:
        return self.sources / self.manifest[url]

    def edit(self, url: str, old: str, new: str, expected_count: int | None = 1) -> None:
        """Rewrite one served fixture in place."""
        path = self.path_for(url)
        path.write_text(
            mutate(path.read_text(encoding="utf-8"), old, new, expected_count), encoding="utf-8"
        )

    def docs_url(self, slug: str) -> str:
        return f"https://docs.mistral.ai/models/{slug}"

    def withdraw_from_index(self, slug: str) -> None:
        """Remove one model's card from the docs index, as if Mistral had retired it."""
        index = self.path_for(DOCS_INDEX)
        text = index.read_text(encoding="utf-8")
        kept = [line for line in text.splitlines() if f'href="/models/{slug}"' not in line]
        self.assertEqual(len(kept), len(text.splitlines()) - 1, f"{slug} is not one line of the index")
        index.write_text("\n".join(kept) + "\n", encoding="utf-8")

    def without_markers(self) -> None:
        """Rewind the products to the state they were in before their page retired.

        The baseline already carries them `unpriced_since` -- it is recaptured to the
        world the fixtures describe -- so a test of the transition itself starts by
        taking the marker back off, as if the file had last been written before
        October 2026.
        """
        doc = json.loads(self.current_bytes)
        for entry in doc["providers"]["mistral"]["models"].values():
            if entry.get("kind") == "product":
                entry.pop("unpriced_since", None)
        self.current.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        self.current_bytes = self.current.read_bytes()

    # -- running -------------------------------------------------------------------

    def run_scrape(self, now: str = FIXED_NOW, api: str | None = None) -> tuple[int, str, str]:
        """Run the script end to end against the (possibly mutated) fixtures.

        `api` is where `--offline-api` points: a path to a payload standing in for the
        API's answer. Left None the flag is not passed at all, which is the ordinary
        key-free run every other test in this file describes.
        """
        argv = [
            "--out-dir", str(self.out_dir),
            "--current", str(self.current),
            "--mapping", str(MAPPING_JSON),
            "--offline", str(self.sources / "offline.json"),
            "--now", now,
        ]
        if api is not None:
            argv += ["--offline-api", api]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = scrape.main(argv)
        return code, out.getvalue(), err.getvalue()

    # -- assertions ----------------------------------------------------------------

    def assert_current_untouched(self) -> None:
        self.assertEqual(
            self.current.read_bytes(),
            self.current_bytes,
            "pricing.json was modified -- the scraper must never write it",
        )

    def assert_failed(self, code: int, stderr: str, *expected_fragments: str) -> None:
        self.assertEqual(code, 1, f"expected a failing exit code, got {code}")
        self.assertFalse((self.out_dir / "stamped.json").exists(), "published a stamp on failure")
        self.assertFalse((self.out_dir / "updated.json").exists(), "published figures on failure")
        self.assertTrue((self.out_dir / "error.txt").exists(), "failed without reporting why")
        for fragment in expected_fragments:
            self.assertIn(fragment, stderr)
        self.assert_current_untouched()

    def candidate(self, name: str) -> JSONDict:
        return json.loads((self.out_dir / name).read_text(encoding="utf-8"))

    def candidate_block(self, name: str) -> JSONDict:
        return self.candidate(name)["providers"]["mistral"]

    def models(self, name: str = "updated.json") -> JSONDict:
        return self.candidate_block(name)["models"]

    def notes(self) -> str:
        return (self.out_dir / "notes.txt").read_text(encoding="utf-8")

    def unconfirmed(self) -> str:
        return (self.out_dir / "unconfirmed.txt").read_text(encoding="utf-8")


# ======================================================================================
# Outcome 1: figures unchanged
# ======================================================================================


class TestUnchanged(ScrapeTestCase):
    def test_unchanged_stamps_the_block_and_publishes_nothing_new(self) -> None:
        code, stdout, _ = self.run_scrape()

        self.assertEqual(code, 0)
        self.assertIn("unchanged", stdout)
        self.assertFalse((self.out_dir / "updated.json").exists())

        stamped = self.candidate_block("stamped.json")
        published = json.loads(self.current_bytes)["providers"]["mistral"]

        self.assertEqual(stamped["checked_utc"], FIXED_NOW, "checked_utc was not refreshed")
        self.assertEqual(stamped["updated"], published["updated"], "updated moved with no figure")
        self.assertEqual(stamped["models"], published["models"])
        self.assert_current_untouched()

    def test_the_source_field_names_the_docs_site(self) -> None:
        """Consumers follow `source` to check a figure by hand, so it has to point at
        where the figures actually come from."""
        self.run_scrape()
        self.assertEqual(self.candidate_block("stamped.json")["source"], DOCS_INDEX)

    def test_models_come_from_the_docs_site(self) -> None:
        self.run_scrape()
        models = self.models("stamped.json")
        self.assertEqual(models["mistral medium 3.5"]["in_per_mtok"], 1.5)
        self.assertEqual(models["mistral medium 3.5"]["out_per_mtok"], 7.5)
        self.assertNotIn("kind", models["mistral medium 3.5"], "a model is not a product")

    def test_the_models_the_pricing_page_omits_are_published(self) -> None:
        """The reason this provider reads the docs site and not the pricing page: that
        page showed no card for any of these three, and Mistral sells all of them."""
        models = self.models("stamped.json") if not self.run_scrape()[0] else {}
        self.assertEqual(models["ocr 4.0"]["per_1k_pages"], 4.0)
        self.assertEqual(models["ocr 3"]["per_1k_pages"], 2.0)
        self.assertIs(models["leanstral 1.5"]["free"], True)

    def test_one_model_priced_twice_in_the_same_unit_keeps_both_figures(self) -> None:
        """OCR bills annotated pages at a higher rate than plain ones. Two per-1000-page
        prices on one model, which is why annotated pages have a field of their own --
        an entry has one of each field, and dropping either would understate a bill."""
        self.run_scrape()
        entry = self.models("stamped.json")["ocr 4.1"]
        self.assertEqual(entry["per_1k_pages"], 4.0)
        self.assertEqual(entry["per_1k_annotated_pages"], 5.0)

    def test_a_cached_input_price_is_published_under_its_own_field(self) -> None:
        """GLM 5.2 states two figures denominated '/M Tokens' on the input side, and only
        their labels tell them apart. Folding the cached rate into in_per_mtok would
        understate every ordinary input token by a factor of ten."""
        self.run_scrape()
        entry = self.models("stamped.json")["z.ai glm 5.2"]
        self.assertEqual(entry["in_per_mtok"], 1.4)
        self.assertEqual(entry["cache_read_per_mtok"], 0.14)
        self.assertEqual(entry["out_per_mtok"], 4.4)

    def test_a_model_billed_in_two_units_keeps_both(self) -> None:
        """Voxtral Small is billed per minute of audio AND per million tokens of text.
        Code that assumes one unit per model truncates it, and the truncation is silent."""
        self.run_scrape()
        entry = self.models("stamped.json")["voxtral small"]
        self.assertEqual(entry["per_audio_minute"], 0.004)
        self.assertEqual(entry["in_per_mtok"], 0.1)
        self.assertEqual(entry["out_per_mtok"], 0.4)

    def test_a_free_model_is_published_free_and_never_as_zero(self) -> None:
        """This source says `free` in the data, so it is taken as said rather than
        inferred from a figure of 0 -- which is also what a broken parser reads."""
        self.run_scrape()
        entry = self.models("stamped.json")["leanstral 1.5"]
        self.assertIs(entry["free"], True)
        self.assertEqual([k for k in entry if k in validate.KNOWN_PRICE_FIELDS], [])

    def test_an_unbilled_side_is_simply_absent(self) -> None:
        """Voxtral TTS charges for the audio it generates and nothing for the text it is
        given. The zero on the input side is not published -- there is no price -- and
        the model is not free either."""
        self.run_scrape()
        entry = self.models("stamped.json")["voxtral tts"]
        self.assertEqual(entry["per_mchars"], 16.0)
        self.assertNotIn("free", entry)

    def test_models_publish_the_identifiers_a_caller_passes(self) -> None:
        """The reason for reading the docs site rather than only the pricing page's card
        names: the pages state what to actually call, and the pricing page never did."""
        self.run_scrape()
        models = self.models("stamped.json")
        self.assertEqual(
            models["ocr 4.1"]["api_ids"], ["mistral-ocr-4-1", "mistral-ocr-4", "mistral-ocr-latest"]
        )
        self.assertEqual(models["mistral medium 3.5"]["api_ids"][0], "mistral-medium-3-5")

    def test_the_identifier_order_the_source_gives_is_kept(self) -> None:
        """Most specific first, moving alias last. Sorting them would destroy the only
        thing telling a consumer which one is safe to pin a price to."""
        self.run_scrape()
        ids = self.models("stamped.json")["mistral medium 3.5"]["api_ids"]
        self.assertEqual(ids, ["mistral-medium-3-5", "mistral-medium-3", "mistral-medium-latest"])

    def test_products_carry_no_identifier_because_there_is_nothing_to_call(self) -> None:
        self.run_scrape()
        self.assertNotIn("api_ids", self.models("stamped.json")["web search"])

    def test_a_model_whose_page_states_no_identifier_is_still_priced_and_reported(self) -> None:
        """A missing identifier is not a reason to withhold a correct price -- but a
        consumer has nothing to call, so it is worth a human's attention."""
        self.edit(self.docs_url("ocr-4-1"), '\\"modelIds\\":', '\\"modelIDX\\":', expected_count=None)
        code, _, _ = self.run_scrape()
        self.assertEqual(code, 0)
        entry = self.models()["ocr 4.1"]
        self.assertEqual(entry["per_1k_pages"], 4.0)
        self.assertNotIn("api_ids", entry)
        self.assertIn("no callable identifier", self.notes())

    def test_an_identifier_gap_already_published_is_not_reported_twice(self) -> None:
        """The second run sees the same missing id in the published block: no new note."""
        self.edit(self.docs_url("ocr-4-1"), '\\"modelIds\\":', '\\"modelIDX\\":', expected_count=None)
        code, _, _ = self.run_scrape()
        self.assertEqual(code, 0)
        self.assertIn("no callable identifier", self.notes())

        self.current.write_bytes((self.out_dir / "updated.json").read_bytes())
        self.current_bytes = self.current.read_bytes()
        self.out_dir = self.tmp / "second-run"
        code, _, _ = self.run_scrape()
        self.assertEqual(code, 0)
        self.assertNotIn("no callable identifier", self.notes())

    def test_a_retirement_already_passed_does_not_claim_a_published_price(self) -> None:
        """A never-published retired model must not produce a misleading price note."""
        published = json.loads(self.current_bytes)
        published["providers"]["mistral"]["models"].pop("mistral large 2.1", None)
        self.current.write_text(json.dumps(published, indent=2) + "\n", encoding="utf-8")
        self.current_bytes = self.current.read_bytes()
        self.edit("https://docs.mistral.ai/models/mistral-large-2-1-24-11", '\\"modelIds\\":', '\\"modelIDX\\":', expected_count=None)

        code, _, _ = self.run_scrape()
        self.assertEqual(code, 0)
        self.assertNotIn("mistral large 2.1", self.models("stamped.json"))
        self.assertNotIn("no callable identifier", self.notes())
        self.assertNotIn("mistral large 2.1", self.notes())

    def test_the_products_are_published_unpriced_with_the_prices_last_observed(self) -> None:
        """The page that used to state these figures was retired in 2026-10 and is not
        read any more. The figures beside the marker are the last ones actually
        observed: kept so a consumer has something to reason with, and marked because
        the source no longer stands behind them."""
        self.run_scrape()
        entry = self.models("stamped.json")["web search"]
        self.assertEqual(entry["per_1k_calls"], 30.0)
        self.assertEqual(entry["kind"], "product")
        self.assertEqual(entry["unpriced_since"], FIXED_NOW[:10])

    def test_every_current_model_on_the_index_reaches_the_output(self) -> None:
        """There is no list to reconcile: every model the index lists and prices is
        published. One dropping out between the source and the file is the failure mode
        this repository must not have. Shieldstral is listed and states no price at all;
        Mistral Small 3.1 is a row of the deprecated-models table whose page marks it
        retired, so it too has nothing to publish. Mistral Large 2.1 is published by
        nobody either, for the third reason: the withdrawal day its page names had already
        passed when the page was captured, and an announced day that has passed is the day
        the entry leaves the file (see `TestAnnouncedWithdrawalPassed`)."""
        self.run_scrape()
        published = set(self.models("stamped.json"))
        index = scrape.parse_index(self.path_for(DOCS_INDEX).read_text(encoding="utf-8"))
        self.assertEqual(
            {n.lower() for n in index.values()} - published,
            {"shieldstral 1.0", "mistral small 3.1", "mistral large 2.1"},
        )

    def test_other_providers_blocks_are_never_touched(self) -> None:
        """The entire reason pricing.json nests under providers.<name>: a run that
        scrapes Mistral must carry any other provider's block through byte-for-byte,
        never read it, never rewrite it -- not even to reformat it."""
        doc = json.loads(self.current_bytes)
        doc["providers"]["acme"] = {
            "checked_utc": "2020-01-01T00:00:00Z",
            "updated": "2020-01-01",
            "source": "https://example.invalid",
            "currency": "JPY",
            "models": {"weird-model": {"in_per_mtok": 42.0, "display_name": "Weird"}},
        }
        self.current.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        self.current_bytes = self.current.read_bytes()

        self.run_scrape()

        providers = self.candidate("stamped.json")["providers"]
        self.assertEqual(providers["acme"], doc["providers"]["acme"])
        # Order matters too, not just value equality: a merge that rebuilt the providers
        # dict as "everyone else, then mistral" would leave every value equal while
        # turning ["mistral", "acme"] into ["acme", "mistral"], which shows up as the
        # whole acme block being removed-and-re-added in the diff a human reviews.
        self.assertEqual(list(providers), list(doc["providers"]))


# ======================================================================================
# Outcome 2: a figure changed
# ======================================================================================


class TestPriceChange(ScrapeTestCase):
    def test_a_model_price_change_produces_a_candidate_not_a_publication(self) -> None:
        self.edit(self.docs_url("mistral-medium-3-5-26-04"),
                  '\\"priceUsd\\":1.5', '\\"priceUsd\\":2.25')

        code, stdout, _ = self.run_scrape()

        self.assertEqual(code, 0)
        self.assertIn("changed", stdout)
        self.assertIn("mistral medium 3.5.in_per_mtok", stdout)

        updated = self.candidate_block("updated.json")
        self.assertEqual(updated["models"]["mistral medium 3.5"]["in_per_mtok"], 2.25)
        self.assertEqual(updated["checked_utc"], FIXED_NOW)
        self.assertEqual(updated["updated"], FIXED_NOW[:10], "updated must move with the figure")
        self.assertEqual(
            updated["models"]["mistral medium 3.5"]["out_per_mtok"], 7.5,
            "an unrelated figure was disturbed",
        )

        # The stamp is still produced: the keepalive commit happens on every run.
        stamped = self.candidate_block("stamped.json")
        self.assertEqual(stamped["models"], json.loads(self.current_bytes)["providers"]["mistral"]["models"])
        self.assert_current_untouched()

    def test_a_price_going_down_is_also_a_change(self) -> None:
        self.edit(self.docs_url("ocr-4-1"), '\\"priceUsd\\":4,', '\\"priceUsd\\":2,')
        code, stdout, _ = self.run_scrape()
        self.assertEqual(code, 0)
        self.assertIn("ocr 4.1.per_1k_pages", stdout)
        self.assertEqual(self.models()["ocr 4.1"]["per_1k_pages"], 2.0)
        self.assert_current_untouched()

    def test_a_renamed_model_publishes_the_new_name_and_keeps_the_old(self) -> None:
        """The key is the name the source states, so a rename is two facts at once: a
        model exists under a new name, and nothing answers to the old one. Both are
        published -- the new key with today's price, the old one frozen and dated."""
        self.edit(self.docs_url("ocr-4-1"), 'OCR 4.1', 'OCR 4.2', expected_count=None)

        code, _, _ = self.run_scrape()
        self.assertEqual(code, 0)

        models = self.models()
        self.assertEqual(models["ocr 4.2"]["per_1k_pages"], 4.0)
        self.assertNotIn("absent_since", models["ocr 4.2"])
        self.assertEqual(models["ocr 4.1"]["absent_since"], FIXED_NOW[:10])
        self.assertEqual(models["ocr 4.1"]["per_1k_pages"], 4.0)
        self.assertIn("no longer offered", self.notes())
        self.assert_current_untouched()


# ======================================================================================
# A model that goes away
# ======================================================================================


class TestWithdrawnModel(ScrapeTestCase):
    """This is the case that used to fail the whole job, blocking correct prices for
    everything else until a human edited a list."""

    SLUG = "codestral-25-08"

    def test_it_is_kept_with_its_last_prices_and_a_date(self) -> None:
        self.withdraw_from_index(self.SLUG)
        code, _, _ = self.run_scrape()
        self.assertEqual(code, 0)

        entry = self.models()["codestral"]
        published = json.loads(self.current_bytes)["providers"]["mistral"]["models"]["codestral"]
        self.assertEqual(entry["absent_since"], FIXED_NOW[:10])
        self.assertEqual(entry["in_per_mtok"], published["in_per_mtok"])
        self.assertEqual(entry["out_per_mtok"], published["out_per_mtok"])

    def test_a_model_marked_retired_is_treated_the_same_way(self) -> None:
        """Still linked from the index, but the page itself says it is retired. A price
        for something Mistral has withdrawn is not a current price."""
        self.edit(self.docs_url(self.SLUG), '\\"status\\":\\"ga\\"', '\\"status\\":\\"retired\\"',
                  expected_count=None)
        code, _, _ = self.run_scrape()
        self.assertEqual(code, 0)
        self.assertEqual(self.models()["codestral"]["absent_since"], FIXED_NOW[:10])

    def test_every_other_model_is_still_published(self) -> None:
        """The point of the whole design: one model going away is not a reason to
        withhold every other price. 28, not 29: Mistral Large 2.1 is not published at all,
        its announced withdrawal day having passed -- see `TestAnnouncedWithdrawalPassed`."""
        self.withdraw_from_index(self.SLUG)
        self.run_scrape()
        models = self.models()
        still_offered = [m for m in models if "absent_since" not in models[m]]
        self.assertEqual(len(still_offered), 28)
        self.assertEqual(models["mistral medium 3.5"]["in_per_mtok"], 1.5)

    def test_it_is_reported_once_and_not_again(self) -> None:
        """The run that first sees it gone says so. A run a week later, with the stamp
        already in place, says nothing: a channel that repeats itself gets muted, and
        this one has to still work the day something real happens."""
        self.withdraw_from_index(self.SLUG)
        self.run_scrape()
        self.assertIn("codestral", self.notes())
        self.assertIn("365 days", self.notes())

        self.current.write_text(
            (self.out_dir / "updated.json").read_text(encoding="utf-8"), encoding="utf-8"
        )
        self.current_bytes = self.current.read_bytes()
        code, stdout, _ = self.run_scrape(now="2026-08-25T04:00:00Z")

        self.assertEqual(code, 0)
        self.assertIn("unchanged", stdout)
        self.assertEqual(self.notes(), "", "the same disappearance was reported twice")

    def test_it_is_dropped_after_a_year_and_not_before(self) -> None:
        self.withdraw_from_index(self.SLUG)
        self.run_scrape()
        aged = json.loads((self.out_dir / "updated.json").read_text(encoding="utf-8"))
        aged["providers"]["mistral"]["models"]["codestral"]["absent_since"] = "2025-08-18"
        self.current.write_text(json.dumps(aged, indent=2) + "\n", encoding="utf-8")
        self.current_bytes = self.current.read_bytes()

        self.run_scrape(now="2026-08-17T04:00:00Z")
        self.assertIn("codestral", self.models("stamped.json"))

        code, _, _ = self.run_scrape(now="2026-08-19T04:00:00Z")
        self.assertEqual(code, 0)
        self.assertNotIn("codestral", self.models())
        self.assertIn("Dropped from the file", self.notes())

    def test_a_model_that_comes_back_loses_the_marker(self) -> None:
        self.withdraw_from_index(self.SLUG)
        self.run_scrape()
        self.current.write_text(
            (self.out_dir / "updated.json").read_text(encoding="utf-8"), encoding="utf-8"
        )
        self.current_bytes = self.current.read_bytes()

        # Restore the index, then run again.
        shutil.copy2(FIXTURES / "docs_index.html", self.path_for(DOCS_INDEX))
        code, _, _ = self.run_scrape(now="2026-08-25T04:00:00Z")

        self.assertEqual(code, 0)
        entry = self.models()["codestral"]
        self.assertNotIn("absent_since", entry)
        self.assertEqual(entry["in_per_mtok"], 0.3)
        self.assertIn("offered again", self.notes())


# ======================================================================================
# The announced withdrawal day, once it has passed
# ======================================================================================


class TestAnnouncedWithdrawalPassed(ScrapeTestCase):
    """Mistral states a withdrawal date and, more often than not, does not act on it: its
    own docs still list entries it says were withdrawn months earlier. The date it named
    is the one this file keeps, so the entry goes on that day rather than whenever
    Mistral gets round to the cleanup -- a model its vendor no longer stands behind must
    not sit in the file with a live price beside it.
    """

    NAME = "mistral large 2.1"
    SLUG = "mistral-large-2-1"

    def publish(self, retires_on: str) -> None:
        """Put the entry back in the file, as a run before this rule would have left it."""
        published = json.loads(self.current_bytes)
        published["providers"]["mistral"]["models"][self.NAME] = {
            "in_per_mtok": 2.0,
            "out_per_mtok": 6.0,
            "display_name": self.NAME,
            "api_ids": ["mistral-large-2411"],
            "deprecated": True,
            "deprecated_since": "2026-02-27",
            "retires_on": retires_on,
        }
        self.current.write_text(json.dumps(published, indent=2) + "\n", encoding="utf-8")
        self.current_bytes = self.current.read_bytes()

    def test_a_day_that_has_passed_takes_the_entry_out_and_says_so(self) -> None:
        self.publish("2026-05-31")
        code, _, _ = self.run_scrape()
        self.assertEqual(code, 0)
        self.assertNotIn(self.NAME, self.models())
        self.assertIn(self.NAME, self.notes())
        self.assertIn("2026-05-31", self.notes())

    def test_the_prices_go_with_it(self) -> None:
        """Nothing is kept beside a marker, unlike an absence: the entry is not in the
        file, so no reader can pick a model that is no longer on sale."""
        self.publish("2026-05-31")
        self.run_scrape()
        self.assertNotIn(self.NAME, self.models())
        self.assertNotIn("mistral-large-2411", json.dumps(self.models()))

    def test_it_is_reported_once_and_not_again(self) -> None:
        """The source keeps listing it, so every run still sees it. The drop is the news,
        and it happens on one run."""
        self.publish("2026-05-31")
        self.run_scrape()
        self.assertIn(self.NAME, self.notes())

        self.current.write_text(
            (self.out_dir / "updated.json").read_text(encoding="utf-8"), encoding="utf-8"
        )
        self.current_bytes = self.current.read_bytes()
        code, stdout, _ = self.run_scrape(now="2026-08-25T04:00:00Z")

        self.assertEqual(code, 0)
        self.assertIn("unchanged", stdout)
        self.assertEqual(self.notes(), "", "the same withdrawal was reported twice")

    def test_the_source_keeps_the_model_the_file_does_not(self) -> None:
        """The page is still served, and the entry is simply not published: the file
        follows the date, not the listing."""
        self.publish("2026-05-31")
        self.run_scrape()
        self.assertIn(self.SLUG, self.path_for(DOCS_INDEX).read_text(encoding="utf-8"))
        self.assertNotIn(self.NAME, self.models())


# ======================================================================================
# The products, frozen: no page prices them any more
# ======================================================================================


class TestFrozenProducts(ScrapeTestCase):
    """The page that used to price the products was retired by Mistral in October 2026,
    and this provider does not read it -- nor any other page -- for them. The products
    are still sold, so they stay published sold-but-unpriced from the mapping's
    `products` list, with the last figures observed kept beside the marker.

    What must hold: the run succeeds and the models publish; the products keep their
    last figures and their date; the transition is reported once, and only once; and a
    name a human adds to the list is published and reported like any other transition,
    with no human editing pricing.json.
    """

    def test_the_products_stay_published_unpriced_and_the_models_are_not_held_back(self) -> None:
        """The steady state: the figures are frozen, nothing is reported, and the
        models -- which never lived on that page -- publish regardless."""
        code, stdout, _ = self.run_scrape()
        self.assertEqual(code, 0)
        self.assertIn("unchanged", stdout)
        self.assertEqual(self.notes(), "")
        models = self.models("stamped.json")
        self.assertEqual(models["web search"]["per_1k_calls"], 30.0)
        self.assertEqual(models["web search"]["unpriced_since"], FIXED_NOW[:10])
        self.assertEqual(models["mistral medium 3.5"]["in_per_mtok"], 1.5, "the models were withheld too")
        self.assert_current_untouched()

    def test_the_run_that_first_sees_it_keeps_the_figures_and_reports_it(self) -> None:
        """The marker carries the last observed prices beside it, and the note says what
        happened -- once, on the transition, never on a run that merely finds the state
        still true."""
        self.without_markers()

        code, stdout, _ = self.run_scrape()
        self.assertEqual(code, 0)
        self.assertIn("changed", stdout)

        products = json.loads(MAPPING_JSON.read_text(encoding="utf-8"))["products"]
        models = self.models()
        for name in products:
            entry = models[name]
            self.assertEqual(entry["kind"], "product", name)
            self.assertEqual(entry["unpriced_since"], FIXED_NOW[:10], name)
        self.assertEqual(models["web search"]["per_1k_calls"], 30.0, "the last figure was dropped")
        self.assertEqual(
            self.notes().count("Marked unpriced_since="),
            len(products),
            "one note per product, exactly",
        )
        self.assertIn("no longer states a price for this product", self.notes())
        self.assert_current_untouched()

    def test_it_is_reported_once_and_not_again(self) -> None:
        self.without_markers()
        self.run_scrape()
        self.current.write_text(
            (self.out_dir / "updated.json").read_text(encoding="utf-8"), encoding="utf-8"
        )
        self.current_bytes = self.current.read_bytes()

        code, stdout, _ = self.run_scrape(now="2026-08-25T04:00:00Z")
        self.assertEqual(code, 0)
        self.assertIn("unchanged", stdout)
        self.assertEqual(self.notes(), "", "the same transition was reported twice")

    def test_a_name_added_to_the_list_is_published_unpriced(self) -> None:
        """The one way a product appears now. No page lists them, so a human adds the
        name to the mapping, and the next run must publish it -- sold-but-unpriced,
        dated, reported once -- rather than ignore a name the mapping states."""
        mapping = json.loads(MAPPING_JSON.read_text(encoding="utf-8"))
        mapping["products"] = mapping["products"] + ["fine-tuning"]
        patched = self.tmp / "mapping.json"
        patched.write_text(json.dumps(mapping), encoding="utf-8")

        argv = [
            "--out-dir", str(self.out_dir), "--current", str(self.current),
            "--mapping", str(patched), "--offline", str(self.sources / "offline.json"),
            "--now", FIXED_NOW,
        ]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = scrape.main(argv)

        self.assertEqual(code, 0, err.getvalue())
        entry = self.models()["fine-tuning"]
        self.assertEqual(entry["kind"], "product")
        self.assertEqual(entry["unpriced_since"], FIXED_NOW[:10])
        self.assertEqual(
            self.notes().count("Marked unpriced_since="), 1,
            "exactly one note, for the added name",
        )
        self.assertIn("fine-tuning", self.notes())
        self.assertIn("no longer states a price for this product", self.notes())
        self.assertEqual(
            self.models()["web search"]["unpriced_since"], "2026-08-18",
            "an entry already unpriced was re-stamped",
        )
        self.assert_current_untouched()


# ======================================================================================
# The batch figures: worked out from a sentence, and marked as such
# ======================================================================================


class TestBatchFigures(ScrapeTestCase):
    """The batch figures are the one place this block publishes a number Mistral never
    wrote beside a model. What is checked here is that the arithmetic is right, that it
    stops where the mapping says it stops, that every entry carrying one says it is
    derived -- and that the whole thing stops when the sentence it comes from is gone."""

    def stated_pairs(self, models: JSONDict) -> list[tuple[str, str, float, float]]:
        """Every (model, batch field, derived figure, stated figure) in a block."""
        pairs = []
        for model_id, entry in models.items():
            for field, value in entry.items():
                if field.endswith("_batch"):
                    pairs.append((model_id, field, value, entry[field[: -len("_batch")]]))
        return pairs

    def test_every_batch_figure_is_half_the_stated_one(self) -> None:
        self.run_scrape()
        models = self.models("stamped.json")
        pairs = self.stated_pairs(models)

        self.assertTrue(pairs, "no batch figure was published at all")
        for model_id, field, derived, stated in pairs:
            with self.subTest(model=model_id, field=field):
                self.assertEqual(derived, stated / 2)

    def test_every_entry_carrying_a_batch_figure_says_they_are_derived(self) -> None:
        """Without the marker a consumer cannot tell a figure Mistral stated from one
        this repository worked out, and would bill against the wrong one."""
        self.run_scrape()
        models = self.models("stamped.json")

        for model_id, entry in models.items():
            batch = {k for k in entry if k.endswith("_batch")}
            with self.subTest(model=model_id):
                if not batch:
                    self.assertNotIn(
                        "batch_derived", entry, "an entry marks itself derived with nothing derived"
                    )
                    continue
                self.assertIn("batch_derived", entry, model_id)
                marker = BATCH_MARKER.match(entry["batch_derived"])
                if marker is None:
                    self.fail(f"{model_id}: {entry['batch_derived']!r} is not the marker written here")
                self.assertEqual(float(marker.group("percent")), 50.0, model_id)

    def test_a_unit_the_mapping_leaves_out_is_not_derived(self) -> None:
        """`cache_read_per_mtok` is the one batched-looking unit that appears beside a
        batched one on the same entry, so it is where a change from a whitelist to "every
        figure in the entry" would show up first."""
        self.run_scrape()
        models = self.models("stamped.json")

        for model_id, entry in models.items():
            with self.subTest(model=model_id):
                for excluded in ("cache_read_per_mtok_batch", "per_audio_minute_batch", "per_mchars_batch"):
                    self.assertNotIn(excluded, entry)

    def test_the_products_are_not_derived_from(self) -> None:
        """A product's figures are the last ones observed, carried beside
        `unpriced_since`, not a rate Mistral states today. Discounting one would publish
        a batch price for an endpoint the batch API does not have."""
        self.run_scrape()
        for model_id, entry in self.models("stamped.json").items():
            if entry.get("kind") != "product":
                continue
            with self.subTest(model=model_id):
                self.assertNotIn("batch_derived", entry)
                self.assertFalse({k for k in entry if k.endswith("_batch")}, model_id)

    def test_a_discount_stated_differently_is_followed(self) -> None:
        """The rate is read, never written down here. The day Mistral says 30% the
        figures and the marker follow on their own, which is the whole point of parsing
        the sentence rather than hard-coding the halving."""
        self.edit(BATCH_DOCS, "50% discount", "30% discount", 2)
        code, stdout, _ = self.run_scrape()

        self.assertEqual(code, 0)
        self.assertIn("changed", stdout)
        models = self.models()
        pairs = self.stated_pairs(models)

        self.assertTrue(pairs, "a 30% discount produced no batch figure at all")
        for model_id, field, derived, stated in pairs:
            with self.subTest(model=model_id, field=field):
                self.assertAlmostEqual(derived, stated * 0.7, places=10)
        self.assertEqual(
            models["codestral"]["batch_derived"],
            "30% off the stated rate, as Mistral's batch API documentation states",
        )

    def test_a_page_that_stops_stating_a_discount_keeps_the_figures_and_reports_it(
        self,
    ) -> None:
        """The rate cannot be re-read, and republishing last week's as though Mistral
        still stated it would be a claim this run cannot make -- but withholding every
        model price in the block over one sentence is the worse failure, and it is the
        one that happened on 2026-11-25 when the page went 404. The figures publish on
        the rate the block records, marked, and the doubt is reported on its own."""
        self.edit(BATCH_DOCS, "50% discount", "no discount", 2)
        code, stdout, _ = self.run_scrape()

        self.assertEqual(code, 0)
        self.assertIn("Unconfirmed figures:", stdout)

        unconfirmed = self.unconfirmed()
        self.assertIn("no longer states a batch discount", unconfirmed)
        self.assertIn("50% rate Mistral last stated", unconfirmed)
        self.assertNotIn("no longer states", self.notes())

        # Read the block the run actually published. A marker that moves is a change
        # like any other: `pricing.json` must say the rate could not be re-read, not keep
        # last week's confident wording. `stamped.json` is the unchanged artifact, and
        # reading it here would both fail for the wrong reason and let a run that never
        # touched the marker pass.
        self.assertTrue(
            (self.out_dir / "updated.json").exists(),
            "the marker moved but the block was not republished",
        )
        models = self.models()
        self.assertTrue(models, "an unreadable batch page withheld the whole block")
        pairs = self.stated_pairs(models)
        self.assertTrue(pairs, "the figures were dropped rather than derived on the last rate")
        for model_id, field, derived, stated in pairs:
            with self.subTest(model=model_id, field=field):
                self.assertEqual(derived, stated / 2)
        for model_id, entry in models.items():
            if "batch_derived" not in entry:
                continue
            with self.subTest(model=model_id):
                self.assertIn(
                    "could not confirm it against the batch API page", entry["batch_derived"]
                )

    def test_a_page_stating_two_discounts_keeps_the_last_stated_rate(self) -> None:
        """Which rate applies to which unit is stated nowhere, so there is nothing to
        read the answer off. Reported, and the block keeps the rate it already had. Only
        one of the page's two statements is moved, so the two genuinely disagree."""
        self.edit(BATCH_DOCS, "at a 50% discount", "at a 30% discount")
        code, _, _ = self.run_scrape()

        self.assertEqual(code, 0)
        self.assertIn("more than one batch discount", self.unconfirmed())
        pairs = self.stated_pairs(self.models())
        self.assertTrue(pairs)
        for model_id, field, derived, stated in pairs:
            with self.subTest(model=model_id, field=field):
                self.assertEqual(derived, stated / 2)

    def test_a_discount_that_is_not_a_discount_keeps_the_last_stated_rate(self) -> None:
        self.edit(BATCH_DOCS, "50% discount", "0% discount", 2)
        code, _, _ = self.run_scrape()

        self.assertEqual(code, 0)
        self.assertIn("which is not a discount", self.unconfirmed())
        for model_id, entry in self.models().items():
            if "batch_derived" not in entry:
                continue
            with self.subTest(model=model_id):
                self.assertTrue(entry["batch_derived"].startswith("50% off the stated rate"))

    def test_a_page_that_cannot_be_fetched_at_all_keeps_the_figures(self) -> None:
        """404, a timeout, a page that is no longer there: the fetcher raises, and the
        run treats it exactly as it treats a page that arrives without the sentence."""
        manifest = json.loads((self.sources / "offline.json").read_text(encoding="utf-8"))
        del manifest[BATCH_DOCS]
        (self.sources / "offline.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )

        code, _, _ = self.run_scrape()

        self.assertEqual(code, 0)
        self.assertIn("which no fixture serves", self.unconfirmed())
        self.assertTrue(self.stated_pairs(self.models()))

    def test_a_block_that_records_no_rate_drops_the_figures_and_says_so(self) -> None:
        """With neither a stated rate nor one to fall back on there is nothing to derive
        from, and guessing is not an option: the batch figures are dropped for the week,
        the model prices still publish, and the alert says which."""
        doc = json.loads(self.current_bytes)
        for entry in doc["providers"]["mistral"]["models"].values():
            for field in [f for f in entry if f.endswith("_batch") or f == "batch_derived"]:
                del entry[field]
        self.current.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")

        self.edit(BATCH_DOCS, "50% discount", "no discount", 2)
        code, _, _ = self.run_scrape()

        self.assertEqual(code, 0)
        self.assertIn("no batch figure is published on this run", self.unconfirmed())
        models = self.models("stamped.json")
        self.assertFalse(self.stated_pairs(models))
        self.assertTrue(models, "the model prices went with the batch figures")

    def test_a_readable_page_reports_nothing_unconfirmed(self) -> None:
        """The alert channel has to stay silent on a good day, or it stops being read."""
        self.run_scrape()
        self.assertEqual(self.unconfirmed(), "")

    def test_the_marker_survives_into_the_published_block(self) -> None:
        """It is the only record that the figures beside it are worked out, so a block
        builder that dropped it would publish derived numbers as stated ones."""
        self.run_scrape()
        published = json.loads(self.current_bytes)["providers"]["mistral"]["models"]
        stamped = self.models("stamped.json")

        marked = sorted(k for k, v in published.items() if "batch_derived" in v)
        self.assertTrue(marked, "the file under test carries no derived entry to check")
        for model_id in marked:
            with self.subTest(model=model_id):
                self.assertEqual(
                    stamped[model_id]["batch_derived"], published[model_id]["batch_derived"]
                )


# ======================================================================================
# Outcome 3: fetch or parse failed
# ======================================================================================


class TestVoiceAgents(ScrapeTestCase):
    """The API pricing page's "Voice agents" table, the one price no model page states.

    Read strictly where the section is still there: a rate whose unit may have changed is
    not published. The fixture is the page as served on 2026-11-10: "Pricing for the
    Voice Agents API, billed per minute of conversation", Mistral Small 4 at $0.04/min,
    larger models at $0.08/min.

    Where the section is gone -- it went on 2026-11-26, and the page states no price for
    the API anywhere now -- the rows the mapping names are published sold-but-unpriced
    rather than dropping them or failing the run. That is exercised here by taking the
    section out of the fixture.
    """

    SECTION = '\\"sectionId\\":\\"voice-agents\\"'
    UNIT = "billed per minute of conversation"
    SMALL = '\\"$$0.04/min\\"'

    def test_each_row_is_a_product_priced_per_minute_of_conversation(self) -> None:
        code, _, stderr = self.run_scrape()
        self.assertEqual(code, 0, stderr)
        models = self.models("stamped.json")
        self.assertEqual(models["voice agents (mistral small 4)"], {
            "per_conversation_minute": 0.04, "display_name": "voice agents (mistral small 4)", "kind": "product"})
        self.assertEqual(models["voice agents (larger models)"]["per_conversation_minute"], 0.08)

    def test_the_other_sections_list_models_and_are_not_reported(self) -> None:
        code, _, stderr = self.run_scrape()
        self.assertEqual(code, 0, stderr)
        self.assertEqual(self.notes(), "")

    def test_a_section_that_lists_no_model_is_reported(self) -> None:
        """Where a price Mistral adds -- the products' prices coming back -- would show."""
        self.edit(API_PRICING, '{\\"id\\":\\"time-series-models\\",\\"slugs\\"',
                  '{\\"id\\":\\"time-series-models\\",\\"names\\"')
        code, _, stderr = self.run_scrape()
        self.assertEqual(code, 0, stderr)
        self.assertIn("a section 'time-series-models' that lists no model", self.notes())

    def test_a_page_without_the_section_publishes_the_rows_unpriced(self) -> None:
        """The section that priced the Voice Agents API went on 2026-11-26: the page now
        renders its own model-family tables and states no per-conversation-minute figure
        anywhere. The rows Mistral still bills must not vanish over a price nobody states,
        and one unreadable table must not take every model price down with it, so they are
        published sold-but-unpriced with the last figure observed kept beside the marker.
        """
        self.edit(API_PRICING, self.SECTION, '\\"sectionId\\":\\"voice-assistants\\"')
        code, _, stderr = self.run_scrape()
        self.assertEqual(code, 0, stderr)
        for row in ("mistral small 4", "larger models"):
            entry = self.models()["voice agents (" + row + ")"]
            self.assertEqual(entry["unpriced_since"], FIXED_NOW[:10])
            self.assertEqual(entry["kind"], "product")
        self.assertEqual(
            self.models()["voice agents (mistral small 4)"]["per_conversation_minute"],
            0.04,
            "the last figure observed was dropped",
        )
        self.assertIn("still offered and still not free", self.notes())
        self.assertIn("no longer states a price", self.notes())
        self.assert_current_untouched()

    def test_the_voice_agents_absence_is_not_reported_twice(self) -> None:
        """Once every row carries unpriced_since, the scraper note stays silent."""
        self.without_markers()
        self.edit(API_PRICING, self.SECTION, '\\"sectionId\\":\\"voice-assistants\\"')
        code, _, _ = self.run_scrape()
        self.assertEqual(code, 0)
        self.assertIn("Voice Agents API", self.notes())

        self.current.write_bytes((self.out_dir / "updated.json").read_bytes())
        self.current_bytes = self.current.read_bytes()
        self.out_dir = self.tmp / "second-voice-run"
        code, _, _ = self.run_scrape()
        self.assertEqual(code, 0)
        self.assertNotIn("Voice Agents API", self.notes())
        self.assertNotIn("still offered and still not free", self.notes())

    def test_a_section_that_stops_stating_its_unit_fails_the_run(self) -> None:
        self.edit(API_PRICING, self.UNIT, "billed per session")
        code, _, stderr = self.run_scrape()
        self.assert_failed(code, stderr, "no longer says it is 'billed per minute of conversation'")

    def test_a_price_in_another_unit_fails_the_run(self) -> None:
        self.edit(API_PRICING, self.SMALL, '\\"$$2.40/hr\\"')
        code, _, stderr = self.run_scrape()
        self.assert_failed(code, stderr, "prices 'Mistral Small 4' at '$$2.40/hr'")

    def test_a_row_priced_twice_fails_the_run(self) -> None:
        self.edit(API_PRICING, '\\"children\\":\\"Larger models\\"', '\\"children\\":\\"Mistral Small 4\\"')
        code, _, stderr = self.run_scrape()
        self.assert_failed(code, stderr, "'voice agents (mistral small 4)' is priced twice")

    def test_a_price_change_is_published(self) -> None:
        self.edit(API_PRICING, self.SMALL, '\\"$$0.05/min\\"')
        code, _, stderr = self.run_scrape()
        self.assertEqual(code, 0, stderr)
        self.assertEqual(self.models()["voice agents (mistral small 4)"]["per_conversation_minute"], 0.05)
        self.assert_current_untouched()

    def test_the_voice_agents_get_no_batch_rate(self) -> None:
        self.run_scrape()
        for key, entry in self.models("stamped.json").items():
            if key.startswith("voice agents"):
                self.assertFalse([k for k in entry if k.endswith("_batch") or k == "batch_derived"], key)


# ======================================================================================
# The optional second source: Mistral's own model list
# ======================================================================================


class TestApiModelList(ScrapeTestCase):
    """`GET https://api.mistral.ai/v1/models`, read only when MISTRAL_API_KEY is set.

    It states no price, so it cannot move a figure: what it decides is the INVENTORY --
    an id the documentation has no page for yet, and the other ids of a model the file
    already states one of. Nothing is ever REMOVED on its word: the list holds what one
    key may call today, so a model it does not carry may simply not have been added there
    yet, or may be out of that key's reach -- not withdrawn. The fixture is a real
    capture of the endpoint, trimmed to eight models: an endpoint serving sixty-two is not
    what these tests are about, and a short answer is what makes the union's two halves --
    an id nothing claims, and an entry the answer carries no id for -- visible in one
    block.

    What must hold, and is checked here: with no key the run is byte-for-byte the run
    this file described before the source existed; with a key, an id only the API serves
    is published sold-but-unpriced and never with a figure; a model the answer names only
    through its ids adds them to the entry the file keeps, and one it carries no id for
    is KEPT, prices and all; and a request that did not answer contributes NOTHING,
    leaving the block exactly as the documentation states it.
    """

    KEY = "a-key-that-must-never-be-written-anywhere"

    def api_payload(self) -> str:
        """The trimmed capture, as `--offline-api` wants it: a path."""
        return str(self.sources / API_PAYLOAD)

    def with_extra_model(self, model: JSONDict) -> str:
        """The capture plus one model of our own, where `--offline-api` can read it.

        Some of the union's rules need an answer shaped a particular way -- an id whose
        API name is an entry's own key, say -- and the capture happens not to contain one.
        Writing the payload by hand is how a test reaches that branch without editing what
        Mistral sent.
        """
        payload = json.loads((self.sources / API_PAYLOAD).read_text(encoding="utf-8"))
        payload["data"].append(model)
        patched = self.tmp / "api-payload.json"
        patched.write_text(json.dumps(payload), encoding="utf-8")
        return str(patched)

    def published(self) -> JSONDict:
        """What the committed fixture already says, which is what a key-free run reproduces."""
        return json.loads(self.current_bytes)["providers"]["mistral"]["models"]

    def test_without_the_key_the_run_is_exactly_what_it_was(self) -> None:
        """The case the rest of this file describes, and the one that must never change.

        The payload is offered on the command line, which is the point: MISTRAL_API_KEY is
        what decides whether the API is read, so a run with the file but no variable is the
        old run, unchanged, and says nothing about a check it did not make.
        """
        code, stdout, _ = self.run_scrape(api=self.api_payload())

        self.assertEqual(code, 0)
        self.assertIn("unchanged", stdout)
        self.assertEqual(self.models("stamped.json"), self.published())
        self.assertEqual(self.notes(), "")
        self.assertEqual(self.unconfirmed(), "")
        self.assert_current_untouched()

    def test_an_empty_variable_is_the_same_as_no_variable(self) -> None:
        """What the workflow passes when the secret is not configured: an unset secret
        arrives in the step's environment as an empty string, and empty means the same
        thing as absent -- the documentation alone, and no key sent anywhere."""
        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: ""}):
            code, stdout, _ = self.run_scrape(api=self.api_payload())

        self.assertEqual(code, 0)
        self.assertIn("unchanged", stdout)
        self.assertEqual(self.models("stamped.json"), self.published())
        self.assertEqual(self.unconfirmed(), "")

    def test_an_id_only_the_api_serves_is_published_unpriced(self) -> None:
        """The models the documentation has not written a page for yet.

        Nothing states a price for `voxtral-mini-tts-3-0`, so none is invented: the entry
        is published sold-but-unpriced, which is exactly what `unpriced` means here, and the
        runner dates the transition and keeps it callable.
        """
        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            code, _, _ = self.run_scrape(api=self.api_payload())
        self.assertEqual(code, 0)

        entry = self.models()["voxtral mini tts 3.0"]
        self.assertEqual(entry["display_name"], "Voxtral Mini TTS 3.0")
        self.assertEqual(entry["api_ids"], ["voxtral-mini-tts-3-0", "voxtral-mini-tts-3"])
        self.assertEqual(entry["unpriced_since"], FIXED_NOW[:10])
        self.assertNotIn("absent_since", entry)
        self.assertEqual([f for f in entry if f in validate.KNOWN_PRICE_FIELDS], [], "a price was invented")
        self.assertNotIn("free", entry, "sold-but-unpriced is not free")
        self.assertIn("the API serves this id", self.notes())
        self.assert_current_untouched()

    def test_the_name_the_api_states_is_what_the_entry_is_called(self) -> None:
        """`zai-glm-5-3` is an id nobody could read as a model name, so the entry carries
        the API's own `name` as its display_name rather than the id it was keyed from."""
        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            self.run_scrape(api=self.api_payload())
        entry = self.models()["zai-glm-5-3"]
        self.assertEqual(entry["display_name"], "zai-glm-5-3")
        self.assertEqual(entry["api_ids"], ["zai-glm-5-3"])
        self.assertEqual(entry["unpriced_since"], FIXED_NOW[:10])

    def test_an_id_an_entry_already_publishes_is_not_published_twice(self) -> None:
        """`codestral-2508` is one of codestral's own `api_ids`. The API serving it adds
        nothing: the entry exists, the id is already on it, and keying a second entry by the
        API's name would publish the same model at no price beside itself at 0.3."""
        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            self.run_scrape(api=self.api_payload())

        models = self.models()
        self.assertEqual(models["codestral"]["api_ids"], ["codestral-2508", "codestral-latest"])
        self.assertEqual(models["codestral"]["in_per_mtok"], 0.3)
        self.assertNotIn("codestral-2508", models, "an entry was keyed from the API's name for a known model")
        self.assertNotIn("absent_since", models["codestral"])

    def test_an_id_whose_api_name_is_an_entry_key_joins_that_entry(self) -> None:
        """An id the documentation does not state but the API names after a model the file
        already has: one more string that model can be called as, appended after the ids the
        documentation states, which are the ones ordered most specific first."""
        payload = self.with_extra_model({"id": "mistral-small-4", "name": "Mistral Small 4"})
        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            self.run_scrape(api=payload)

        entry = self.models()["mistral small 4"]
        self.assertEqual(
            entry["api_ids"],
            ["mistral-small-2603", "mistral-small-latest", "mistral-small-4"],
        )
        self.assertEqual(entry["in_per_mtok"], 0.15, "the documentation's price was disturbed")
        self.assertNotIn("absent_since", entry, "an entry the API calls by a new id was dropped")

    def test_a_model_the_api_names_after_an_id_opens_no_second_entry(self) -> None:
        """The endpoint labels an entry with the id itself for several models, and lists
        its siblings in `aliases`; reading the answer entry by entry, on the name, then
        publishes a model the file already carries a second time, at no price, beside
        itself. The ids are what the entries have in common, and they are what joins them:
        the model is known, so the one string that is new is one more it can be called as.
        """
        payload = self.with_extra_model(
            {
                "id": "codestral-2601",
                "name": "codestral-2508",
                "aliases": ["codestral-2508", "codestral-latest"],
            }
        )
        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            self.run_scrape(api=payload)

        models = self.models()
        self.assertNotIn("codestral-2508", models, "an entry was keyed from the API's name for a known model")
        self.assertEqual(
            models["codestral"]["api_ids"],
            ["codestral-2508", "codestral-latest", "codestral-2601"],
        )
        self.assertEqual(models["codestral"]["in_per_mtok"], 0.3)
        self.assertNotIn("absent_since", models["codestral"])

    def test_the_other_ids_of_a_model_the_file_states_one_of_are_added_to_it(self) -> None:
        """A model the API serves under several ids, one of which the file already states:
        the rest are appended to that entry, after the id the documentation gives, in the
        order the endpoint lists them. An alias -- a string that joins a group here but is
        never an entry of the answer -- is not published as an id of its own."""
        payload = self.with_extra_model(
            {
                "id": "mistral-embed-2411",
                "name": "mistral-embed-2312",
                "aliases": ["mistral-embed-2312", "mistral embed legacy"],
            }
        )
        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            self.run_scrape(api=payload)

        models = self.models()
        self.assertEqual(
            models["mistral embed"]["api_ids"],
            ["mistral-embed-2312", "mistral-embed", "mistral-embed-2411"],
        )
        self.assertNotIn("mistral embed legacy", models["mistral embed"]["api_ids"])
        self.assertNotIn("mistral-embed-2411", models)

    def test_a_model_the_answer_carries_no_id_for_is_kept(self) -> None:
        """The other half of a union, and the one that is NOT there: nothing is removed.

        `z.ai glm 5.2` is called as `zai-glm-5-2` and by nothing else, and the answer
        carries no such id -- the API serves the model that replaced it. Read as a
        withdrawal, that marked the entry gone and dated it, prices and all. The list is
        what ONE key may call today: an id missing from it may not have been added there
        yet, or may be out of that key's reach, and neither is a withdrawal. Nothing here
        moves: an entry leaves the block only where the documentation stops offering it.
        """
        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            self.run_scrape(api=self.api_payload())

        models = self.models()
        self.assertNotIn("absent_since", models["z.ai glm 5.2"])
        self.assertEqual(models["z.ai glm 5.2"]["in_per_mtok"], 1.4)
        self.assertEqual(models["z.ai glm 5.2"]["out_per_mtok"], 4.4)
        self.assertEqual(models["z.ai glm 5.2"]["api_ids"], ["zai-glm-5-2"])
        self.assertNotIn("no longer offered", self.notes())
        self.assert_current_untouched()

    def test_no_entry_the_documentation_still_offers_carries_a_marker(self) -> None:
        """Whichever of its ids the answer names, and whether it names one or none: an
        entry the documentation offers is published as the documentation states it. The
        figures are the ones the pages carry, and the state is the pages' state -- a model
        the API's own answer happens to omit gets no marker from it."""
        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            self.run_scrape(api=self.api_payload())

        models = self.models()
        for kept in ("codestral", "mistral embed", "ocr 4.1", "voxtral tts", "z.ai glm 5.2"):
            with self.subTest(entry=kept):
                self.assertNotIn("absent_since", models[kept])
        self.assertEqual(models["codestral"]["in_per_mtok"], 0.3)
        self.assertEqual(models["voxtral tts"]["per_mchars"], 16.0)

    def test_products_and_voice_agents_are_left_alone(self) -> None:
        """A product is not an API model and was never going to be listed among them, so a
        list of models says nothing about it; a product's entry has no callable identifier
        for the API to omit either. The pages decide both, and the API must not."""
        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            self.run_scrape(api=self.api_payload())

        models = self.models()
        for name in ("web search", "images", "voice agents (mistral small 4)", "voice agents (larger models)"):
            with self.subTest(entry=name):
                entry = models[name]
                self.assertEqual(entry["kind"], "product")
                self.assertNotIn("absent_since", entry)
                self.assertNotIn("api_ids", entry)

    def test_a_request_that_did_not_answer_contributes_nothing_and_is_reported(self) -> None:
        """The guard-rail, and the reason the answer is not a set of ids to compare against.

        A key is set and the payload cannot be read: the API did NOT answer. Read as "the
        API answered with no models", the run would drop every entry in the block -- a
        wholesale withdrawal invented from a failed request. So nothing is unioned, the
        block is exactly what the documentation states, the run succeeds, and the check it
        could not make is reported on its own channel.
        """
        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            code, stdout, _ = self.run_scrape(api=str(self.tmp / "never-captured.json"))

        self.assertEqual(code, 0)
        self.assertIn("unchanged", stdout)
        self.assertEqual(self.models("stamped.json"), self.published())
        self.assertNotIn("voxtral mini tts 3.0", self.models("stamped.json"))
        self.assertIn("could not be read", self.unconfirmed())
        self.assertIn(scrape.API_KEY_ENV, self.unconfirmed())
        self.assertIn("is not a source that answered nothing", self.unconfirmed())
        self.assertNotIn("no longer offered", self.notes())
        self.assert_current_untouched()

    def test_a_body_that_is_not_the_model_list_is_not_an_absence_either(self) -> None:
        """An answer that arrives and is not the list is a shape change, not a list with
        nothing in it: the same treatment, on the same channel."""
        broken = self.tmp / "broken-payload.json"
        broken.write_text("<html>an error page, not the models</html>", encoding="utf-8")

        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            code, _, _ = self.run_scrape(api=str(broken))

        self.assertEqual(code, 0)
        self.assertEqual(self.models("stamped.json"), self.published())
        self.assertIn("did not answer with JSON", self.unconfirmed())
        self.assertEqual(self.notes(), "")

    def test_the_key_reaches_no_file_and_no_message(self) -> None:
        """It is read from the environment, put in one request header, and nowhere else:
        not into a candidate file, not into a note, not into the run's output. The value
        here is a recognisable string so that a leak is a failed assertion rather than a
        secret somebody has to notice."""
        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            code, stdout, stderr = self.run_scrape(api=self.api_payload())

        self.assertEqual(code, 0)
        written = "\n".join(
            path.read_text(encoding="utf-8")
            for path in sorted(self.out_dir.iterdir())
            if path.is_file()
        )
        self.assertNotIn(self.KEY, written + stdout + stderr)


class TestApiModelListOverTheWire(ScrapeTestCase):
    """The one request this repository makes with a credential, without a socket.

    Everything else here reads a file. The live read is the part a mistake would matter
    most in -- the key travels in a header that only this request has, and a status the
    endpoint returns has to become a failed read rather than an empty inventory -- so it
    is exercised against a stand-in for `urlopen`, the way the shared fetcher's own tests
    do it.
    """

    KEY = "a-key-that-must-never-appear-in-a-note"

    def answer(self, body: str, status: int = 200) -> mock.MagicMock:
        """A stand-in for urlopen's response and for urlopen itself."""
        response = mock.MagicMock()
        response.status = status
        response.headers.get_content_charset.return_value = None
        response.read.return_value = body.encode("utf-8")
        opener = mock.MagicMock()
        opener.return_value.__enter__.return_value = response
        return opener

    def test_the_live_read_sends_the_key_as_a_bearer_header(self) -> None:
        """Which is the whole of what the key is for. The answer here is the committed
        capture, so the run also proves the live branch unions what it read."""
        body = (FIXTURES / API_PAYLOAD).read_text(encoding="utf-8")
        opener = self.answer(body)

        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            with mock.patch.object(scrape, "_OPEN", opener):
                code, _, _ = self.run_scrape()

        self.assertEqual(code, 0)
        request = opener.call_args.args[0]
        self.assertEqual(request.full_url, scrape.API_MODELS_URL)
        self.assertEqual(request.get_header("Authorization"), f"Bearer {self.KEY}")
        self.assertEqual(request.get_header("Accept"), "application/json")
        self.assertEqual(self.models()["voxtral mini tts 3.0"]["unpriced_since"], FIXED_NOW[:10])

    def test_a_status_the_endpoint_refuses_becomes_a_failed_read(self) -> None:
        """A wrong or expired key is an HTTP 401, which is an answer about our request, not
        an inventory with nothing in it -- and the message says which, without ever
        carrying the key it was sent as."""
        opener = self.answer("", status=401)

        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            with mock.patch.object(scrape, "_OPEN", opener):
                code, _, _ = self.run_scrape()

        self.assertEqual(code, 0)
        self.assertEqual(self.models("stamped.json"), self.published())
        self.assertIn("returned HTTP 401", self.unconfirmed())
        self.assertNotIn(self.KEY, self.unconfirmed())
        self.assertEqual(self.notes(), "")

    def test_a_shared_fetcher_failure_is_read_the_same_way(self) -> None:
        """`urlopen` raises for anything that is not a 2xx and for a socket that never
        opened; both arrive here as a read that failed, and neither is allowed to look like
        a source that answered with nothing."""
        import urllib.error

        opener = mock.MagicMock(side_effect=urllib.error.URLError("no route to host"))

        with mock.patch.dict(os.environ, {scrape.API_KEY_ENV: self.KEY}):
            with mock.patch.object(scrape, "_OPEN", opener):
                code, _, _ = self.run_scrape()

        self.assertEqual(code, 0)
        self.assertEqual(self.models("stamped.json"), self.published())
        self.assertIn("could not be fetched", self.unconfirmed())

    def published(self) -> JSONDict:
        """What the committed fixture already says, which is what a key-free run reproduces."""
        return json.loads(self.current_bytes)["providers"]["mistral"]["models"]


class TestLayoutFailures(ScrapeTestCase):
    def test_docs_index_without_model_cards(self) -> None:
        self.path_for(DOCS_INDEX).write_text("<html><body>nothing</body></html>", encoding="utf-8")
        code, _, stderr = self.run_scrape()
        self.assert_failed(code, stderr, "no model card found on the docs index")

    def test_a_docs_page_without_a_model_name(self) -> None:
        self.edit(self.docs_url("ocr-4-1"), '\\"name\\":', '\\"someOtherKey\\":')
        code, _, stderr = self.run_scrape()
        self.assert_failed(code, stderr, "states no name")

    def test_a_source_the_manifest_does_not_serve_is_never_fetched(self) -> None:
        """An offline run that silently reached the network would pass for the wrong
        reason, and would make the tests depend on a live page."""
        self.edit(DOCS_INDEX, 'href="/models/ocr-4-1"', 'href="/models/ocr-9-9"')
        code, _, stderr = self.run_scrape()
        self.assert_failed(code, stderr, "which no fixture serves")


class TestUnreadableFigures(ScrapeTestCase):
    """Things this file will not guess at. None of them stop the other prices."""

    def test_an_unknown_denominator_is_reported_and_never_guessed_at(self) -> None:
        """There is no honest field for a figure whose unit this repository cannot name,
        so it is not published -- but a unit changing on one model says nothing about
        whether the others were read correctly."""
        self.edit(self.docs_url("ocr-4-1"), '/1000 Pages\\"', '/100 Pages\\"')
        code, _, _ = self.run_scrape()
        self.assertEqual(code, 0)

        models = self.models()
        self.assertIn("/100 Pages", self.notes())
        self.assertIn("has no field for", self.notes())
        self.assertNotIn("per_1k_pages", models["ocr 4.1"])
        self.assertEqual(models["ocr 4.1"]["per_1k_annotated_pages"], 5.0)
        self.assertEqual(models["mistral medium 3.5"]["in_per_mtok"], 1.5)

    def test_a_model_whose_every_figure_is_unreadable_is_marked_unpriced(self) -> None:
        """Marked `unpriced_since`, NOT `absent_since`. Mistral still lists OCR 4.1 and
        still charges for it -- it is this repository that cannot read the unit. Saying
        "no longer offered" would be a false statement about the source, and it would
        send whoever reads it looking at Mistral's site rather than at the mapping,
        which is where the fix actually is."""
        self.edit(self.docs_url("ocr-4-1"), '/1000 ', '/100 ', expected_count=None)
        code, _, _ = self.run_scrape()
        self.assertEqual(code, 0)
        self.assertIn("no price on this page could be published", self.notes())
        entry = self.models()["ocr 4.1"]
        self.assertEqual(entry["unpriced_since"], FIXED_NOW[:10])
        self.assertNotIn("absent_since", entry, "Mistral still offers it")


class TestSanityBounds(ScrapeTestCase):
    def test_out_of_bounds_figure_is_refused(self) -> None:
        self.edit(self.docs_url("mistral-medium-3-5-26-04"), '\\"priceUsd\\":1.5', '\\"priceUsd\\":4000')
        code, _, stderr = self.run_scrape()
        self.assert_failed(code, stderr, "outside the plausible range")

    def test_plausible_figure_that_moved_implausibly_is_refused(self) -> None:
        """20 is a perfectly ordinary price. Going 1.5 -> 20 in one week is not."""
        self.edit(self.docs_url("mistral-medium-3-5-26-04"), '\\"priceUsd\\":1.5', '\\"priceUsd\\":20')
        code, _, stderr = self.run_scrape()
        self.assert_failed(code, stderr, "factor of", "Refusing to publish")

    def test_a_change_just_under_the_factor_limit_is_allowed_through(self) -> None:
        self.edit(self.docs_url("mistral-medium-3-5-26-04"), '\\"priceUsd\\":1.5', '\\"priceUsd\\":6')
        code, stdout, _ = self.run_scrape()
        self.assertEqual(code, 0)
        self.assertIn("changed", stdout)
        self.assert_current_untouched()

    def test_a_key_claimed_by_both_sources_is_refused(self) -> None:
        """One key cannot be two things, and nothing here can tell which one is right,
        so the run stops rather than letting one silently win.

        Reaching this needs the mapping's products list to name something that is also
        a model, which is why it is set up by hand: the committed mapping does not, and
        a test that could not construct the collision would not be testing the guard."""
        mapping = json.loads(MAPPING_JSON.read_text(encoding="utf-8"))
        mapping["products"] = ["ocr 4.0"]
        patched = self.tmp / "mapping.json"
        patched.write_text(json.dumps(mapping), encoding="utf-8")

        argv = [
            "--out-dir", str(self.out_dir), "--current", str(self.current),
            "--mapping", str(patched), "--offline", str(self.sources / "offline.json"),
            "--now", FIXED_NOW,
        ]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = scrape.main(argv)
        self.assert_failed(code, err.getvalue(), "both as a model", "as a product")


class TestCorruptInputs(ScrapeTestCase):
    def test_invalid_committed_pricing_json_stops_everything(self) -> None:
        self.current.write_text(
            json.dumps({"schema_version": validate.SCHEMA_VERSION, "providers": {}}), encoding="utf-8"
        )
        self.current_bytes = self.current.read_bytes()
        code, _, stderr = self.run_scrape()
        self.assert_failed(code, stderr, "committed pricing.json is invalid")

    def test_unparseable_committed_pricing_json_stops_everything(self) -> None:
        self.current.write_text("{ not json", encoding="utf-8")
        self.current_bytes = self.current.read_bytes()
        code, _, stderr = self.run_scrape()
        self.assert_failed(code, stderr, "not valid JSON")

    def test_a_missing_mistral_block_stops_everything(self) -> None:
        """This job updates an existing provider's figures; it does not decide, on its
        own, to start publishing a provider that was never seeded by a human."""
        doc = json.loads(self.current_bytes)
        del doc["providers"]["mistral"]
        doc["providers"]["placeholder"] = {
            "checked_utc": "2026-08-18T04:00:00Z",
            "updated": "2026-08-18",
            "source": "https://example.invalid",
            "currency": "USD",
            "models": {"x": {"in_per_mtok": 1.0, "display_name": "X"}},
        }
        self.current.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        self.current_bytes = self.current.read_bytes()

        code, _, stderr = self.run_scrape()
        self.assert_failed(code, stderr, "no providers.mistral block")

    def test_a_published_model_neither_source_shows_is_kept_not_dropped(self) -> None:
        """Something in the file that neither source has heard of is not deleted on
        sight. It is dated and kept for a year, like anything else that goes away."""
        published = json.loads(self.current_bytes)
        published["providers"]["mistral"]["models"]["mistral retired legacy"] = {
            "in_per_mtok": 0.5,
            "out_per_mtok": 1.5,
            "display_name": "mistral retired legacy",
        }
        self.current.write_text(json.dumps(published, indent=2) + "\n", encoding="utf-8")
        self.current_bytes = self.current.read_bytes()

        code, _, _ = self.run_scrape()
        self.assertEqual(code, 0)

        entry = self.models()["mistral retired legacy"]
        self.assertEqual(entry["absent_since"], FIXED_NOW[:10])
        self.assertEqual(entry["in_per_mtok"], 0.5)
        self.assert_current_untouched()


# ======================================================================================
# Cross-file consistency: does providers.mistral agree with Mistral's own files?
# ======================================================================================


class TestPublishedFileMatchesMistral(unittest.TestCase):
    maxDiff = None

    def base(self) -> JSONDict:
        return json.loads(PRICING_JSON.read_text(encoding="utf-8"))

    def mistral_block(self) -> JSONDict:
        return self.base()["providers"]["mistral"]

    def test_the_committed_file_is_valid(self) -> None:
        validate.validate_document(self.base())

    def test_the_fixture_baseline_is_valid(self) -> None:
        validate.validate_document(json.loads(BASELINE_JSON.read_text(encoding="utf-8")))

    def test_an_entry_in_both_files_is_priced_in_the_same_units(self) -> None:
        """Figures may differ -- the baseline is pinned to its own capture -- but an
        entry the two files share may not change the units it is billed in without
        somebody noticing. That is the regression worth catching here: a parser that
        starts reading a per-page figure into a per-token field publishes something
        plausible and wrong.

        Checked over the intersection, deliberately. The two files are NOT required to
        list the same entries, because they answer different questions: the baseline is
        a pinned capture, and the published file follows the docs index every week. A
        model Mistral puts on sale must publish itself with no human in the loop -- that
        is the entire point of mapping.json holding no model list -- and an assertion
        that the inventories match would put a human back in that loop, one directory
        over. OVH's copy of this test did exactly that on 2026-09-07: one new model
        turned it red, and the red then blocked two other providers' refreshes for a
        week over a fixture that had nothing to do with either.

        Entries marked `absent_since` are excluded on both sides regardless: the
        published file keeps a withdrawn model for a year and the fixtures, being a
        single capture, have no way to know about one.

        Fixtures going stale is a real worry and this was never the thing that caught
        it. The weekly run reads the live pages: if Mistral restructures them, the
        scraper raises and opens an issue within seven days.
        """
        published = {k: v for k, v in self.mistral_block()["models"].items() if "absent_since" not in v}
        baseline = json.loads(BASELINE_JSON.read_text(encoding="utf-8"))["providers"]["mistral"]["models"]
        baseline = {k: v for k, v in baseline.items() if "absent_since" not in v}

        shared = set(published) & set(baseline)
        self.assertTrue(
            shared,
            "the baseline and the published file have no entry in common at all, so "
            "this check is vacuous and the fixtures no longer describe what Mistral "
            "sells. Re-capture tests/fixtures/mistral/.",
        )
        for model_id in sorted(shared):
            self.assertEqual(
                {k for k in published[model_id] if k in validate.KNOWN_PRICE_FIELDS},
                {k for k in baseline[model_id] if k in validate.KNOWN_PRICE_FIELDS},
                model_id,
            )

    def test_the_committed_file_matches_the_mapping(self) -> None:
        """There is no model list to agree with, so what is checked is what the mapping
        still decides: where the figures come from, what currency they are in, and which
        price fields its translation table can produce."""
        published = self.mistral_block()
        mapping = json.loads(MAPPING_JSON.read_text(encoding="utf-8"))

        self.assertEqual(published["source"], mapping["source"])
        self.assertEqual(published["sources"], mapping["sources"])
        self.assertEqual(published["currency"], mapping["currency"])

        producible = set(mapping["labels"].values())
        for side in mapping["denominators"].values():
            producible |= set(side.values())
        # The batch figures are not translated from a denominator: they are the same
        # units discounted, so the table above could not produce them on its own.
        producible |= {f"{field}_batch" for field in mapping["batch"]["fields"]}

        # The products are excluded deliberately: their figures are the last ones
        # observed, kept exactly as they stand, and the table above could not produce
        # them -- they used to be translated from the pricing page's row labels, which
        # this provider no longer reads. The models are where the mapping is authority.
        models = {k: v for k, v in published["models"].items() if v.get("kind") != "product"}
        assert_price_fields_are_producible(self, models, producible)

    def test_the_mapping_names_the_pages_that_are_read(self) -> None:
        """Mistral's figures come from the docs site, the batch discount from the batch
        API page, and the Voice Agents prices from the API pricing page: three pages, all
        read every run. The page that used to price the products was retired and is not
        read any more, so a fourth url here would be a page some future edit could
        quietly start reading again."""
        mapping = json.loads(MAPPING_JSON.read_text(encoding="utf-8"))
        self.assertEqual(mapping["sources"], [DOCS_INDEX, BATCH_DOCS, API_PRICING])
        self.assertEqual(mapping["source"], DOCS_INDEX)
        self.assertNotIn("products_source", mapping)

    def test_the_docs_site_is_declared_a_page(self) -> None:
        """Mistral's figures come out of rendered pages, so the page floor is the
        right guard here: an answer too short to be a page is an error page."""
        mapping = json.loads(MAPPING_JSON.read_text(encoding="utf-8"))
        self.assertEqual(mapping["format"], "html")

    def test_only_products_carry_a_kind(self) -> None:
        """A product is either in the hand-held list or a row of the Voice Agents
        table; nothing else is published as one."""
        mapping = json.loads(MAPPING_JSON.read_text(encoding="utf-8"))
        products = set(mapping["products"])
        voice_prefix = mapping["voice_agents"]["key_prefix"] + " ("
        for model_id, entry in self.mistral_block()["models"].items():
            if "kind" in entry:
                self.assertEqual(entry["kind"], "product", model_id)
                self.assertTrue(model_id in products or model_id.startswith(voice_prefix), model_id)

    def test_every_key_is_a_name_the_source_states(self) -> None:
        """The keys are names the source states, deliberately not API model ids. An
        API-shaped key creeping back in would mean somebody had started translating
        names by hand again, which is the thing that made this block need a human every
        week."""
        for model_id, entry in self.mistral_block()["models"].items():
            self.assertEqual(model_id, entry["display_name"], model_id)
            self.assertEqual(model_id, model_id.lower(), model_id)

    def test_the_published_figures_have_room_to_fall(self) -> None:
        """Guards the floor against the figures actually published: if a price ever sits
        too close to it, a real price cut starts failing the job instead of being
        published. Caught here rather than on the Monday it happens."""
        for model_id, entry in self.mistral_block()["models"].items():
            for field, value in entry.items():
                if field not in validate.KNOWN_PRICE_FIELDS:
                    continue
                low, _ = validate.PRICE_BOUNDS.get(
                    field, (validate.MIN_PLAUSIBLE, validate.MAX_PLAUSIBLE)
                )
                self.assertGreaterEqual(
                    value / low,
                    validate.MAX_CHANGE_FACTOR,
                    f"{model_id}.{field} = {value} sits less than a factor of "
                    f"{validate.MAX_CHANGE_FACTOR} above its floor of {low}; a legitimate "
                    f"price cut would be refused as out of bounds. Lower the floor for "
                    f"this unit in pricing_validate.PRICE_BOUNDS.",
                )


# ======================================================================================
# The mapping is a document a human maintains, so check it stays legible
# ======================================================================================


class TestMapping(unittest.TestCase):
    def mapping(self) -> JSONDict:
        return json.loads(MAPPING_JSON.read_text(encoding="utf-8"))

    def test_there_is_no_model_list(self) -> None:
        """Load-bearing, not pedantry. A hand-written model list is exactly what made a
        week of renames block twenty-two correct prices, and re-adding one would bring
        that back without anything else in the tests noticing."""
        self.assertNotIn("models", self.mapping())

    def test_glm54_cached_input_direction_resolves(self) -> None:
        """GLM 5.4 states its cached input with the direction 'inputCached' and the label
        'Cached', which no entry of `labels` names. That direction must resolve through
        `denominators` to cache_read_per_mtok, and the run must report no note -- the
        2026-12-18 note said the price was not published for want of a field."""
        entry, notes = scrape.docs_entry(
            "glm-5.4",
            {"isFree": False, "pricing": [{"direction": "inputCached", "unit": "/M Tokens",
                                           "label": "Cached", "priceUsd": 0.18}]},
            self.mapping(),
        )
        self.assertEqual(entry.get("cache_read_per_mtok"), 0.18)
        self.assertEqual(notes, [])

    def test_three_pages_are_named_and_no_more(self) -> None:
        """The mapping names exactly the three pages that are read every run: the docs
        site for the prices, the batch API page for the one sentence the batch figures
        are worked out from, and the API pricing page for the Voice Agents table. The
        page that used to price the products was retired by Mistral and is not
        replaced, and the products are inventoried by the `products` list alone -- no
        page, no row table. A fourth url here would be a page some future edit could
        quietly start reading again."""
        mapping = self.mapping()
        self.assertEqual(mapping["sources"], [DOCS_INDEX, BATCH_DOCS, API_PRICING])
        self.assertEqual(mapping["source"], DOCS_INDEX)
        self.assertEqual(mapping["batch"]["source"], BATCH_DOCS)
        self.assertEqual(mapping["voice_agents"]["source"], API_PRICING)
        self.assertNotIn("products_source", mapping)
        self.assertNotIn("rows", mapping)

    def test_every_page_named_is_mistrals_own(self) -> None:
        """This block must be built from Mistral and from nothing else. A reseller can
        confirm that a string is a real Mistral id, since it sells against that id, but
        never that Mistral still offers it: resellers lag a retirement by however long
        their own catalogue takes to notice, and can hold a contract that keeps a model
        callable through them for months after it has left the public API. Taking the
        inventory or the ids from one would date a withdrawal late, or never."""
        mapping = self.mapping()
        for url in mapping["sources"]:
            host = urlsplit(url).netloc
            self.assertTrue(
                host == "mistral.ai" or host.endswith(".mistral.ai"),
                f"source points at {host!r}, which is not Mistral's own site.",
            )

    def test_the_offline_manifest_serves_only_mistral(self) -> None:
        """Makes the rule above structural rather than a promise. An offline run refuses
        any URL the manifest does not name, so a scraper that started reading somebody
        else's catalogue fails here instead of quietly publishing from it."""
        manifest = json.loads((FIXTURES / "offline.json").read_text(encoding="utf-8"))
        for url in manifest:
            host = urlsplit(url).netloc
            self.assertTrue(
                host == "mistral.ai" or host.endswith(".mistral.ai"),
                f"the manifest serves {url}, which is not Mistral's own site.",
            )

    def test_the_offline_manifest_no_longer_serves_the_products_page(self) -> None:
        """Nothing reads the retired page any more, so no fixture serves it: a url
        left in the manifest would be a page some future edit could quietly revive."""
        manifest = json.loads((FIXTURES / "offline.json").read_text(encoding="utf-8"))
        self.assertNotIn(PRICING_PAGE, manifest)

    def test_every_product_the_list_names_is_published(self) -> None:
        """The list is the products' whole inventory now. A name in it that the
        published file does not carry would silently drop a product Mistral still
        sells, which is the one failure this design cannot have."""
        published = json.loads(PRICING_JSON.read_text(encoding="utf-8"))["providers"]["mistral"]["models"]
        for name in self.mapping()["products"]:
            self.assertIn(name, published, name)
            self.assertEqual(published[name].get("kind"), "product", name)

    def test_every_mapped_denominator_names_a_known_price_field(self) -> None:
        for side, table in self.mapping()["denominators"].items():
            for denominator, field in table.items():
                self.assertIn(field, validate.KNOWN_PRICE_FIELDS, f"{side} {denominator}")

    def test_no_two_denominators_share_a_field_on_one_side(self) -> None:
        """Two units mapping to one field on the same side would make an entry
        order-dependent, and one of the two figures would silently win."""
        for side, table in self.mapping()["denominators"].items():
            fields = list(table.values())
            self.assertEqual(len(fields), len(set(fields)), side)

    def test_a_row_that_names_its_own_unit_is_translated(self) -> None:
        """Some of Mistral's older model pages -- Magistral Medium, Magistral Small,
        Mistral 7B -- state the unit inside the row's label rather than in `unit`: "Input
        (/M tokens)" and "Output (/M tokens)", with `unit` null, and both rows carrying
        the direction "input". The label is then the only thing saying which side each
        figure is on, and it is translated by the mapping for the reason the mapping is
        a table at all: a human writes what a row means, rather than a regex guessing at
        prose."""
        entry, notes = scrape.docs_entry(
            "magistral medium",
            {
                "isFree": False,
                "pricing": [
                    {"direction": "input", "priceUsd": 2, "unit": None, "label": "Input (/M tokens)"},
                    {"direction": "input", "priceUsd": 5, "unit": None, "label": "Output (/M tokens)"},
                ],
            },
            self.mapping(),
        )
        self.assertEqual(notes, [])
        self.assertEqual(entry, {"in_per_mtok": 2.0, "out_per_mtok": 5.0})

    def test_every_denominator_the_docs_state_is_mapped(self) -> None:
        """Catches the gap on the day the fixtures are re-captured rather than on the
        Monday a price silently stops being published."""
        mapping = self.mapping()
        manifest = json.loads((FIXTURES / "offline.json").read_text(encoding="utf-8"))
        known = {d for table in mapping["denominators"].values() for d in table}

        for url, rel in manifest.items():
            if not url.startswith("https://docs.mistral.ai/models/"):
                continue
            _, record, _ = scrape.parse_model_page(
                (FIXTURES / rel).read_text(encoding="utf-8", errors="replace"), url
            )
            for row in record.get("pricing") or []:
                if row.get("priceUsd") == 0:
                    continue
                self.assertIn(row.get("unit"), known, f"{url}: {row}")


if __name__ == "__main__":
    unittest.main()
