"""Tests for scripts/providers/openai/scrape.py.

The fixture is OpenAI's pricing page as Markdown, `pricing.md`, as served on 2026-11-18,
whole. The figures asserted below were read off that page by a human, and every row of
the flagship models' Standard table is checked against what is published.

That capture is the one where the page headed the Flex tab with a `### Flex pricing data`
heading rather than `#### Flex`, stated Ultrafast's promotion and list prices in two
tables under one speed, and split the legal models into `(short context)` and
`(long context)` rows: the three shapes the tests below pin.

One sentence of it is not the 2026-11-18 wording: the long context note is the one the
page carries since 2026-12-16, "Use **Short** for up to 272,000 input tokens. Above that,
use **Long** where available." (it read "Short context: ≤272K input tokens. Long context:
>272K input tokens." until then: the same threshold, written another way). The rest of
the capture is untouched. The sentence the page added beside it -- saying the long rates
apply to the entire request for one model -- is deliberately left out of the capture and
put back by the tests that pin it, so that a model named in it cannot change what every
other test in this file publishes.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import unittest
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
sys.path.insert(0, str(REPO_ROOT))

# Via the package, not a flat `import scrape`: every provider's scraper is named
# scrape.py, and `unittest discover` runs them all in one process.
from providers.openai import scrape  # noqa: E402
import pricing_validate as validate  # noqa: E402
from pricing_validate import JSONDict  # noqa: E402
from tests.published import published_file  # noqa: E402

FIXTURES = REPO_ROOT / "tests" / "fixtures" / "openai"
PRICING_OK = FIXTURES / "pricing_ok.md"
BASELINE_JSON = FIXTURES / "baseline.json"
MAPPING_JSON = REPO_ROOT / "scripts" / "providers" / "openai" / "mapping.json"
MAPPING = json.loads(MAPPING_JSON.read_text(encoding="utf-8"))
PRICING_JSON = published_file()

FIXED_NOW = "2026-11-10T10:00:00Z"

# The page's long context note, as it has read since 2026-12-16, and the rule it states
# beside it for one model. Both are put into a copy of the fixture by the tests that pin
# them; the fixture itself carries the note and not the rule.
NOTE = "Use **Short** for up to 272,000 input tokens. Above that, use **Long** where available."
ENTIRE_REQUEST = (" For [GPT‑6 Astra](https://developers.openai.com/api/docs/models/gpt-6-astra),"
                  " Long rates apply to the entire request.")
ENTIRE_REQUEST_UNPRICED = ("For [GPT‑9.9 Vega](https://developers.openai.com/api/docs/models/"
                           "gpt-9.9-vega), Long rates apply to the entire request.")

# The note as the page has worded it since 2026-12-18: lower case "use", "requests with"
# inserted, "including cached input" added, and the rule stated globally rather than for
# one model. Put into a copy of the fixture by the test that pins it.
NOTE_2026_12_18 = ("For models and service tiers with **Long** rates, use **Short** for"
                   " requests with up to 272,000 input tokens, including cached input."
                   " Above 272,000 input tokens, Long rates apply to all input and output"
                   " tokens in that request.")


class ScrapeTestCase(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.out_dir = self.tmp / "out"
        self.current = self.tmp / "pricing.json"
        self.current.write_bytes(BASELINE_JSON.read_bytes())
        self.current_bytes = self.current.read_bytes()
        self.page = PRICING_OK.read_text(encoding="utf-8")

    def run_scrape(self, page: str | None = None, mapping: Path = MAPPING_JSON) -> tuple[int, str, str]:
        source = self.tmp / "pricing.md"
        source.write_text(self.page if page is None else page, encoding="utf-8")
        argv = ["--out-dir", str(self.out_dir), "--current", str(self.current), "--mapping", str(mapping),
                "--html", str(source), "--now", FIXED_NOW]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = scrape.main(argv)
        return code, out.getvalue(), err.getvalue()

    def published(self) -> dict[str, JSONDict]:
        name = "updated.json" if (self.out_dir / "updated.json").exists() else "stamped.json"
        return json.loads((self.out_dir / name).read_text(encoding="utf-8"))["providers"]["openai"]["models"]

    def notes(self) -> str:
        return (self.out_dir / "notes.txt").read_text(encoding="utf-8")

    def edited(self, old: str, new: str, count: int = 1) -> str:
        self.assertEqual(self.page.count(old), count, f"fixture drift: {old!r}")
        return self.page.replace(old, new)

    def assert_failed(self, code: int, stderr: str, fragment: str) -> None:
        self.assertEqual(code, 1, f"expected a failure, got {code}")
        self.assertFalse((self.out_dir / "stamped.json").exists())
        self.assertFalse((self.out_dir / "updated.json").exists())
        self.assertIn(fragment, stderr)
        self.assertEqual(self.current.read_bytes(), self.current_bytes)


class TestUnchanged(ScrapeTestCase):
    def test_the_fixture_reproduces_the_baseline_exactly(self) -> None:
        code, stdout, stderr = self.run_scrape()
        self.assertEqual(code, 0, stderr)
        self.assertIn("unchanged", stdout)
        self.assertFalse((self.out_dir / "updated.json").exists())
        self.assertEqual(self.notes(), "")

    def test_the_fixture_baseline_is_valid(self) -> None:
        validate.validate_document(json.loads(BASELINE_JSON.read_text(encoding="utf-8")))


class TestFigures(ScrapeTestCase):
    """Read off the page by a human on 2026-11-10."""

    def setUp(self) -> None:
        super().setUp()
        code, _, stderr = self.run_scrape()
        self.assertEqual(code, 0, stderr)
        self.models = self.published()

    def test_a_flagship_model_short_and_long_context_with_both_cache_writes(self) -> None:
        sol = self.models["gpt-6-sol"]
        self.assertEqual(
            [sol[f] for f in ("in_per_mtok", "out_per_mtok", "cache_read_per_mtok",
                              "cache_write_30m_per_mtok", "cache_write_12h_per_mtok")],
            [2.0, 10.0, 0.2, 2.5, 5.0])
        self.assertEqual(
            [sol[f + "_long_context"] for f in ("in_per_mtok", "out_per_mtok", "cache_read_per_mtok",
                                                "cache_write_30m_per_mtok", "cache_write_12h_per_mtok")],
            [4.0, 15.0, 0.4, 5.0, 10.0])
        self.assertEqual(sol["long_context_threshold"], 272001, "Short context: ≤272K input tokens")

    def test_batch_prices_go_in_the_batch_fields_long_context_included(self) -> None:
        sol = self.models["gpt-6-sol"]
        self.assertEqual((sol["in_per_mtok_batch"], sol["out_per_mtok_batch"], sol["cache_read_per_mtok_batch"]),
                         (1.0, 5.0, 0.1))
        self.assertEqual((sol["in_per_mtok_batch_long_context"], sol["cache_write_12h_per_mtok_batch_long_context"]),
                         (2.0, 5.0))

    def test_a_context_length_note_in_the_name_is_not_part_of_the_id(self) -> None:
        self.assertIn("gpt-5.5 (<272K context length)", self.page)
        self.assertEqual(self.models["gpt-5.5"]["in_per_mtok"], 5.0)
        self.assertFalse([k for k in self.models if "context length" in k])

    def test_a_dash_is_a_rate_not_sold(self) -> None:
        gpt4o = self.models["gpt-4o"]
        self.assertEqual((gpt4o["in_per_mtok"], gpt4o["cache_read_per_mtok"], gpt4o["in_per_mtok_batch"]),
                         (2.5, 1.25, 1.25))
        self.assertNotIn("cache_read_per_mtok_batch", gpt4o)
        self.assertNotIn("in_per_mtok_batch_long_context", self.models["gpt-5.5-pro"])

    def test_each_other_speed_is_an_entry_of_its_own(self) -> None:
        flex = self.models["gpt-6-luna (flex)"]
        self.assertEqual((flex["in_per_mtok"], flex["out_per_mtok"], flex["api_ids"]), (0.05, 0.25, ["gpt-6-luna"]))
        self.assertEqual(self.models["gpt-6-sol (fast)"]["in_per_mtok"], 4.0)
        self.assertEqual(self.models["gpt-6.1-sol (ultrafast)"]["out_per_mtok_long_context"], 90.0)
        self.assertEqual(self.models["gpt-5.3-codex (fast)"]["in_per_mtok"], 3.5)

    def test_the_flex_tables_are_read_as_flex(self) -> None:
        """The page headed the Flex tab `### Flex pricing data` on 2026-11-18, and a bare
        `Flex` line. Read as Batch, which is also 50% of Standard, its figures would be
        published as batch ones for the models the Batch tables leave out."""
        flex = self.models["gpt-6-astra (flex)"]
        self.assertEqual([flex[f] for f in ("in_per_mtok", "out_per_mtok", "cache_read_per_mtok",
                                            "cache_write_30m_per_mtok", "cache_write_12h_per_mtok")],
                         [5.0, 25.0, 0.5, 6.25, 12.5])
        self.assertEqual((flex["in_per_mtok_long_context"], flex["long_context_threshold"]), (10.0, 272001))
        self.assertEqual(self.models["o3 (flex)"]["cache_read_per_mtok"], 0.25)
        self.assertNotIn("cache_read_per_mtok_batch", self.models["o3"],
                         "o3's cached input is stated in the Flex table only, which is its own entry")

    def test_ultrafast_publishes_the_promotion_prices_not_the_list_ones(self) -> None:
        """Two tables state Ultrafast's prices for the GPT-6.2 models: the promotion one,
        in force through 2027-02-28 ($24 / $120), and the list one, from 2027-03-01
        ($48 / $240)."""
        astra = self.models["gpt-6.2-astra (ultrafast)"]
        self.assertEqual((astra["in_per_mtok"], astra["out_per_mtok"]), (24.0, 120.0))
        self.assertEqual((astra["in_per_mtok_long_context"], astra["out_per_mtok_long_context"]), (48.0, 180.0))
        self.assertEqual(self.models["gpt-6.2-sol (ultrafast)"]["in_per_mtok"], 6.0)
        self.assertEqual(self.models["gpt-6-astra (ultrafast)"]["in_per_mtok"], 60.0, "the older table, read as before")

    def test_the_legal_models_are_split_into_short_and_long_context_rows(self) -> None:
        """The legal models lost their single row for `(short context)` and
        `(long context)` ones, and gained GPT-6.2 Astra for Law."""
        astra = self.models["gpt-6.2-astra-law"]
        self.assertEqual([astra[f] for f in ("in_per_mtok", "out_per_mtok", "cache_read_per_mtok",
                                             "cache_write_30m_per_mtok", "cache_write_12h_per_mtok")],
                         [8.0, 40.0, 0.4, 10.0, 20.0])
        self.assertEqual([astra[f] for f in ("in_per_mtok_long_context", "out_per_mtok_long_context",
                                             "cache_read_per_mtok_long_context")], [16.0, 60.0, 0.8])
        self.assertEqual(astra["long_context_threshold"], 272001)
        self.assertEqual(self.models["gpt-6-astra-law"]["in_per_mtok_long_context"], 20.0)
        self.assertEqual(self.models["gpt-6-astra-law"]["out_per_mtok_long_context"], 75.0)

    def test_the_new_flagship_models_at_their_speeds_and_in_batch(self) -> None:
        astra = self.models["gpt-6.2-astra"]
        self.assertEqual([astra[f] for f in ("in_per_mtok", "out_per_mtok", "cache_read_per_mtok",
                                             "in_per_mtok_long_context", "in_per_mtok_batch",
                                             "in_per_mtok_batch_long_context")],
                         [8.0, 40.0, 0.4, 16.0, 4.0, 8.0])
        sol = self.models["gpt-6.2-sol"]
        self.assertEqual((sol["in_per_mtok"], sol["out_per_mtok"], sol["out_per_mtok_batch"]), (2.0, 10.0, 5.0))
        self.assertEqual(self.models["gpt-6.2-astra (fast)"]["in_per_mtok"], 16.0)
        self.assertEqual(self.models["gpt-6.2-sol (fast)"]["in_per_mtok"], 4.0)

    def test_the_new_image_models(self) -> None:
        flare = self.models["gpt-image-2.6-flare"]
        self.assertEqual((flare["image_in_per_mtok"], flare["image_out_per_mtok"],
                          flare["image_cache_read_per_mtok"]), (8.0, 30.0, 2.0))
        self.assertEqual((flare["in_per_mtok"], flare["cache_read_per_mtok"]), (5.0, 1.25))
        self.assertEqual(self.models["gpt-image-2.6-sunburst"]["image_in_per_mtok"], 8.0)

    def test_image_models_price_text_and_image_tokens_apart(self) -> None:
        image = self.models["gpt-image-2"]
        self.assertEqual((image["image_in_per_mtok"], image["image_out_per_mtok"], image["image_cache_read_per_mtok"]),
                         (8.0, 30.0, 2.0))
        self.assertEqual((image["in_per_mtok"], image["cache_read_per_mtok"]), (5.0, 1.25))
        self.assertNotIn("out_per_mtok", image)
        self.assertEqual((image["image_in_per_mtok_batch"], image["in_per_mtok_batch"]), (4.0, 2.5))

    def test_realtime_models_price_audio_text_and_image_tokens_apart(self) -> None:
        rt = self.models["gpt-realtime-2"]
        self.assertEqual((rt["audio_in_per_mtok"], rt["audio_out_per_mtok"], rt["audio_cache_read_per_mtok"]),
                         (32.0, 64.0, 0.4))
        self.assertEqual((rt["in_per_mtok"], rt["out_per_mtok"], rt["image_in_per_mtok"]), (4.0, 24.0, 5.0))

    def test_speech(self) -> None:
        self.assertEqual(self.models["tts-1"]["per_mchars"], 15.0)
        self.assertEqual(self.models["tts-1-hd"]["per_mchars"], 30.0)
        tts = self.models["gpt-4o-mini-tts"]
        self.assertEqual((tts["in_per_mtok"], tts["audio_out_per_mtok"]), (0.6, 12.0))
        self.assertEqual(self.models["gpt-live-1"]["per_conversation_minute"], 0.05)

    def test_transcription_priced_per_minute_or_in_tokens(self) -> None:
        self.assertEqual(self.models["whisper"], {"per_audio_minute": 0.006, "display_name": "Whisper"})
        self.assertEqual(self.models["gpt-transcribe"]["per_audio_minute"], 0.0045)
        tokens = self.models["gpt-4o-transcribe"]
        self.assertEqual((tokens["in_per_mtok"], tokens["out_per_mtok"]), (2.5, 10.0))
        self.assertNotIn("per_audio_minute", tokens, "the page calls its cost per minute an estimate")

    def test_restricted_models_are_not_published(self) -> None:
        self.assertIn("Trusted Access", self.page)
        self.assertFalse([k for k in self.models if "cyber" in k or "rosalind" in k])
        self.assertEqual(self.models["gpt-6-astra-law"]["in_per_mtok"], 10.0)

    def test_the_specialized_models(self) -> None:
        self.assertIs(self.models["omni-moderation-latest"]["free"], True)
        self.assertEqual(self.models["text-embedding-3-large"], {"in_per_mtok": 0.13, "display_name": "text-embedding-3-large"})
        self.assertEqual(self.models["gpt-5-search-api"]["in_per_mtok"], 1.25)

    def test_fine_tuning_is_not_published(self) -> None:
        self.assertFalse([k for k in self.models if re.search(r"-20[0-9]{2}-[0-9]{2}-[0-9]{2}$", k)])

    def test_the_tools(self) -> None:
        self.assertEqual(self.models["web_search"]["per_1k_calls"], 10.0)
        self.assertEqual(self.models["web_search_preview (other models)"]["per_1k_calls"], 25.0)
        self.assertEqual(self.models["file_search"]["per_1k_calls"], 2.5)
        self.assertEqual(self.models["file_search (storage)"]["per_gb_day"], 0.1)
        self.assertEqual(self.models["chatkit (storage)"]["per_gb_day"], 0.1)
        sizes = {k: e["per_session"] for k, e in self.models.items() if k.startswith("containers (")}
        self.assertEqual(sizes, {"containers (1 GB)": 0.03, "containers (4 GB)": 0.12,
                                 "containers (16 GB)": 0.48, "containers (64 GB)": 1.92})
        for key in sizes:
            self.assertEqual(self.models[key]["kind"], "product")

    def test_every_row_of_the_standard_flat_table_is_published_as_stated(self) -> None:
        section = self.page.split("### Standard pricing data", 1)[1].split("### Batch pricing data", 1)[0]
        table = section.split("| Model | Input | Output | Cached input |", 1)[1]
        checked = 0
        for line in table.splitlines():
            if not line.startswith("| ") or line.startswith("| ---"):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            entry = self.models[cells[0]]
            for field, cell in zip(("in_per_mtok", "out_per_mtok", "cache_read_per_mtok"), cells[1:]):
                if cell == "-":
                    self.assertNotIn(field, entry, cells[0])
                else:
                    self.assertEqual(entry[field], float(cell.lstrip("$")), cells[0])
            checked += 1
        self.assertEqual(checked, 15)


class TestSplitTranscription(ScrapeTestCase):
    def split_transcription_page(self) -> str:
        page = self.edited("\nTranscription\n", "\nSpeech and transcription\n")
        old = """| Model | Use case | Input | Output | Estimated cost |
| --- | --- | --- | --- | --- |
| gpt-realtime-translate | Live translation | - | - | $0.034 / minute |
| gpt-live-transcribe | Live transcription | - | - | $0.017 / minute |
| gpt-realtime-whisper | Live transcription | - | - | $0.017 / minute |
| gpt-transcribe | Transcription | - | - | $0.0045 / minute |
| gpt-4o-transcribe | Transcription | $2.50 | $10.00 | $0.006 / minute |
| gpt-4o-mini-transcribe | Transcription | $1.25 | $5.00 | $0.003 / minute |
| gpt-4o-transcribe-diarize | Transcription + diarization | $2.50 | $10.00 | $0.006 / minute |
| Whisper | Transcription | - | - | $0.006 / minute |
"""
        new = """| Model | Use case | Audio input | Text input | Text output | Estimated cost |
| --- | --- | --- | --- | --- | --- |
| gpt-realtime-translate | Live translation | - | - | - | $0.034 / minute |
| gpt-live-transcribe | Live transcription | - | - | - | $0.017 / minute |
| gpt-realtime-whisper | Live transcription | - | - | - | $0.017 / minute |
| gpt-transcribe | Transcription | - | - | - | $0.0045 / minute |
| gpt-4o-transcribe | Transcription | $6.00 | $2.50 | $10.00 | $0.006 / minute |
| gpt-4o-mini-transcribe | Transcription | $3.00 | $1.25 | $5.00 | $0.003 / minute |
| gpt-4o-transcribe-diarize | Transcription + diarization | $6.00 | $2.50 | $10.00 | $0.006 / minute |
| Whisper | Transcription | - | - | - | $0.006 / minute |
"""
        self.assertEqual(page.count(old), 1, "fixture drift: split transcription table")
        return page.replace(old, new)

    def test_audio_and_text_token_prices_are_published_apart(self) -> None:
        code, _, stderr = self.run_scrape(self.split_transcription_page())
        self.assertEqual(code, 0, stderr)
        models = self.published()
        tokens = models["gpt-4o-transcribe"]
        self.assertEqual(
            (tokens["audio_in_per_mtok"], tokens["in_per_mtok"], tokens["out_per_mtok"]),
            (6.0, 2.5, 10.0))
        self.assertNotIn("per_audio_minute", tokens, "the page calls its cost per minute an estimate")
        mini = models["gpt-4o-mini-transcribe"]
        self.assertEqual((mini["audio_in_per_mtok"], mini["in_per_mtok"], mini["out_per_mtok"]),
                         (3.0, 1.25, 5.0))
        self.assertNotIn("Audio input", self.notes())

    def test_minute_only_models_keep_their_minute_price(self) -> None:
        code, _, stderr = self.run_scrape(self.split_transcription_page())
        self.assertEqual(code, 0, stderr)
        models = self.published()
        self.assertEqual(models["gpt-realtime-translate"]["per_audio_minute"], 0.034)
        self.assertEqual(models["gpt-live-transcribe"]["per_audio_minute"], 0.017)
        self.assertEqual(models["whisper"], {"per_audio_minute": 0.006, "display_name": "Whisper"})


class TestFailures(ScrapeTestCase):
    def test_a_renamed_column(self) -> None:
        page = self.edited("| Short context 30m write |", "| Short context 30-minute write |", count=7)
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "has no ['flagship-context'] table")

    def test_a_speed_heading_the_mapping_does_not_name(self) -> None:
        """A `### <speed> pricing data` heading names no price: unnamed, its table would
        be read as the speed above it, which is how the Flex tables were read as Batch."""
        page = self.edited("### Flex pricing data", "### Turbo pricing data")
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "'### Turbo pricing data', which `speeds` does not name")

    def test_the_ultrafast_list_table_read_as_ultrafast(self) -> None:
        page = self.edited("### Ultrafast list pricing data", "### Ultrafast full pricing data")
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "Flagship models / Ultrafast: gpt-6.2-astra.in_per_mtok is priced twice")

    def test_a_price_this_cannot_read(self) -> None:
        page = self.edited("| gpt-4o | $2.50 | $10.00 | $1.25 |", "| gpt-4o | 2.50 USD | $10.00 | $1.25 |")
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "'2.50 USD' is not a price this can read")

    def test_long_context_prices_without_the_note(self) -> None:
        page = self.edited(NOTE, "")
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "no note saying where long context starts")

    def test_a_threshold_stated_in_two_ways(self) -> None:
        """Which sentence bounds the short rates is not something to guess at: two of
        them, stating different sizes, fail the run rather than pick one."""
        page = self.edited(NOTE, f"{NOTE} Use **Short** for up to 128,000 input tokens.")
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "states the long context threshold in two ways: [128000, 272000]")

    def test_a_context_length_the_note_does_not_state(self) -> None:
        page = self.edited("| gpt-5.5 (<272K context length) | $5.00", "| gpt-5.5 (<200K context length) | $5.00")
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "names a context length the page's note does not state")

    def test_a_modality_the_mapping_does_not_name(self) -> None:
        page = self.edited("| gpt-image-1-mini | Image | $2.50 |", "| gpt-image-1-mini | Video | $2.50 |")
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "a modality 'Video' the mapping does not name")

    def test_a_tool_row_that_is_gone(self) -> None:
        page = self.edited("| File search | Tool call | $2.50 / 1k calls |\n", "")
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "no row 'File search' / 'Tool call'")

    def test_containers_priced_in_another_unit(self) -> None:
        page = self.edited("per 20-minute session per container", "per hour per container")
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "not as the mapping expects")


class TestNotes(ScrapeTestCase):
    def test_a_table_the_mapping_does_not_name(self) -> None:
        page = self.edited("\nGPT-Live\n", "\nGPT Live\n")
        code, _, stderr = self.run_scrape(page)
        self.assertEqual(code, 0, stderr)
        self.assertIn("headed ['Model', 'Active rate', 'Standby rate'], that the mapping does not name; not read", self.notes())
        self.assertEqual(self.published()["gpt-live-1"]["absent_since"], FIXED_NOW[:10])

    def test_a_tool_row_the_mapping_does_not_name(self) -> None:
        page = self.edited("| File search | Tool call | $2.50 / 1k calls |\n",
                           "| File search | Tool call | $2.50 / 1k calls |\n| Video | Render | $1.00 / minute |\n")
        code, _, stderr = self.run_scrape(page)
        self.assertEqual(code, 0, stderr)
        self.assertIn("a tool row 'Video' / 'Render' the mapping does not name", self.notes())

    def test_a_model_with_batch_prices_only(self) -> None:
        page = self.edited("| gpt-5.4-nano | $0.20 | $1.25 | $0.02 |\n", "")
        code, _, stderr = self.run_scrape(page)
        self.assertEqual(code, 0, stderr)
        self.assertIn("gpt-5.4-nano: batch prices, and no standard price", self.notes())

    def test_the_entire_request_rule_for_a_model_the_page_does_not_price(self) -> None:
        """The page can state that rule for a model this run publishes nothing about, as
        it prices no entry of that id. Nothing in the file is missing the flag then, so
        the run says so and carries on rather than fail a day's check over a sentence
        about an entry nobody could read."""
        page = self.edited(NOTE, f"{NOTE} {ENTIRE_REQUEST_UNPRICED}")
        code, _, stderr = self.run_scrape(page)
        self.assertEqual(code, 0, stderr)
        self.assertIn("gpt-9.9-vega: the page says its Long rates apply to the entire request",
                      self.notes())


class TestTheLongContextNote(ScrapeTestCase):
    """The note the page reworded on 2026-12-16, and the rule it states beside it."""

    def test_the_threshold_comes_from_the_new_wording(self) -> None:
        """The fixture carries that wording. "Up to 272,000 input tokens" means 272,001 is
        the first size billed at the long context rates."""
        code, _, stderr = self.run_scrape()
        self.assertEqual(code, 0, stderr)
        self.assertEqual(self.published()["gpt-6-sol"]["long_context_threshold"], 272001)

    def test_the_threshold_comes_from_the_2026_12_18_wording(self) -> None:
        """Same bound, reworded again on 2026-12-18: the threshold must not depend on
        which sentence the page uses to state it."""
        page = self.edited(NOTE, NOTE_2026_12_18)
        code, _, stderr = self.run_scrape(page)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(self.published()["gpt-6-sol"]["long_context_threshold"], 272001)

    def test_the_global_rule_marks_every_entry_with_long_context_prices(self) -> None:
        """Since 2026-12-18 the page states the rule for all models at once: every entry
        carrying long context prices is marked, and an entry without them is not."""
        page = self.edited(NOTE, NOTE_2026_12_18)
        code, _, stderr = self.run_scrape(page)
        self.assertEqual(code, 0, stderr)
        models = self.published()
        self.assertIs(models["gpt-6-sol"]["long_context_entire_request"], True)
        self.assertIs(models["gpt-6-astra"]["long_context_entire_request"], True)
        self.assertNotIn("long_context_entire_request", models["gpt-4o"],
                         "no long context prices, so the global rule says nothing about it")

    def test_the_rule_is_published_on_the_model_it_names(self) -> None:
        page = self.edited(NOTE, f"{NOTE}{ENTIRE_REQUEST}")
        code, _, stderr = self.run_scrape(page)
        self.assertEqual(code, 0, stderr)
        models = self.published()
        self.assertIs(models["gpt-6-astra"]["long_context_entire_request"], True)
        self.assertNotIn("long_context_entire_request", models["gpt-6-astra (ultrafast)"],
                         "the rule names the model, not each of the speeds it is sold at")
        self.assertNotIn("long_context_entire_request", models["gpt-6-sol"],
                         "the page states it for one model, and this one is not it")


class TestRemainingAudioTables(unittest.TestCase):
    def spec(self, name: str) -> JSONDict:
        return next(table for table in MAPPING["tables"] if table["name"] == name)

    def test_speech_modality_prices_and_estimated_cost(self) -> None:
        spec = self.spec("speech-modality")
        table = scrape.Table(
            section="Speech and transcription", speed="Standard", header=spec["header"],
            rows=[
                ["gpt-audio", "Audio", "$32.00", "$64.00", "-"],
                ["gpt-audio", "Text", "$2.50", "$10.00", "-"],
                ["tts-1", "Text", "$15.00 / 1M characters", "-", "-"],
                ["gpt-4o-mini-tts", "Audio", "-", "$12.00", "$0.001 / minute"],
            ])
        rows = scrape.read_modality(table, spec)
        self.assertEqual(rows["gpt-audio"], {
            "audio_in_per_mtok": Decimal("32.00"), "audio_out_per_mtok": Decimal("64.00"),
            "in_per_mtok": Decimal("2.50"), "out_per_mtok": Decimal("10.00")})
        self.assertEqual(rows["tts-1"], {"per_mchars": Decimal("15.00")})
        self.assertEqual(rows["gpt-4o-mini-tts"], {"audio_out_per_mtok": Decimal("12.00")})
        self.assertNotIn("per_audio_minute", rows["gpt-4o-mini-tts"])

    def test_an_unreadable_estimated_cost_fails(self) -> None:
        spec = self.spec("speech-modality")
        table = scrape.Table(
            section="Speech and transcription", speed="Standard", header=spec["header"],
            rows=[["gpt-audio", "Audio", "$32.00", "$64.00", "$1.00 / call"]])
        with self.assertRaises(scrape.ScrapeError):
            scrape.read_modality(table, spec)

    def test_audio_understanding_section_and_audio_cache_price(self) -> None:
        spec = self.spec("audio-understanding")
        page = """Audio understanding
| Model | Modality | Input | Cached input |
| --- | --- | --- | --- |
| gpt-6.3-astra | Audio | $8.00 | $0.40 |
"""
        tables, _ = scrape.page_tables(page, MAPPING)
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0].section, "Audio understanding")
        rows = scrape.read_modality(tables[0], spec)
        self.assertEqual(rows["gpt-6.3-astra"], {
            "audio_in_per_mtok": Decimal("8.00"), "audio_cache_read_per_mtok": Decimal("0.40")})

    def test_video_understanding_is_declared_without_a_price(self) -> None:
        spec = next(tool for tool in MAPPING["tools"] if tool["tool"] == "Video understanding")
        table = scrape.Table(
            section="Tools", speed="Standard", header=["Tool", "Details", "Pricing"],
            rows=[["Video understanding", "Frames and audio",
                   "Model input rates No additional fee per call"]])
        rows, notes = scrape.read_tools(table, {"tools": [spec]})
        self.assertEqual(rows, {})
        self.assertEqual(notes, [])
        table.rows[0][2] = "No additional fee"
        with self.assertRaises(scrape.ScrapeError):
            scrape.read_tools(table, {"tools": [spec]})


class TestMapping(unittest.TestCase):
    def test_there_is_no_model_list(self) -> None:
        self.assertNotIn("models", MAPPING)

    def test_the_source_is_the_markdown_page(self) -> None:
        self.assertEqual(MAPPING["sources"], [MAPPING["source"]])
        self.assertTrue(MAPPING["source"].endswith(".md"))
        self.assertEqual(MAPPING["format"], "markdown")

    def test_every_field_named_is_a_known_price_field(self) -> None:
        for table in MAPPING["tables"]:
            fields = list(table.get("fields", [])) + ([table["field"]] if "field" in table else [])
            prefixes = list(table.get("modalities", {}).values()) or [""]
            for field in fields:
                for prefix in prefixes:
                    self.assertIn(prefix + field, validate.KNOWN_PRICE_FIELDS, table["name"])
        for tool in MAPPING["tools"]:
            if tool.get("declare"):
                self.assertNotIn("field", tool)
                continue
            self.assertIn(tool["field"], validate.KNOWN_PRICE_FIELDS)


class TestPublishedFile(unittest.TestCase):
    """Run against the file about to be published, as every refresh does."""

    def block(self) -> JSONDict:
        return json.loads(PRICING_JSON.read_text(encoding="utf-8"))["providers"]["openai"]

    def test_the_block_matches_the_mapping(self) -> None:
        block = self.block()
        self.assertEqual((block["source"], block["sources"], block["currency"]),
                         (MAPPING["source"], MAPPING["sources"], MAPPING["currency"]))

    def test_every_long_context_price_has_its_threshold(self) -> None:
        for model_id, entry in self.block()["models"].items():
            if any(k.endswith("_long_context") for k in entry):
                with self.subTest(model=model_id):
                    self.assertGreater(entry["long_context_threshold"], 0)


if __name__ == "__main__":
    unittest.main()
