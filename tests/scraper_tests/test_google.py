"""Tests for scripts/providers/google/scrape.py.

`pricing_ok.md` is Google's Gemini API pricing page as Markdown, `pricing.md`, as served
on 2026-11-10, whole, in the form the page wrote its tables in then: a Markdoc
`{% tab title="..." %}` block per tab, holding a `{% table %}` block per table. The figures
asserted below were read off that page by a human. Runs are dated 2026-11-10 unless a test
says otherwise: some prices on the page hold "through" one date and others "starting" the
next, and the one published is the one valid on the run's date.

`pricing_html.md` is the page in the form it serves its tables in now: raw HTML. It is a
hand-cut slice of the page as served on 2026-12-16, when all 94 tables came back as
`<table>` elements and no `{% table %}` at all, which is the shape change that stopped the
daily run (`FAILED: only 0 entries read. The page changed shape; refusing to publish so
few.`, #160, run 49711182226). Every figure in it, and every cell's text, reads the same
off the whole page; the tests below assert what it yields.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
sys.path.insert(0, str(REPO_ROOT))

# Via the package, not a flat `import scrape`: every provider's scraper is named
# scrape.py, and `unittest discover` runs them all in one process.
from providers.google import scrape  # noqa: E402
import pricing_validate as validate  # noqa: E402
from pricing_validate import JSONDict  # noqa: E402
from tests.published import published_file  # noqa: E402

FIXTURES = REPO_ROOT / "tests" / "fixtures" / "google"
PRICING_OK = FIXTURES / "pricing_ok.md"
BASELINE_JSON = FIXTURES / "baseline.json"
MAPPING_JSON = REPO_ROOT / "scripts" / "providers" / "google" / "mapping.json"
MAPPING = json.loads(MAPPING_JSON.read_text(encoding="utf-8"))
PRICING_JSON = published_file()

FIXED_NOW = "2026-11-10T10:00:00Z"
# The day the failure of #160 was raised against, and the page's form on it: the HTML
# tables the slice holds. Its figures hold whenever it is read on.
PRICING_HTML = FIXTURES / "pricing_html.md"
SERVED_HTML = "2026-12-16T06:00:00Z"
# The Live duplex section of the page as served on 2026-12-17: the section Google has always
# written with its unit in each cell rather than in the column heading, and the rows of its
# tools table. Read the day the mapping learned to read those cells.
LIVE_DUPLEX = FIXTURES / "live_duplex.md"
SERVED_DUPLEX = "2026-12-17T06:00:00Z"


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

    def run_scrape(self, page: str | None = None, now: str = FIXED_NOW,
                   mapping: Path = MAPPING_JSON) -> tuple[int, str, str]:
        source = self.tmp / "pricing.md"
        source.write_text(self.page if page is None else page, encoding="utf-8")
        argv = ["--out-dir", str(self.out_dir), "--current", str(self.current), "--mapping", str(mapping),
                "--html", str(source), "--now", now]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = scrape.main(argv)
        return code, out.getvalue(), err.getvalue()

    def published(self) -> dict[str, JSONDict]:
        name = "updated.json" if (self.out_dir / "updated.json").exists() else "stamped.json"
        return json.loads((self.out_dir / name).read_text(encoding="utf-8"))["providers"]["google"]["models"]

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

    def test_a_dated_price_publishes_the_one_valid_on_the_day(self) -> None:
        """Gemini 4 Argon: "$2.00 through November 30, 2026. $4.00 starting December 1, 2026." """
        argon = self.models["gemini-4-argon"]
        self.assertEqual((argon["in_per_mtok"], argon["out_per_mtok"], argon["cache_read_per_mtok"]), (2.0, 10.0, 0.1))
        self.assertEqual(argon["in_per_mtok_batch"], 1.0)

    def test_prices_by_kind_of_token(self) -> None:
        """Gemini 3.1 Flash-Lite: "$0.25 (text / image / video) $0.50 (audio)", caching
        "$0.025 (text / image / video) $0.05 (audio) $1.00 / 1,000,000 tokens per hour"."""
        lite = self.models["gemini-3.1-flash-lite"]
        self.assertEqual((lite["in_per_mtok"], lite["image_in_per_mtok"], lite["audio_in_per_mtok"]), (0.25, 0.25, 0.5))
        self.assertEqual((lite["cache_read_per_mtok"], lite["audio_cache_read_per_mtok"]), (0.025, 0.05))
        self.assertEqual(lite["cache_storage_per_mtok_hour"], 1.0)

    def test_video_tokens(self) -> None:
        """Gemini Omni 1.2 Flash: input "$1.50 (text / image / video)", output "$9.00 (text)
        $12.00 (video)"; Gemini Embedding 2: "Video input price $12.00"."""
        omni = self.models["gemini-omni-1.2-flash"]
        self.assertEqual((omni["in_per_mtok"], omni["video_in_per_mtok"]), (1.5, 1.5))
        self.assertEqual((omni["out_per_mtok"], omni["video_out_per_mtok"]), (9.0, 12.0))
        self.assertEqual(self.models["gemini-omni-1.1-flash"]["video_out_per_mtok"], 17.5)
        self.assertEqual(self.models["gemini-embedding-2"]["video_in_per_mtok"], 12.0)
        self.assertEqual(self.models["gemini-2.5-flash"]["video_cache_read_per_mtok"], 0.03)

    def test_prices_by_prompt_length(self) -> None:
        pro = self.models["gemini-2.5-pro"]
        self.assertEqual((pro["in_per_mtok"], pro["in_per_mtok_long_context"]), (1.25, 2.5))
        self.assertEqual((pro["out_per_mtok"], pro["out_per_mtok_long_context"]), (10.0, 15.0))
        self.assertEqual(pro["long_context_threshold"], 200001, "<= 200k tokens is the low price")
        self.assertEqual(pro["in_per_mtok_batch_long_context"], 1.25)

    def test_one_section_naming_several_models_prices_each(self) -> None:
        for model_id in ("gemini-3.8-live", "gemini-3.8-live-extended-thinking", "gemini-3.1-flash-live-preview"):
            with self.subTest(model=model_id):
                live = self.models[model_id]
                self.assertEqual((live["in_per_mtok"], live["audio_in_per_mtok"], live["audio_out_per_mtok"]),
                                 (0.75, 3.0, 12.0))

    def test_estimates_are_not_published(self) -> None:
        """"$2.00 or $0.003/min (audio)": the minute is an estimate, the token is billed."""
        transcribe = self.models["gemini-3.5-transcribe"]
        self.assertEqual(transcribe, {"audio_in_per_mtok": 2.0, "out_per_mtok": 12.0, "display_name": "gemini-3.5-transcribe"})
        self.assertNotIn("per_image", self.models["gemini-nano-banana-2.1"], "Equivalent to $0.0336 per 1K image")

    def test_prices_per_item(self) -> None:
        image = self.models["gemini-2.5-flash-image"]
        self.assertEqual((image["per_image"], image["per_image_batch"]), (0.039, 0.0195))
        self.assertEqual(self.models["lyria-3.5"]["per_song"], 0.08)
        self.assertEqual(self.models["lyria-3-clip-preview"]["per_song"], 0.04)
        self.assertEqual(self.models["lyria-3-pro-preview"]["per_song"], 0.08)

    def test_gemma_is_free(self) -> None:
        self.assertEqual(self.models["gemma-4"], {"free": True, "display_name": "gemma-4"})

    def test_the_speeds(self) -> None:
        flex = self.models["gemini-2.5-flash (flex)"]
        self.assertEqual((flex["in_per_mtok"], flex["api_ids"]), (0.15, ["gemini-2.5-flash"]))
        self.assertEqual(self.models["gemini-4-argon (priority)"]["in_per_mtok"], 3.6)
        self.assertFalse([k for k in self.models if "contributor" in k])

    def test_the_embeddings(self) -> None:
        emb = self.models["gemini-embedding-2"]
        self.assertEqual((emb["in_per_mtok"], emb["image_in_per_mtok"], emb["audio_in_per_mtok"]), (0.2, 0.45, 6.5))
        self.assertEqual(self.models["gemini-embedding-001"]["in_per_mtok"], 0.15)

    def test_grounding(self) -> None:
        self.assertEqual(self.models["google_search (gemini 2.5)"]["per_1k_calls"], 35.0)
        self.assertEqual(self.models["google_search (gemini 3 and newer)"]["per_1k_calls"], 14.0)
        self.assertEqual(self.models["google_maps (gemini 2.5)"]["per_1k_calls"], 25.0)
        self.assertEqual(self.models["google_maps (gemini 3 and newer)"]["kind"], "product")


class TestGoogleSearchWording(ScrapeTestCase):
    def test_the_live_search_queries_wording_is_read(self) -> None:
        """Issue #190: the same $14 rate now says "search queries"."""
        page = self.edited(
            "5,000 free search requests per month (shared across all Gemini 3 and newer\n"
            "    models), then $14 per 1,000 requests.",
            "5,000 free search queries per month (shared across all Gemini 3 and newer\n"
            "    models), then $14 per 1,000 search queries.",
        )
        code, stdout, stderr = self.run_scrape(page)
        self.assertEqual(code, 0, stderr)
        self.assertIn("unchanged", stdout)
        self.assertEqual(
            self.published()["google_search (gemini 3 and newer)"]["per_1k_calls"], 14.0
        )


class TestDates(ScrapeTestCase):
    def test_the_new_price_is_published_on_the_day_it_starts(self) -> None:
        code, stdout, stderr = self.run_scrape(now="2026-12-01T06:00:00Z")
        self.assertEqual(code, 0, stderr)
        argon = self.published()["gemini-4-argon"]
        self.assertEqual((argon["in_per_mtok"], argon["out_per_mtok"], argon["in_per_mtok_batch"]), (4.0, 20.0, 2.0))
        self.assertEqual(self.published()["gemini-3.8-flash"]["in_per_mtok"], 0.75, "its price changes on January 1")

    def test_dates_that_leave_a_gap(self) -> None:
        page = self.edited("$4.00 starting December 1, 2026.", "$4.00 starting December 5, 2026.")
        code, _, stderr = self.run_scrape(page, now="2026-12-02T06:00:00Z")
        self.assert_failed(code, stderr, "Its dates leave a gap")


class TestFailures(ScrapeTestCase):
    def test_a_kind_of_token_the_mapping_does_not_name(self) -> None:
        page = self.edited("$0.50 (audio)", "$0.50 (holograms)", count=self.page.count("$0.50 (audio)"))
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "a kind of token the mapping does not name")

    def test_a_price_followed_by_words_it_does_not_know(self) -> None:
        page = self.edited("$0.039 per image", "$0.039 per sticker")
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "is not a clause this can read")

    def test_a_table_headed_another_way(self) -> None:
        page = self.page.replace("* Paid Tier, per 1M tokens in USD", "* Pay-as-you-go, per 1M tokens in USD")
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "not Feature | Free Tier | Paid Tier")

    def test_grounding_priced_another_way(self) -> None:
        page = self.edited("Then $35 / 1,000 grounded prompts", "Then $35 per grounded hour")
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "not as the mapping expects")

    def test_too_few_entries(self) -> None:
        page = self.page.split("## Gemini 3.6 Flash", 1)[0]
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "refusing to publish so few")


class TestNotes(ScrapeTestCase):
    def test_a_row_the_mapping_does_not_name(self) -> None:
        page = self.edited("* Text input price\n", "* Hologram input price\n", count=self.page.count("* Text input price\n"))
        code, _, stderr = self.run_scrape(page)
        self.assertEqual(code, 0, stderr)
        self.assertIn("a row 'Hologram input price' the mapping does not name; not read", self.notes())

    def test_a_tab_the_mapping_does_not_name(self) -> None:
        page = self.page.replace('{% tab title="Priority" %}', '{% tab title="Turbo" %}')
        code, _, stderr = self.run_scrape(page)
        self.assertEqual(code, 0, stderr)
        self.assertIn("a tab 'Turbo' the mapping does not name; not read", self.notes())


class TestARowIsReadByItsShape(ScrapeTestCase):
    """The mapping names a row, not every label Google writes for it. Google qualifies the
    input row's parenthesis as it adds a modality -- "Input price", "Input price (text,
    image, video)", and from 2026-11-12 "Input price (text, image, video, audio, PDF)" on
    Gemini Decision 1. The mapping knew the first two by name, so that third label was
    reported as unread and the model was published nowhere for five days, one issue a day
    (#45, #47, #48, #50, #53). Each of those labels is one price for every kind it names,
    which is why the qualifier is dropped rather than parsed as kinds.
    """

    QUALIFIED = "Input price (text, image, video)"

    def test_a_qualifier_the_mapping_has_never_seen_is_read(self) -> None:
        page = self.edited(self.QUALIFIED, "Input price (text, image, video, audio, PDF)",
                           count=self.page.count(self.QUALIFIED))
        code, stdout, stderr = self.run_scrape(page=page)
        self.assertEqual(code, 0, stderr)
        self.assertIn("unchanged", stdout, "the rows are the same price under a longer name")
        self.assertEqual(self.notes(), "")

    def test_a_row_named_another_way_is_still_reported(self) -> None:
        """A qualifier is dropped; the row's own name is never invented."""
        page = self.edited(self.QUALIFIED, "Admission price (text, image, video)",
                           count=self.page.count(self.QUALIFIED))
        code, _, stderr = self.run_scrape(page=page)
        self.assertEqual(code, 0, stderr)
        self.assertIn("a row 'Admission price (text, image, video)' the mapping does not name; not read",
                      self.notes())


class TestTheHTMLForm(ScrapeTestCase):
    """The page in the form it serves its tables in now, read end to end.

    The slice prices six models and the rows of the tools table, and every figure below is
    the page's own, as served on 2026-12-16.
    """

    # The models the slice's sections price. Its tools rows are priced the same as in the
    # baseline (they are the same page section), so they are not among the entries it adds.
    SLICE_MODELS = {"gemini-4-carbon", "gemini-4-carbon (flex)", "gemini-4-carbon (priority)",
                    "gemini-4-live", "gemini-4-live-translate", "lyria-4"}

    def setUp(self) -> None:
        super().setUp()
        # The entry floor is the whole page's, and the fixture is a slice of it: a floor the
        # slice cannot clear stops the run before any table is read, which is not what these
        # tests are about. Lowered for these runs only. The floor itself is
        # `TestFailures.test_too_few_entries`, and the whole page's is what the Markdoc
        # fixture's runs clear.
        self.mapping = self.tmp / "mapping.json"
        self.mapping.write_text(json.dumps({**MAPPING, "min_entries": 1}), encoding="utf-8")
        code, _, stderr = self.run_scrape(PRICING_HTML.read_text(encoding="utf-8"),
                                          now=SERVED_HTML, mapping=self.mapping)
        self.assertEqual(code, 0, stderr)
        self.models = self.published()
        self.notes_text = self.notes()

    def test_a_page_whose_tables_are_html_yields_its_sections_entries(self) -> None:
        """The shape change that stopped the daily run on 2026-12-16 (#160, run 49711182226):
        the page came back with all 94 of its tables as `<table>` and no `{% table %}` at
        all, so the run read no entries and stopped at "only 0 entries read. The page changed
        shape; refusing to publish so few." Read in this form, every section of the slice is
        priced -- and nothing is read that the slice does not hold."""
        baseline = json.loads(BASELINE_JSON.read_text(encoding="utf-8"))["providers"]["google"]["models"]
        self.assertEqual(set(self.models) - set(baseline), self.SLICE_MODELS)

    def test_the_standard_table_is_the_model_entry(self) -> None:
        """`Input price` $4.00, `Output price (including thinking tokens)` $20.00, `Context
        caching price` "$0.20 Implicit caching only (explicit caching is not supported).",
        and the Batch tab's prices on the batch fields."""
        self.assertEqual(self.models["gemini-4-carbon"],
                         {"display_name": "gemini-4-carbon", "in_per_mtok": 4.0, "out_per_mtok": 20.0,
                          "cache_read_per_mtok": 0.2, "in_per_mtok_batch": 2.0, "out_per_mtok_batch": 10.0,
                          "cache_read_per_mtok_batch": 0.1})

    def test_the_flex_and_priority_tables_are_entries_of_their_own(self) -> None:
        self.assertEqual(self.models["gemini-4-carbon (flex)"],
                         {"display_name": "gemini-4-carbon (flex)", "api_ids": ["gemini-4-carbon"],
                          "in_per_mtok": 2.0, "out_per_mtok": 10.0, "cache_read_per_mtok": 0.1})
        self.assertEqual(self.models["gemini-4-carbon (priority)"],
                         {"display_name": "gemini-4-carbon (priority)", "api_ids": ["gemini-4-carbon"],
                          "in_per_mtok": 7.2, "out_per_mtok": 36.0, "cache_read_per_mtok": 0.36})

    def test_the_contributor_table_is_not_published(self) -> None:
        """Invitation only: the mapping maps that tab to no speed. Its table states $2.00 and
        $10.00, half the Standard rates, and is read nowhere."""
        self.assertFalse([key for key in self.models if "contributor" in key])
        self.assertEqual(self.models["gemini-4-carbon"]["in_per_mtok"], 4.0)

    def test_a_section_stating_no_tab_is_read_as_its_standard_table(self) -> None:
        """The Live section writes one table with no label above it: "$0.75 (text) $3.00 or
        $0.005/min (audio) $1.00 or $0.002/min (image/video)"."""
        self.assertEqual(self.models["gemini-4-live"],
                         {"display_name": "gemini-4-live", "in_per_mtok": 0.75, "out_per_mtok": 4.5,
                          "image_in_per_mtok": 1.0, "video_in_per_mtok": 1.0,
                          "audio_in_per_mtok": 3.0, "audio_out_per_mtok": 12.0})

    def test_a_footnote_marker_comes_out_of_the_word_it_marks(self) -> None:
        """`$3.50 or $0.0053/min* (audio)`, and Lyria's `$0.10 per song*`. With the marker
        left in, the run stops: "after $3.50, '* (audio)' is not a clause this can read"."""
        self.assertEqual(self.models["gemini-4-live-translate"],
                         {"display_name": "gemini-4-live-translate", "audio_in_per_mtok": 3.5,
                          "audio_out_per_mtok": 21.0})
        self.assertEqual(self.models["lyria-4"], {"display_name": "lyria-4", "per_song": 0.1})

    def test_the_tools_section_is_read_by_the_anchor_it_states(self) -> None:
        """`## Pricing for tools {#pricing-for-tools}`: the mapping knows that anchor, and a
        run that missed it would read the section as a model section, or not at all."""
        self.assertEqual(self.models["google_search (gemini 2.5)"]["per_1k_calls"], 35.0)
        self.assertEqual(self.models["google_search (gemini 3 and newer)"]["per_1k_calls"], 14.0)
        self.assertEqual(self.models["google_maps (gemini 2.5)"]["per_1k_calls"], 25.0)
        self.assertEqual(self.models["google_maps (gemini 3 and newer)"]["per_1k_calls"], 14.0)

    def test_no_row_and_no_section_of_the_slice_goes_unread(self) -> None:
        """The notes hold the baseline's models that the slice does not price, each "no longer
        offered by the source": that is the run keeping what it last saw, not a row it could
        not read. Which of those models goes absent is not this fixture's business."""
        self.assertNotIn("does not name", self.notes_text)
        self.assertNotIn("with no price table", self.notes_text)


class TestTheLiveDuplex(ScrapeTestCase):
    """The Live duplex section, whose rows are meters and thinking-token rates.

    The slice is `## Gemini Live Duplex 1 {#gemini-live-duplex-1}` and the tools table, cut
    from the page as served on 2026-12-17: six rows the mapping had never named. Three are
    session rates -- audio, audio + video at 1 FPS, and the standby rate Google states as
    "coming soon" -- each priced by the minute and pointed at the field its unit names.
    Three are thinking-token rates, which the page says are billed "as text input, cached
    input, and output tokens", so they publish on the fields those sides already have.
    """

    def setUp(self) -> None:
        super().setUp()
        # The slice cannot clear the whole page's entry floor, lowered for these runs only
        # as in TestTheHTMLForm. The floor itself is TestFailures.test_too_few_entries.
        self.mapping = self.tmp / "mapping.json"
        self.mapping.write_text(json.dumps({**MAPPING, "min_entries": 1}), encoding="utf-8")
        code, _, stderr = self.run_scrape(LIVE_DUPLEX.read_text(encoding="utf-8"),
                                          now=SERVED_DUPLEX, mapping=self.mapping)
        self.assertEqual(code, 0, stderr)
        self.models = self.published()
        self.notes_text = self.notes()

    def test_the_duplex_entry_holds_its_meters_and_its_thinking_rates(self) -> None:
        """The three session rows publish on the field their unit names, and the thinking
        rows on the input, output and cache fields the page's own note points them at. The
        standby rate, which the page marks "coming soon", is named under `coming_soon`:
        published, and marked as a meter Google has not opened."""
        self.assertEqual(self.models["gemini-live-duplex-1"],
                         {"display_name": "gemini-live-duplex-1", "in_per_mtok": 1.5,
                          "out_per_mtok": 7.5, "cache_read_per_mtok": 0.075,
                          "per_conversation_minute": 0.09,
                          "per_video_conversation_minute": 0.105,
                          "per_standby_conversation_minute": 0.02,
                          "coming_soon": ["per_standby_conversation_minute"]})

    def test_no_row_of_the_section_goes_unread(self) -> None:
        """`Tool retrieval`, which states "No separate charge", is listed under
        `tools_ignored`; no row of the section is reported. What the notes hold is the
        baseline's models this slice does not price, each "no longer offered by the
        source", as in TestTheHTMLForm."""
        self.assertNotIn("does not name", self.notes_text)

    def test_the_standby_clause_without_coming_soon_is_read(self) -> None:
        """The live page shortened the clause; the mapping still reads the same rate."""
        page = LIVE_DUPLEX.read_text(encoding="utf-8").replace(
            "coming soon; see [Standby billing]", "see [Standby billing]")
        code, _, stderr = self.run_scrape(page, now=SERVED_DUPLEX, mapping=self.mapping)
        self.assertEqual(code, 0, stderr)
        entry = self.published()["gemini-live-duplex-1"]
        self.assertEqual(entry["per_standby_conversation_minute"], 0.02)
        self.assertEqual(entry["coming_soon"], ["per_standby_conversation_minute"])


class TestAMeterRowTheMappingMismatches(ScrapeTestCase):
    """The two ways a row pointed at a field by name can be wrong.

    `Session time: audio` is priced by the minute and the mapping points it at
    `per_conversation_minute`; `Thinking input` is priced in tokens and named by its side.
    Either unit read as the other would publish a session rate as a token price, or the
    reverse, so each is refused rather than placed by guess. The slice is smaller than the
    whole page's entry floor, lowered for these runs only.
    """

    def setUp(self) -> None:
        super().setUp()
        self.mapping = self.tmp / "mapping.json"
        self.mapping.write_text(json.dumps({**MAPPING, "min_entries": 1}), encoding="utf-8")
        self.page = LIVE_DUPLEX.read_text(encoding="utf-8")

    def test_a_unit_the_field_does_not_state_stops_the_run(self) -> None:
        page = self.edited("$0.09 per minute", "$0.09 per image")
        code, _, stderr = self.run_scrape(page, now=SERVED_DUPLEX, mapping=self.mapping)
        self.assert_failed(code, stderr, "the row is priced per image, and the mapping writes it "
                                         "into per_conversation_minute")

    def test_a_minute_row_the_mapping_leaves_sideless_stops_the_run(self) -> None:
        page = self.edited("$1.50 per 1M tokens", "$1.50 per minute")
        code, _, stderr = self.run_scrape(page, now=SERVED_DUPLEX, mapping=self.mapping)
        self.assert_failed(code, stderr, "the row is priced per minute, and the mapping names no "
                                         "unit field for it")


class TestAnApproximateEquivalent(ScrapeTestCase):
    """The row that stopped the run on 2026-12-17: the Live section's image/video rate,
    which Google now writes "$1.00 or ~$0.015/min (image/video at 1 FPS)".

    The tilde marks the equivalent as rounded, and the equivalent restates the rate beside
    it -- there is no per-minute field here, so both forms are dropped and the rate and
    the kinds the cell names are what publish. Read as it was, the row stopped the run:
    "Gemini Live 1 / Standard, Input price: after $1.00, 'or ~' is not a clause this can
    read." (#166, run 49968872769)
    """

    def setUp(self) -> None:
        super().setUp()
        page = PRICING_HTML.read_text(encoding="utf-8")
        self.assertEqual(page.count("$1.00 or $0.002/min (image/video)"), 1, "fixture drift")
        page = page.replace("$1.00 or $0.002/min (image/video)",
                            "$1.00 or ~$0.015/min (image/video at 1 FPS)")
        # The slice is smaller than the whole page's entry floor, as in TestTheHTMLForm.
        self.mapping = self.tmp / "mapping.json"
        self.mapping.write_text(json.dumps({**MAPPING, "min_entries": 1}), encoding="utf-8")
        code, _, stderr = self.run_scrape(page, now=SERVED_HTML, mapping=self.mapping)
        self.assertEqual(code, 0, stderr)
        self.models = self.published()

    def test_the_tilde_and_the_sampling_rate_leave_the_rate_where_it_was(self) -> None:
        self.assertEqual(self.models["gemini-4-live"],
                         {"display_name": "gemini-4-live", "in_per_mtok": 0.75, "out_per_mtok": 4.5,
                          "image_in_per_mtok": 1.0, "video_in_per_mtok": 1.0,
                          "audio_in_per_mtok": 3.0, "audio_out_per_mtok": 12.0})


class TestAnImplicitCachingNote(ScrapeTestCase):
    """The note Google writes after an implicit caching figure, and the discount in it.

    "$0.20 Implicit caching only (explicit caching is not supported)." was the only form
    until 2026-12-17, when the Live section came back as "$0.05 Implicit caching only
    (95% discount; explicit caching is not supported)." The figure is the model's cache
    price either way -- the note explains where it comes from -- so the percentage is
    declared as a pattern in the mapping and the cell reads as it always did. Left
    unread it stopped the run: "Gemini Live 1 / Standard, Context caching price: after
    $0.05, 'Implicit caching only (95% discount; explicit caching is not supported).' is
    not a clause this can read." (#166, run 49968872769)
    """

    OLD = "Implicit caching only (explicit caching is not supported)."

    def test_a_discount_in_the_note_does_not_stop_the_run(self) -> None:
        page = self.edited(self.OLD, "Implicit caching only (95% discount; explicit caching is not supported).",
                           count=self.page.count(self.OLD))
        code, stdout, stderr = self.run_scrape(page)
        self.assertEqual(code, 0, stderr)
        self.assertIn("unchanged", stdout, "the note explains the figure; it does not move it")

    def test_another_note_is_still_refused(self) -> None:
        """The pattern names the sentence Google writes. It is not licence for a
        parenthesis, or for words after a figure that carry a price of their own."""
        page = self.edited(self.OLD, "Implicit caching only (95% off; explicit caching is not supported).",
                           count=self.page.count(self.OLD))
        code, _, stderr = self.run_scrape(page)
        self.assert_failed(code, stderr, "is not a clause this can read")


class TestTheHTMLFormsTables(unittest.TestCase):
    """The HTML form's tables as the reader hands them on: which section and tab each table
    belongs to, and the rows of strings the code below the reader is given."""

    def setUp(self) -> None:
        page = PRICING_HTML.read_text(encoding="utf-8")
        self.sections = {section.anchor: section for section in scrape.sections(page, MAPPING)}

    def test_the_anchor_is_read_from_the_braces_the_page_states_it_in(self) -> None:
        """`## Gemini 4 Carbon {#gemini-4-carbon}`, where Markdoc wrote `{% id="..." %}`. The
        mapping names these anchors, to say which sections it does not read and which section
        is the tools table, so a heading whose anchor is missed is read as a model section:
        the tools table alone would fail the run, and the Notes section would be reported."""
        self.assertEqual(list(self.sections),
                         ["gemini-4-carbon", "gemini-4-live", "gemini-4-live-translate", "lyria-4",
                          "pricing-for-tools", "notes"])
        self.assertEqual(self.sections["gemini-4-carbon"].title, "Gemini 4 Carbon")
        self.assertEqual(self.sections["gemini-4-carbon"].ids, ["gemini-4-carbon"])

    def test_every_table_is_the_tab_whose_label_opens_it(self) -> None:
        """The HTML form states a tab's label on a line of its own, where Markdoc wrapped it
        in `{% tab title="..." %}`. Five labels, five tables: the Contributor one sits past a
        note, and the table under the Priority label must not be read as the Contributor's."""
        section = self.sections["gemini-4-carbon"]
        self.assertEqual(list(section.tabs), ["Standard", "Batch", "Flex", "Priority", "Contributor"])
        self.assertEqual(section.tabs["Priority"][1], ["Input price", "Not available", "$7.20"])
        self.assertEqual(section.tabs["Contributor"][1], ["Input price", "Not available", "$2.00"])

    def test_a_section_stating_no_tab_is_the_standard_one(self) -> None:
        for anchor in ("gemini-4-live", "gemini-4-live-translate", "lyria-4"):
            with self.subTest(section=anchor):
                self.assertEqual(list(self.sections[anchor].tabs), ["Standard"])

    def test_a_table_is_rows_of_cells(self) -> None:
        """A row is a `<tr>`, a cell is a `<td>`/`<th>`, and there is no separator row between
        them as the Markdoc form has. Downstream of the reader a table is only ever this: rows
        of cells, each a flat string."""
        self.assertEqual(self.sections["gemini-4-carbon"].tabs["Standard"], [
            ["Feature", "Free Tier", "Paid Tier, per 1M tokens in USD"],
            ["Input price", "Not available", "$4.00"],
            ["Output price (including thinking tokens)", "Not available", "$20.00"],
            ["Context caching price", "Not available",
             "$0.20 Implicit caching only (explicit caching is not supported)."],
            ["Grounding with Google Search", "Not available",
             "5,000 free search requests per month (shared across all Gemini 3 and newer models), "
             "then $14 per 1,000 requests (subject to a daily cap of 1,500 requests per day)."],
            ["Used to improve our products", "Not available", "No"],
        ])


class TestACellOfTheHTMLForm(unittest.TestCase):
    """One cell of the HTML form against the cell of the Markdoc form it replaces.

    The page's footnote markers are why this is spelled out. Markdoc wrapped a marker in
    `{% sup %}` and `clean()` drops the tag with what it held; the page now writes the marker
    itself, as a run of `*` right after the word ("Grounding with Google Search*"), and the
    same text has to come out. Its emphasis is `*` too, and `clean()` keeps that.
    """

    def cell(self, html: str) -> str:
        """The words of one cell, as the table around it gives them up."""
        table = f"<table><thead><tr><th>x</th></tr></thead><tbody><tr>{html}</tr></tbody></table>"
        return scrape._table_rows(table)[1][0]

    def equivalent(self, pairs: tuple[tuple[str, str], ...]) -> None:
        for markdoc, html in pairs:
            with self.subTest(cell=markdoc):
                self.assertEqual(self.cell(html), scrape.clean(markdoc))

    def test_a_marker_goes_the_way_clean_drops_its_markdoc_tag(self) -> None:
        self.equivalent((
            ("Grounding with Google Search{% sup %}*{% /sup %}",
             "<td>\n\nGrounding with Google Search*\n\n</td>"),
            ("$0.10 per song{% sup %}*{% /sup %}", "<td>\n\n$0.10 per song*\n\n</td>"),
            ("$3.50 or $0.0053/min{% sup %}*{% /sup %} (audio)",
             "<td>\n\n$3.50 or $0.0053/min* (audio)\n\n</td>"),
            ("Paid Tier, per 1M tokens in USD{% sup %}*{% /sup %}",
             "<td>\n\nPaid Tier, per 1M tokens in USD*\n\n</td>"),
            ("Not available{% sup %}****{% /sup %}", "<td>\n\nNot available****\n\n</td>"),
        ))

    def test_emphasis_is_kept_the_way_clean_keeps_it(self) -> None:
        """A marker stands alone; an emphasis run is one of a pair around its phrase, which is
        how the two are told apart."""
        self.equivalent((
            ("*Same as Standard*    \n$0.10\n\nImplicit caching only (explicit caching is not supported).",
             "<td>\n\n*Same as Standard*    \n$0.10\n\nImplicit caching only (explicit caching is not supported).\n\n</td>"),
            ("billed as **Output tokens** when created",
             "<td>\n\nbilled as **Output tokens** when created\n\n</td>"),
        ))

    def test_the_lines_of_a_cell_and_its_links_come_out_as_clean_leaves_them(self) -> None:
        """A cell's text arrives spread over lines, blank lines around it and trailing spaces
        after them; a two-paragraph cell reads as its paragraphs in one line."""
        self.equivalent((
            ("$0.75 (text)    \n$3.00 or $0.005/min (audio)    \n$1.00 or $0.002/min (image/video)",
             "<td>\n\n$0.75 (text)    \n$3.00 or $0.005/min (audio)    \n$1.00 or $0.002/min (image/video)\n\n</td>"),
            ("$0.20   \nImplicit caching only (explicit caching is not supported).",
             "<td>\n\n$0.20   \nImplicit caching only (explicit caching is not supported).\n\n</td>"),
            ("[No](/docs/terms)", "<td>\n\n[No](/docs/terms)\n\n</td>"),
        ))


class TestTheRowLookup(unittest.TestCase):
    """feature_spec alone, without a page: the one rule that decides what a row prices."""

    def side_of(self, label: str) -> str:
        spec = scrape.feature_spec(label, MAPPING)
        self.assertIsNotNone(spec, label)
        assert spec is not None
        return str(spec["side"])

    def test_a_qualifier_is_dropped(self) -> None:
        for label in ("Input price (text, image, video, audio, PDF)", "Input price (audio)"):
            with self.subTest(label=label):
                self.assertEqual(self.side_of(label), "in")

    def test_a_row_listed_with_its_kind_is_not_folded(self) -> None:
        """"Image input price" prices one kind; it must not become the blended "Input price"."""
        spec = scrape.feature_spec("Image input price", MAPPING)
        assert spec is not None
        self.assertEqual(spec["kinds"], ["image"])

    def test_an_unknown_row_is_none(self) -> None:
        self.assertIsNone(scrape.feature_spec("Hologram input price", MAPPING))


class TestMapping(unittest.TestCase):
    def test_the_source_is_the_markdown_page(self) -> None:
        self.assertEqual(MAPPING["sources"], [MAPPING["source"]])
        self.assertTrue(MAPPING["source"].endswith(".md"))
        self.assertEqual(MAPPING["format"], "markdown")

    def test_every_field_a_row_can_make_is_known(self) -> None:
        sides = {"in_per_mtok", "out_per_mtok", "cache_read_per_mtok"}
        for prefix in MAPPING["kind_prefixes"].values():
            if prefix is None:
                continue
            for field in sides:
                self.assertIn(prefix + field, validate.KNOWN_PRICE_FIELDS)
        for field in scrape.UNIT_FIELDS.values():
            self.assertIn(field, validate.KNOWN_PRICE_FIELDS)
        for spec in MAPPING["features"].values():
            if "field" in spec:
                self.assertIn(spec["field"], validate.KNOWN_PRICE_FIELDS)

    def test_contributor_is_not_published(self) -> None:
        self.assertIsNone(MAPPING["speeds"]["Contributor"])

    def test_no_row_is_listed_under_a_qualifier(self) -> None:
        """A trailing qualifier is dropped before the lookup, so "Input price (text, image,
        video)" listed beside "Input price" would be dead weight, and a second place to keep
        current every time Google adds a modality."""
        for name in MAPPING["features"]:
            bare = re.sub(r"\s*\([^)]*\)\s*$", "", name)
            if bare == name:
                continue
            self.assertNotIn(bare, MAPPING["features"],
                             f"{name!r} is {bare!r} with a qualifier; name the bare row only")


class TestPublishedFile(unittest.TestCase):
    """Run against the file about to be published, as every refresh does."""

    def block(self) -> JSONDict:
        return json.loads(PRICING_JSON.read_text(encoding="utf-8"))["providers"]["google"]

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
