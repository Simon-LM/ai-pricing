"""Tests for the Eden AI scraper, and for what happens when things break.

Standard library only: `python3 -m unittest discover tests`.

Every scenario asserts the same thing at the end, through `assert_current_untouched`:
pricing.json is byte-for-byte what it was. That is the property the whole design
exists to protect -- a stale price whose date the user can see is far better than a
wrong one they cannot.

Eden AI's source is a JSON API rather than a marketing page, so the failure modes
worth testing are different from Mistral's and OVH's. There is no label to rename
and no card to lose; what can go wrong is the payload changing shape, a list price
and an effective price diverging for a reason the payload does not itself explain,
and per-token figures being scaled to per-million carelessly enough to publish
floating-point noise.

Cross-file consistency checks -- does providers.edenai in the committed pricing.json
actually match scripts/providers/edenai/mapping.json -- live here too: they are
statements about Eden AI specifically, not about the shared schema.
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import unittest
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
# The repository root too, so `tests.published` resolves both under
# `unittest discover` and when this file is run directly as a script.
sys.path.insert(0, str(REPO_ROOT))

# Imported via the providers.edenai package, not a flat `import scrape` off a
# directly-inserted directory: every provider's scraper is a module literally named
# scrape.py, and a flat import would collide in sys.modules the moment two test
# files run in the same process (as `unittest discover` does).
from providers.edenai import scrape  # noqa: E402
import pricing_validate as validate  # noqa: E402
from pricing_validate import JSONDict  # noqa: E402
from tests.published import (  # noqa: E402
    assert_price_fields_are_producible,
    published_file,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "edenai"
MODELS_OK = FIXTURES / "models_ok.json"
BASELINE_JSON = FIXTURES / "baseline.json"

# Not REPO_ROOT / "pricing.json": a refresh points this at the candidate it is
# about to commit, so these checks run on the bytes about to be published.
PRICING_JSON = published_file()
MAPPING_JSON = REPO_ROOT / "scripts" / "providers" / "edenai" / "mapping.json"

FIXED_NOW = "2026-08-10T06:00:00Z"


def mutate(source: str, old: str, new: str, expected_count: int | None = 1) -> str:
    """Replace `old` with `new`, checking first that there was something to replace."""
    found = source.count(old)
    if found == 0 or (expected_count is not None and found != expected_count):
        raise AssertionError(
            f"fixture drift: expected {expected_count or 'at least one'} occurrence(s) of "
            f"{old!r}, found {found}. Re-capture tests/fixtures/edenai/models_ok.json "
            f"from the endpoint."
        )
    return source.replace(old, new)


def nested_shape(body: str) -> str:
    """The same listings, in the shape the endpoint moved to on 2026-12-03.

    One entry per model, the endpoints it is sold at nested under `endpoints`. The outer
    entry carries a bare `id` and names the model's AUTHOR in `owned_by`, where the
    listings name the host: so this also states that the nested level is what gets read.
    """
    models = []
    for listing in json.loads(body)["data"]:
        _host, _, bare = listing["id"].partition("/")
        models.append(
            {
                "id": bare,
                "owned_by": "the-author",
                "pricing_endpoint": listing["id"],
                "pricing": listing["pricing"],
                "endpoints": [listing],
            }
        )
    return json.dumps({"object": "list", "data": models})


class ScrapeTestCase(unittest.TestCase):
    """Base class: gives each test a private copy of pricing.json and an output dir."""

    maxDiff = None

    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

        self.out_dir = self.tmp / "out"
        self.current = self.tmp / "pricing.json"
        shutil.copy2(BASELINE_JSON, self.current)
        self.current_bytes = self.current.read_bytes()

        self.source = self.tmp / "models.json"

    def run_scrape(self, body: str, now: str = FIXED_NOW, mapping: Path = MAPPING_JSON) -> tuple[int, str, str]:
        self.source.write_text(body, encoding="utf-8")
        argv = [
            "--out-dir", str(self.out_dir),
            "--current", str(self.current),
            "--mapping", str(mapping),
            "--html", str(self.source),
            "--now", now,
        ]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = scrape.main(argv)
        return code, out.getvalue(), err.getvalue()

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
        return self.candidate(name)["providers"]["edenai"]

    def notes(self) -> str:
        return (self.out_dir / "notes.txt").read_text(encoding="utf-8")

    @property
    def models_ok(self) -> str:
        return MODELS_OK.read_text(encoding="utf-8")


class TestUnchanged(ScrapeTestCase):
    def test_the_fixture_reproduces_the_baseline_exactly(self) -> None:
        code, stdout, _ = self.run_scrape(self.models_ok)
        self.assertEqual(code, 0)
        self.assertIn("unchanged", stdout)
        self.assertFalse((self.out_dir / "updated.json").exists())
        self.assert_current_untouched()

    def test_only_the_mapped_upstreams_are_published(self) -> None:
        """The fixture carries six models from upstreams the mapping does not cover.
        Publishing whatever the endpoint returns would quietly add OpenAI and
        Anthropic resale prices nobody asked for or reviewed."""
        self.run_scrape(self.models_ok)
        published = self.candidate_block("stamped.json")["models"]
        upstreams = set(json.loads(MAPPING_JSON.read_text(encoding="utf-8"))["upstreams"])
        for model_id in published:
            self.assertIn(model_id.split("/", 1)[0], upstreams, model_id)
        for decoy in ("openai/", "anthropic/", "google/", "groq/", "together_ai/"):
            self.assertFalse([m for m in published if m.startswith(decoy)], decoy)

    def test_other_providers_blocks_are_never_touched(self) -> None:
        doc = json.loads(self.current_bytes)
        doc["providers"]["acme"] = {
            "checked_utc": "2020-01-01T00:00:00Z",
            "updated": "2020-01-01",
            "source": "https://example.invalid/pricing",
            "currency": "GBP",
            "models": {"a-model": {"in_per_mtok": 1.0, "display_name": "A Model"}},
        }
        self.current.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        self.current_bytes = self.current.read_bytes()

        self.run_scrape(self.models_ok)
        candidate = self.candidate("stamped.json")
        self.assertEqual(candidate["providers"]["acme"], doc["providers"]["acme"])
        self.assertEqual(
            list(candidate["providers"]), list(doc["providers"]), "provider key order was rewritten"
        )
        self.assert_current_untouched()


class TestPerMillionScaling(unittest.TestCase):
    """Eden states a price per single token; this file publishes per million. Done
    with a plain float multiply, that is not a formatting nit -- it publishes
    0.39999999999999997 for a price of $0.40, on 48 of this provider's figures, and
    makes them churn in a diff a human is supposed to read for real movements."""

    def test_round_prices_stay_round(self) -> None:
        for raw, expected in ((4e-07, 0.4), (2e-07, 0.2), (1e-07, 0.1), (5e-08, 0.05), (1.5e-06, 1.5)):
            with self.subTest(raw=raw):
                self.assertEqual(scrape.per_million(raw), expected)
                self.assertEqual(repr(scrape.per_million(raw)), repr(expected))

    def test_noise_the_endpoint_itself_states_is_dropped(self) -> None:
        """Eden's `@eu` figures, November 2026: the binary tail is in the source."""
        for raw, expected in ((4.4000000000000004e-08, 0.044), (7.700000000000001e-08, 0.077)):
            with self.subTest(raw=raw):
                self.assertEqual(repr(scrape.per_million(raw)), repr(expected))

    def test_a_precise_converted_price_keeps_every_digit(self) -> None:
        self.assertEqual(scrape.per_million(6.715796448686838e-07), 0.6715796448686838)

    def test_the_naive_multiply_really_would_be_wrong(self) -> None:
        """Guards the reason this helper exists. If a future Python makes the naive
        form exact, this test says so rather than leaving dead cleverness behind."""
        self.assertNotEqual(4e-07 * 1_000_000, 0.4)

    def test_genuine_long_decimals_are_preserved_not_rounded(self) -> None:
        """Scaleway's figures really do carry many decimals -- Eden converts them
        from EUR. Those must survive: rounding them would invent a price."""
        self.assertEqual(scrape.per_million(2.8712497171819026e-07), 0.28712497171819026)

    def test_no_published_figure_carries_floating_point_noise(self) -> None:
        published = json.loads(PRICING_JSON.read_text(encoding="utf-8"))["providers"]["edenai"]["models"]
        for model_id, entry in published.items():
            for field, value in entry.items():
                if field not in validate.KNOWN_PRICE_FIELDS:
                    continue
                with self.subTest(model=model_id, field=field):
                    # 0.30000000000000004 and friends: a 17-significant-digit tail
                    # that ends in a run of 0s or 9s is noise, not precision.
                    text = repr(float(value))
                    self.assertFalse(
                        text.endswith("0000000000004") or "99999999999" in text,
                        f"{model_id}.{field} = {text} looks like float noise",
                    )


class TestPayloadFailures(ScrapeTestCase):
    def test_not_json_at_all(self) -> None:
        code, _, stderr = self.run_scrape("<html><body>gateway timeout</body></html>")
        self.assert_failed(code, stderr, "not valid JSON")

    def test_no_data_array(self) -> None:
        for body in ('{"object": "list"}', '{"object": "list", "data": []}', '{"data": "nope"}'):
            with self.subTest(body=body):
                code, _, stderr = self.run_scrape(body)
                self.assert_failed(code, stderr, 'no non-empty "data" array')

    def test_a_top_level_list_is_refused(self) -> None:
        code, _, stderr = self.run_scrape('[{"id": "mistral/x"}]')
        self.assert_failed(code, stderr, "not an object")

    def test_an_entry_without_a_string_id(self) -> None:
        code, _, stderr = self.run_scrape(json.dumps({"data": [{"id": 42}]}))
        self.assert_failed(code, stderr, 'no string "id"')

    def test_listings_nested_under_their_model_are_the_ones_read(self) -> None:
        """2026-12-03: the endpoint answers one entry per MODEL, the priced listings
        nested under `endpoints`, and the outer `owned_by` names the author rather than
        the host. The figures published, and the ids they are keyed by, must be exactly
        the ones the flat shape published -- reading the outer entry would key 100+ models
        by bare id and drop every host with them."""
        code, stdout, stderr = self.run_scrape(nested_shape(self.models_ok))
        self.assertEqual(code, 0, stderr)
        self.assertIn("unchanged", stdout)
        self.assert_current_untouched()

    def test_an_entry_whose_endpoints_list_is_empty(self) -> None:
        body = json.dumps({"data": [{"id": "codestral-2405", "endpoints": []}]})
        code, _, stderr = self.run_scrape(body)
        self.assert_failed(code, stderr, "not a non-empty list")


class TestLongContextPrices(ScrapeTestCase):
    """Eden states the rates past a prompt size in the field name itself:
    `input_cost_per_token_above_200k_tokens` is the input rate past 200 000 tokens."""

    MODEL = "xai/grok-4.5"

    def test_rates_and_threshold_are_read_off_the_field_names(self) -> None:
        code, _, stderr = self.run_scrape(self.models_ok)
        self.assertEqual(code, 0, stderr)
        grok = self.candidate_block("stamped.json")["models"][self.MODEL]
        self.assertEqual(grok["long_context_threshold"], 200000)
        self.assertEqual((grok["in_per_mtok_long_context"], grok["out_per_mtok_long_context"]), (4.0, 12.0))
        self.assertEqual(grok["cache_read_per_mtok_long_context"], 0.6)

    def test_a_model_stating_two_thresholds_publishes_neither(self) -> None:
        """One threshold per entry: picking one would understate the bill past the other."""
        doc = json.loads(self.models_ok)
        entry = next(e for e in doc["data"] if e["id"] == self.MODEL)
        for prices in (entry["pricing"], entry["list_pricing"]):
            prices["input_cost_per_token_above_128k_tokens"] = 3e-06
        code, _, stderr = self.run_scrape(json.dumps(doc))
        self.assertEqual(code, 0, stderr)
        block = json.loads((self.out_dir / "updated.json").read_text(encoding="utf-8"))["providers"]["edenai"]
        grok = block["models"][self.MODEL]
        self.assertFalse([k for k in grok if "long_context" in k])
        self.assertIn(f"{self.MODEL}: long-context prices stated at 2 thresholds", self.notes())


class TestDuplicatedIds(ScrapeTestCase):
    """Eden listed `mistral/mistral-large-4` twice, at two prices, from 2026-10-06, and
    refusing the whole list for it stopped every Eden price for four weeks. A model
    listed twice at different prices is now held alone, until a human picks."""

    TINY = "mistral/mistral-tiny-latest"

    def body_with(self, *extra: JSONDict) -> str:
        doc = json.loads(self.models_ok)
        doc["data"].extend(extra)
        return json.dumps(doc)

    def tiny_copy(self, factor: float = 1.0, created: int = 1791294122, model_id: str = TINY) -> JSONDict:
        doc = json.loads(self.models_ok)
        entry = next(e for e in doc["data"] if e["id"] == self.TINY)
        entry["id"], entry["created"] = model_id, created
        for prices in (entry["pricing"], entry["list_pricing"]):
            prices["input_cost_per_token"] = prices["input_cost_per_token"] * factor
        return entry

    def mapping_with_choice(self, model_id: str, created: int) -> Path:
        mapping = json.loads(MAPPING_JSON.read_text(encoding="utf-8"))
        mapping["duplicate_choices"] = {model_id: {"created": created, "why": "test"}}
        path = self.tmp / "mapping.json"
        path.write_text(json.dumps(mapping), encoding="utf-8")
        return path

    def published_block(self) -> JSONDict:
        name = "updated.json" if (self.out_dir / "updated.json").exists() else "stamped.json"
        return self.candidate_block(name)

    def test_the_same_entry_listed_twice_is_one_model(self) -> None:
        code, _, stderr = self.run_scrape(self.body_with(self.tiny_copy(created=1780673223)))
        self.assertEqual(code, 0, stderr)
        entry = self.published_block()["models"][self.TINY]
        self.assertNotIn("disputed_since", entry)
        self.assertEqual(entry["in_per_mtok"], 0.25)
        self.assertEqual(self.notes(), "")

    def test_two_prices_hold_that_model_alone(self) -> None:
        code, _, stderr = self.run_scrape(self.body_with(self.tiny_copy(factor=1.2)))
        self.assertEqual(code, 0, stderr)
        block = self.published_block()
        tiny = block["models"][self.TINY]
        self.assertEqual(tiny["in_per_mtok"], 0.25, "a held model keeps its published price")
        self.assertEqual(tiny["disputed_since"], FIXED_NOW[:10])
        self.assertIn(f"{self.TINY}: listed 2 times at different prices", self.notes())
        self.assertIn("duplicate_choices", self.notes())
        others = [e for m, e in block["models"].items() if m != self.TINY]
        self.assertTrue(others and all("disputed_since" not in e for e in others))
        self.assert_current_untouched()

    def test_a_human_pick_settles_it(self) -> None:
        mapping = self.mapping_with_choice(self.TINY, 1791294122)
        code, _, stderr = self.run_scrape(self.body_with(self.tiny_copy(factor=1.2)), mapping=mapping)
        self.assertEqual(code, 0, stderr)
        tiny = self.published_block()["models"][self.TINY]
        self.assertNotIn("disputed_since", tiny)
        self.assertEqual(tiny["in_per_mtok"], scrape.per_million(2.5e-07 * 1.2))
        self.assertNotIn(self.TINY, self.notes())

    def test_a_pick_that_matches_no_entry_holds_it_again(self) -> None:
        mapping = self.mapping_with_choice(self.TINY, 1)
        code, _, stderr = self.run_scrape(self.body_with(self.tiny_copy(factor=1.2)), mapping=mapping)
        self.assertEqual(code, 0, stderr)
        self.assertIn("disputed_since", self.published_block()["models"][self.TINY])
        self.assertIn("matches none of them", self.notes())

    def test_a_disputed_model_never_published_is_left_out(self) -> None:
        new_id = "mistral/brand-new-model"
        body = self.body_with(
            self.tiny_copy(model_id=new_id, created=1), self.tiny_copy(factor=1.2, model_id=new_id, created=2)
        )
        code, _, stderr = self.run_scrape(body)
        self.assertEqual(code, 0, stderr)
        self.assertNotIn(new_id, self.published_block()["models"])
        self.assertIn(f"{new_id}: never published before", self.notes())


class TestModelSetDrift(ScrapeTestCase):
    """Eden's catalogue moves every week. The mapping names upstreams, never models, so
    this is the ordinary case rather than the exceptional one."""

    def test_a_model_that_disappears_is_kept_with_its_last_prices_and_a_date(self) -> None:
        body = mutate(self.models_ok, '"id": "xai/grok-4.5"', '"id": "xai/grok-4.5-renamed"')
        code, _, _ = self.run_scrape(body)
        self.assertEqual(code, 0)

        models = self.candidate_block("updated.json")["models"]
        published = json.loads(self.current_bytes)["providers"]["edenai"]["models"]["xai/grok-4.5"]

        self.assertEqual(models["xai/grok-4.5"]["absent_since"], FIXED_NOW[:10])
        self.assertEqual(models["xai/grok-4.5"]["in_per_mtok"], published["in_per_mtok"])
        self.assertNotIn("absent_since", models["xai/grok-4.5-renamed"])
        self.assertIn("no longer offered", self.notes())
        self.assert_current_untouched()

    def test_a_new_model_from_a_mapped_upstream_is_published(self) -> None:
        """Eden states the id and the price itself, so there is nothing for a human to
        translate and nothing to wait for. The figure still has to pass the bounds and
        the change-factor limit, which is what a reviewer would actually have caught."""
        payload = json.loads(self.models_ok)
        newcomer = dict(payload["data"][0])
        newcomer["id"] = "mistral/mistral-brand-new"
        newcomer["model_name"] = "mistral-brand-new"
        newcomer["owned_by"] = "mistral"
        payload["data"].append(newcomer)
        code, stdout, _ = self.run_scrape(json.dumps(payload))

        self.assertEqual(code, 0)
        self.assertIn("+ mistral/mistral-brand-new: added", stdout)
        self.assertIn("mistral/mistral-brand-new", self.candidate_block("updated.json")["models"])
        self.assertEqual(self.notes(), "", "a model being added is not something to alert about")
        self.assert_current_untouched()

    def test_a_new_model_from_an_unmapped_upstream_is_ignored(self) -> None:
        """The counterpart: Eden adding a Cohere model is none of this block's
        business and must not fail the weekly run."""
        payload = json.loads(self.models_ok)
        newcomer = dict(payload["data"][0])
        newcomer["id"] = "cohere/command-r-plus"
        newcomer["owned_by"] = "cohere"
        payload["data"].append(newcomer)
        code, stdout, _ = self.run_scrape(json.dumps(payload))
        self.assertEqual(code, 0)
        self.assertIn("unchanged", stdout)


class TestPriceFailures(ScrapeTestCase):
    def test_a_missing_required_price_is_refused(self) -> None:
        payload = json.loads(self.models_ok)
        for entry in payload["data"]:
            if entry["id"] == "mistral/codestral-latest":
                # Dropped from BOTH objects: removing it from list_pricing alone
                # makes the two disagree, and the discount guard fires first --
                # which is correct behaviour, but not what this test is about.
                del entry["list_pricing"]["output_cost_per_token"]
                entry["pricing"] = entry["list_pricing"]
        code, _, stderr = self.run_scrape(json.dumps(payload))
        self.assert_failed(code, stderr, "mistral/codestral-latest", "output_cost_per_token")

    def test_a_missing_optional_price_is_simply_absent(self) -> None:
        """cache_read is optional: 39 of 103 models state it. A model losing it must
        drop the field, not fail the run."""
        payload = json.loads(self.models_ok)
        for entry in payload["data"]:
            entry["list_pricing"].pop("cache_read_input_token_cost", None)
            entry["pricing"] = entry["list_pricing"]
        code, stdout, _ = self.run_scrape(json.dumps(payload))
        self.assertEqual(code, 0)
        self.assertIn("changed", stdout)
        published = self.candidate_block("updated.json")["models"]
        self.assertFalse([m for m, e in published.items() if "cache_read_per_mtok" in e])

    def test_a_non_numeric_price_is_refused(self) -> None:
        payload = json.loads(self.models_ok)
        for entry in payload["data"]:
            if entry["id"] == "xai/grok-4.5":
                entry["list_pricing"]["input_cost_per_token"] = "2e-06"
                entry["pricing"] = entry["list_pricing"]
        code, _, stderr = self.run_scrape(json.dumps(payload))
        self.assert_failed(code, stderr, "xai/grok-4.5", "not a number")

    def test_a_discounted_read_is_refused(self) -> None:
        """An unauthenticated read must never be trusted to a lower rate the response
        does not itself explain: with no `discount` stated, the gap could be a price
        only this caller can get, wrong for every consumer of this file."""
        payload = json.loads(self.models_ok)
        for entry in payload["data"]:
            if entry["id"] == "mistral/codestral-latest":
                entry["pricing"] = dict(entry["list_pricing"])
                entry["pricing"]["input_cost_per_token"] = 1e-07
        code, _, stderr = self.run_scrape(json.dumps(payload))
        self.assert_failed(code, stderr, "list_pricing and pricing disagree")

    def test_an_absurd_figure_is_refused(self) -> None:
        payload = json.loads(self.models_ok)
        for entry in payload["data"]:
            if entry["id"] == "xai/grok-4.5":
                entry["list_pricing"]["input_cost_per_token"] = 0.5  # $500k per Mtok
                entry["pricing"] = entry["list_pricing"]
        code, _, stderr = self.run_scrape(json.dumps(payload))
        self.assert_failed(code, stderr, "outside the plausible range")

    def test_a_figure_that_moves_too_far_is_refused(self) -> None:
        payload = json.loads(self.models_ok)
        for entry in payload["data"]:
            if entry["id"] == "xai/grok-4.5":
                entry["list_pricing"]["input_cost_per_token"] = 2e-05  # x10
                entry["pricing"] = entry["list_pricing"]
        code, _, stderr = self.run_scrape(json.dumps(payload))
        self.assert_failed(code, stderr, "factor of", "Refusing to publish")


class TestFreeModels(ScrapeTestCase):
    """Eden resells models its upstream gives away, and states them at 0.

    Until 2026-11-26 the scraper had no reading for that: `0.0` is below
    check_price's plausibility floor, so seven OVHcloud `Olala` routes arriving free
    stopped the whole run and nothing was published -- not the free models, and not
    the price movements of the hundred others. The convention the file already uses
    for a free model is `free: true` with no price field at all, which is what the
    OVH scraper writes; these tests pin that this one does the same.
    """

    FREE_ID = "ovhcloud/Qwen3.5-9B"
    PRICED_ID = "mistral/codestral-latest"

    def zero(self, payload: JSONDict, model_id: str) -> None:
        """State every figure Eden publishes for one model as 0, as it does for Olala."""
        for entry in payload["data"]:
            if entry["id"] != model_id:
                continue
            for raw in (entry["list_pricing"], entry["pricing"]):
                for api_field in raw:
                    raw[api_field] = 0

    def test_a_model_stated_at_zero_is_published_free(self) -> None:
        payload = json.loads(self.models_ok)
        self.zero(payload, self.FREE_ID)
        code, stdout, _ = self.run_scrape(json.dumps(payload))

        self.assertEqual(code, 0)
        self.assertIn("changed", stdout)
        entry = self.candidate_block("updated.json")["models"][self.FREE_ID]

        self.assertIs(entry["free"], True)
        self.assertEqual(entry["display_name"], "Qwen3.5-9B")
        self.assertFalse(
            [k for k in entry if k.endswith("_per_mtok")],
            "a free model was published with a price field beside `free`",
        )

    def test_the_other_models_keep_their_prices(self) -> None:
        """The failure this replaces stopped the run for everyone. A free model must
        not cost the hundred priced ones their figures."""
        payload = json.loads(self.models_ok)
        self.zero(payload, self.FREE_ID)
        code, _, _ = self.run_scrape(json.dumps(payload))
        self.assertEqual(code, 0)

        models = self.candidate_block("updated.json")["models"]
        self.assertIn("in_per_mtok", models[self.PRICED_ID])
        published = json.loads(BASELINE_JSON.read_text(encoding="utf-8"))["providers"]["edenai"]["models"]
        self.assertEqual(
            models[self.PRICED_ID]["in_per_mtok"], published[self.PRICED_ID]["in_per_mtok"]
        )

    def test_a_model_free_on_one_unit_and_priced_on_another_is_not_free(self) -> None:
        """`free` says there is nothing to pay at all. A model given away per token but
        billed per image is sold, and publishing it free would hide a real charge."""
        payload = json.loads(self.models_ok)
        for entry in payload["data"]:
            if entry["id"] != self.FREE_ID:
                continue
            for raw in (entry["list_pricing"], entry["pricing"]):
                raw["input_cost_per_token"] = 0
                raw["image_cost_per_image"] = 0.5
        code, _, stderr = self.run_scrape(json.dumps(payload))

        # It is not free, so the zero input figure has to reach the plausibility floor
        # rather than being published: refusing is right, publishing 0 is not.
        self.assert_failed(code, stderr, "outside the plausible range")

    def test_a_free_model_that_starts_being_charged_for_gains_its_prices(self) -> None:
        """Read off the source every week, never remembered: the day Eden charges, the
        prices simply appear and the marker simply goes."""
        payload = json.loads(self.models_ok)
        self.zero(payload, self.FREE_ID)
        self.assertEqual(self.run_scrape(json.dumps(payload))[0], 0)

        # Publish the free state, then price the model again on a second run.
        free_block = self.candidate("updated.json")
        self.current.write_text(json.dumps(free_block), encoding="utf-8")
        self.current_bytes = self.current.read_bytes()

        priced = json.loads(self.models_ok)
        code, stdout, _ = self.run_scrape(json.dumps(priced))

        self.assertEqual(code, 0)
        self.assertIn("changed", stdout)
        entry = self.candidate_block("updated.json")["models"][self.FREE_ID]
        self.assertNotIn("free", entry)
        self.assertIn("in_per_mtok", entry)

    def test_the_published_file_uses_the_marker_and_never_a_zero_price(self) -> None:
        """The schema already forbids `free` and a price together, so a block that ever
        carried a 0 price would be a different, quieter bug: nothing to read it as."""
        published = json.loads(PRICING_JSON.read_text(encoding="utf-8"))["providers"]["edenai"]["models"]
        for model_id, entry in published.items():
            for field, value in entry.items():
                if field.endswith("_per_mtok"):
                    self.assertNotEqual(value, 0, f"{model_id}.{field} is published at 0")


class TestPublicDiscount(ScrapeTestCase):
    """Eden can run a promotion and say so, per model, in the payload itself:
    `"discount": 0.5`, with `pricing` holding the discounted figures. That is a price
    every caller of the endpoint is offered, so it is the honest figure to publish --
    where the old guard published the list price and stopped instead. What must still
    stop the run: a divergence the response does not explain, or explains only in
    part."""

    # The two Mistral models Eden added on 2026-10-06 with a public 50%-off launch
    # promotion, figures copied from the response.
    LISTED = {
        "cache_read_input_token_cost": 1.4e-07,
        "input_cost_per_token": 1.36e-06,
        "output_cost_per_token": 4.18e-06,
    }
    DISCOUNTED = {
        "cache_read_input_token_cost": 7e-08,
        "input_cost_per_token": 6.8e-07,
        "output_cost_per_token": 2.09e-06,
    }

    def promoted_payload(self, model_ids: tuple[str, ...], priced: JSONDict, discount: object) -> str:
        """The fixture, plus `model_ids` added as the endpoint served them: a stated
        `discount` and `pricing` holding `priced`."""
        payload = json.loads(self.models_ok)
        template = next(e for e in payload["data"] if e["id"] == "mistral/codestral-latest")
        for model_id in model_ids:
            entry = dict(template)
            entry.update(
                {
                    "id": model_id,
                    "model_name": model_id.split("/", 1)[1],
                    "discount": discount,
                    "list_pricing": dict(self.LISTED),
                    "pricing": dict(priced),
                }
            )
            payload["data"].append(entry)
        return json.dumps(payload)

    def test_the_captured_launch_promotion_is_published_at_the_discounted_price(self) -> None:
        body = self.promoted_payload(
            ("mistral/mistral-large-4", "mistral/mistral-large-4-0"), self.DISCOUNTED, 0.5
        )
        code, stdout, _ = self.run_scrape(body)
        self.assertEqual(code, 0)
        self.assertIn("changed", stdout)
        self.assertIn("+ mistral/mistral-large-4: added", stdout)
        self.assertIn("+ mistral/mistral-large-4-0: added", stdout)

        models = self.candidate_block("updated.json")["models"]
        for model_id in ("mistral/mistral-large-4", "mistral/mistral-large-4-0"):
            with self.subTest(model=model_id):
                self.assertEqual(models[model_id]["in_per_mtok"], 0.68)
                self.assertEqual(models[model_id]["out_per_mtok"], 2.09)
                self.assertEqual(models[model_id]["cache_read_per_mtok"], 0.07)
        # A model being added is not something to alert anyone about.
        self.assertEqual(self.notes(), "")
        self.assert_current_untouched()

    def test_a_divergence_the_response_does_not_explain_is_refused(self) -> None:
        half = {field: value * 0.5 for field, value in self.LISTED.items()}
        partly = {**half, "output_cost_per_token": self.LISTED["output_cost_per_token"]}
        cases = {
            "no discount stated at all": (None, half, "no `discount`"),
            "discount stated but applied to only some figures": (0.5, partly, "output_cost_per_token"),
            "discount stated that does not match the figures": (0.3, half, "scaled by the"),
            "a `discount` that is not a fraction": ("0.5", half, "not a fraction"),
        }
        for name, (discount, priced, fragment) in cases.items():
            with self.subTest(case=name):
                code, _, stderr = self.run_scrape(
                    self.promoted_payload(("mistral/mistral-large-4",), priced, discount)
                )
                self.assert_failed(code, stderr, "list_pricing and pricing disagree", fragment)

    def test_the_comparison_is_made_in_edens_arithmetic_not_a_decimal_one(self) -> None:
        """35% off 1.5e-07 per token is 9.749999999999999e-08 in the response itself:
        Eden scales in binary floating point, and a decimal re-derivation of the same
        discount (9.75e-08) disagrees with Eden's own bytes. 61 of the 79 models it
        served on 2026-10-12 were like this, so the guard must reproduce Eden's
        multiplication rather than insist on one Eden did not perform."""
        self.assertEqual(repr(1.5e-07 * (1 - 0.35)), "9.749999999999999e-08")
        self.assertNotEqual(
            Decimal(repr(1.5e-07)) * (Decimal(1) - Decimal("0.35")),
            Decimal(repr(9.749999999999999e-08)),
        )
        self.assertIsNone(
            scrape.unexplained_by_public_discount(
                {"input_cost_per_token": 1.5e-07},
                {"input_cost_per_token": 9.749999999999999e-08},
                0.35,
            )
        )
        # The exactness cuts both ways: the decimal ideal, which Eden did not compute,
        # is refused.
        self.assertIsNotNone(
            scrape.unexplained_by_public_discount(
                {"input_cost_per_token": 1.5e-07},
                {"input_cost_per_token": 9.75e-08},
                0.35,
            )
        )

    def test_the_comparison_walks_into_the_nested_price_objects(self) -> None:
        """Some mapped models carry `search_context_cost_per_query`, an object of three
        figures rather than one number; the discount has to account for those too."""
        listed = {
            "input_cost_per_token": 1.5e-06,
            "search_context_cost_per_query": {
                "search_context_size_low": 0.028,
                "search_context_size_medium": 0.028,
                "search_context_size_high": 0.028,
            },
        }
        effective = {
            "input_cost_per_token": 7.5e-07,
            "search_context_cost_per_query": {
                "search_context_size_low": 0.014,
                "search_context_size_medium": 0.014,
                "search_context_size_high": 0.014,
            },
        }
        self.assertIsNone(scrape.unexplained_by_public_discount(listed, effective, 0.5))
        effective["search_context_cost_per_query"]["search_context_size_high"] = 0.02
        reason = scrape.unexplained_by_public_discount(listed, effective, 0.5)
        self.assertIn("search_context_size_high", reason or "")


class TestPriceChange(ScrapeTestCase):
    def test_a_real_change_produces_a_candidate_not_a_publication(self) -> None:
        payload = json.loads(self.models_ok)
        for entry in payload["data"]:
            if entry["id"] == "mistral/mistral-medium-2604":
                entry["list_pricing"]["input_cost_per_token"] = 2e-06
                entry["pricing"] = entry["list_pricing"]
        code, stdout, _ = self.run_scrape(json.dumps(payload))
        self.assertEqual(code, 0)
        self.assertIn("changed", stdout)
        self.assertIn("mistral/mistral-medium-2604", stdout)
        updated = self.candidate_block("updated.json")
        self.assertEqual(updated["models"]["mistral/mistral-medium-2604"]["in_per_mtok"], 2.0)
        self.assert_current_untouched()


class TestPublishedFileMatchesEdenAI(unittest.TestCase):
    maxDiff = None

    def block(self) -> JSONDict:
        return json.loads(PRICING_JSON.read_text(encoding="utf-8"))["providers"]["edenai"]

    def test_the_committed_file_matches_the_mapping(self) -> None:
        """There is no model list to agree with any more, so what is checked is what the
        mapping still decides: where the figures come from and what currency they are
        in."""
        published = self.block()
        mapping = json.loads(MAPPING_JSON.read_text(encoding="utf-8"))
        self.assertEqual(published["source"], mapping["source"])
        self.assertEqual(published["currency"], mapping["currency"])

        # The mapping's fields, and the long-context rates scrape.py reads off Eden's
        # field names (`_above_<n>k_tokens`) rather than out of the mapping.
        producible = set(mapping["fields"]) | set(scrape._LONG_CONTEXT_TARGET.values())
        assert_price_fields_are_producible(self, published["models"], producible)

    def test_the_model_list_is_declared_a_json_endpoint(self) -> None:
        """Eden's source is an API, not a page. Declared `html` it would be asked for
        as HTML and held to the 10 kB page floor, which is a rule about marketing
        copy rather than about data."""
        mapping = json.loads(MAPPING_JSON.read_text(encoding="utf-8"))
        self.assertEqual(mapping["format"], "json")

    def test_every_key_is_prefixed_by_a_mapped_upstream(self) -> None:
        """Eden's model id namespaces the upstream, and the key is that whole id --
        it is the exact string a consumer passes to Eden's API."""
        mapping = json.loads(MAPPING_JSON.read_text(encoding="utf-8"))
        upstreams = set(mapping["upstreams"])
        for model_id in self.block()["models"]:
            self.assertIn("/", model_id, model_id)
            self.assertIn(model_id.split("/", 1)[0], upstreams, model_id)

    def test_the_published_figures_have_room_to_fall(self) -> None:
        for model_id, entry in self.block()["models"].items():
            for field, value in entry.items():
                if field not in validate.KNOWN_PRICE_FIELDS:
                    continue
                low, _ = validate.PRICE_BOUNDS.get(field, (validate.MIN_PLAUSIBLE, validate.MAX_PLAUSIBLE))
                with self.subTest(model=model_id, field=field):
                    self.assertGreaterEqual(
                        float(value), low * validate.MAX_CHANGE_FACTOR,
                        "too close to the floor: a real price cut would fail the job",
                    )

    def test_the_fixture_baseline_is_valid(self) -> None:
        validate.validate_document(json.loads(BASELINE_JSON.read_text(encoding="utf-8")))


class TestMapping(unittest.TestCase):
    def mapping(self) -> JSONDict:
        return json.loads(MAPPING_JSON.read_text(encoding="utf-8"))

    def test_the_mapping_is_shaped_as_the_scraper_expects(self) -> None:
        mapping = self.mapping()
        self.assertTrue(mapping["upstreams"])
        for field, spec in mapping["fields"].items():
            self.assertIn(field, validate.KNOWN_PRICE_FIELDS, field)
            self.assertTrue(spec["api_field"], field)

    def test_there_is_no_model_list(self) -> None:
        """Load-bearing, not pedantry. A hand-written model list is exactly what made a
        single retired model block 102 correct prices, and re-adding one would bring
        that back without anything else in the tests noticing."""
        self.assertNotIn("models", self.mapping())

    def test_upstreams_are_unique_and_sorted(self) -> None:
        upstreams = self.mapping()["upstreams"]
        self.assertEqual(len(upstreams), len(set(upstreams)))
        self.assertEqual(upstreams, sorted(upstreams))


if __name__ == "__main__":
    unittest.main()
