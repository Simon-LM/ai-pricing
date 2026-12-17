#!/usr/bin/env python3
"""Read Google's public Gemini API pricing page and work out what pricing.json's
providers.google block should say.

Standard library only. Reads a public page and nothing else: it takes no API key, must
never be given one, and never touches anyone's Google account.

This script DOES NOT WRITE pricing.json. It writes candidate files into an output
directory and reports which one, if any, the caller should promote, exactly like the
other providers' scrapers (see provider_runner).

THE SOURCE IS THE PAGE'S MARKDOWN, <https://aistudio.google.com/docs/pricing.md>, which
Google serves beside the rendered page: the rendered page builds its tables in the
browser, the Markdown holds them all. It is one `##` section per model or family, a line
naming the model ids, then one table per tab ("Standard", "Batch", "Flex", "Priority",
"Contributor"), each row a feature ("Input price", "Output price"...) with a free tier
cell and a paid tier cell. A row's name is what it says before any parenthesis: Google
qualifies the input row as it adds what that row covers, and each of those labels is one
price for every kind it names, so the qualifier is dropped rather than parsed (see
`feature_spec`).

THE TABLES COME IN TWO FORMS AND BOTH ARE READ. The page used to write each tab as a
Markdoc `{% tab title="..." %}` block holding a `{% table %}` block, and now serves the
same tables as raw HTML -- on 2026-12-16, 94 `<table>` elements and no `{% table %}` at
all, which is what stopped this from reading anything. The page may revert, so the
Markdoc form is still read. The section heading states its anchor either way, as
`{% id="..." %}` or `{#...}`; the tabs are `{% tab title="..." %}` blocks in one form and
the tab's own label on a line of its own ("Standard", "Batch") in the other. Either form
has to arrive at the same rows of strings for the code below, which is why both are read
in `_tab_bodies`/`_table_rows` and nowhere else.

THE PAID TIER CELL IS PROSE, read clause by clause. A clause is a dollar figure and what
follows it, up to the next one:

  $0.30 (text / image / video)            the kinds of token it prices
  $1.25, prompts <= 200k tokens           a price by prompt length, 200001 the threshold
  $2.00 through November 30, 2026.        a price with dates: the one valid on the day of
  $4.00 starting December 1, 2026.        the run is published
  $1.00 / 1,000,000 tokens per hour       the price of keeping a context cache
    (storage price)
  $0.039 per image, $0.08 per song        a price per item
  $0.09 per minute, billed per second     a price per minute of a live session
  $1.50 per 1M tokens                     a token price whose unit is written in the cell

Estimates are taken out first and never published: "or $0.005/min", a parenthesis
"($0.00012 per image)", everything after "equivalent to", and a figure restated as the
sum it is made of, "($0.09 audio + $0.015 video)", which is the rate beside it taken
apart rather than a second price. A dollar figure left that fits no clause fails the
run: a price this cannot place is never guessed at.

Usage:
    scripts/providers/google/scrape.py --out-dir .ci-out                    # live
    scripts/providers/google/scrape.py --out-dir .ci-out --html pricing.md  # offline
"""

from __future__ import annotations

import datetime as dt
import re
import sys
from dataclasses import dataclass
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from typing import cast

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import provider_runner  # noqa: E402
from provider_runner import Fetcher, ScrapeError  # noqa: E402
from pricing_validate import JSONDict, check_price  # noqa: E402

PROVIDER_ID = "google"
DEFAULT_MAPPING = Path(__file__).resolve().parent / "mapping.json"
DEFAULT_CURRENT = REPO_ROOT / "pricing.json"

# Kept as its own constant rather than read off __doc__: the module docstring is
# stripped to None under `python -OO`.
CLI_SUMMARY = "Read Google's public Gemini API pricing page and work out what providers.google should say."

_MODEL_ID = re.compile(r"\[`(?P<id>[a-z0-9][a-z0-9.\-]*)`\]\(/docs/models/")
# The section's anchor: `## Gemini 4 Carbon {#gemini-4-carbon}` as the page writes it now,
# and `## Gemini 4 Argon  {% id="gemini-4-argon" %}` as Markdoc wrote it before.
_SECTION_ID = re.compile(r'(?:\{%\s*id="|\{#)(?P<id>[a-z0-9.\-]+)(?:"\s*%\}|\})')
_TAB = re.compile(r'\{%\s*tab title="(?P<title>[^"]+)"\s*%\}(?P<body>.*?)\{%\s*/tab\s*%\}', re.S)
_TABLE = re.compile(r"\{%\s*table\s*%\}(?P<body>.*?)\{%\s*/table\s*%\}", re.S)
_HTML_TABLE = re.compile(r"<table>.*?</table>", re.S | re.I)
_ROW_BREAK = re.compile(r"\n\s*---\s*\n")
_ITEM = re.compile(r"(?m)^\s*\* ")
_DATE = r"[A-Z][a-z]+ [0-9]{1,2}, [0-9]{4}"


# --------------------------------------------------------------------------------------
# The page: sections, tabs, tables, rows
# --------------------------------------------------------------------------------------


def clean(text: str) -> str:
    """A cell's words: Markdoc tags, links and line-break marks taken out."""
    text = re.sub(r"\{%\s*sup\s*/%\}", "", text)
    text = re.sub(r"\{%\s*sup\s*%\}.*?\{%\s*/sup\s*%\}", "", text, flags=re.S)
    text = re.sub(r"\{%[^%]*%\}", " ", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.replace("\\\\", " ").replace("\\", " ")
    return re.sub(r"\s+", " ", text).strip()


# The elements that hold the cells rather than sit inside one, so an element boundary a
# cell sees always comes from something else and is worth a space. Named the way the
# Anthropic scraper names them, and for the reason it states there: the page wraps a
# price's unit, or a footnote's marker, in an element this has never seen, and two runs of
# text welded together ("$0.10Implicit caching only") are not the words the cell holds.
_STRUCTURE = ("table", "thead", "tbody", "tr", "td", "th")


def _unmarked(text: str) -> str:
    """One cell's text, with the page's footnote markers taken out of it.

    The page used to write the marker a table's footnote hangs off as Markdoc
    `{% sup %}*{% /sup %}`, which `clean()` drops whole. It now writes the marker itself,
    as a bare run of `*` right after the word it marks -- "Grounding with Google Search*",
    "$0.10 per song*", "$3.50 or $0.0053/min* (audio)", "and $0.113 per 4K image*." -- and
    that has to go the same way, or a price is left followed by words no clause of a cell
    can read ("after $3.50, '* (audio)' is not a clause this can read", 2026-12-16).

    The page writes emphasis with `*` as well, and `clean()` keeps that, so the two are
    told apart the way the page writes them: an emphasis run is one of a pair around its
    phrase ("*Same as Standard* $0.20, ...", "billed as **Output tokens** when created"),
    and a marker stands alone. The runs are paired up from the left, and the one a pair
    never reached is dropped. Every cell of the page as served on 2026-12-16 comes out of
    this the same as `clean()` leaves its Markdoc counterpart.
    """
    runs = list(re.finditer(r"\*+", text))
    if len(runs) % 2:
        last = runs[-1]
        text = text[: last.start()] + text[last.end():]
    return text.strip()


class _Cell:
    """One `<td>`/`<th>`: its text, joined the way `clean()` joins a Markdoc cell's lines."""

    def __init__(self) -> None:
        self.parts: list[str] = []

    def text(self) -> str:
        return _unmarked(re.sub(r"\s+", " ", "".join(self.parts)).strip())


class _Tables(HTMLParser):
    """Every `<table>` in a fragment: its rows, each a list of cells in page order.

    Adapted from the reader of the same name in the Anthropic scraper, which the HTML form
    of this page needs for the same reason it does: a cell's text is spread over lines with
    blank lines around it ("<td>\\n\\nNot available\\n\\n</td>"), and it is the cell's own
    text nodes, joined, that hold the words -- not the whitespace the page indents them
    with. Comments are dropped. A nested table is not expected here and would be read into
    its parent.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[_Cell]]] = []
        self._depth = 0
        self._row: list[_Cell] | None = None
        self._cell: _Cell | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self.tables.append([])
        elif self._depth and tag == "tr":
            self._row = []
            self.tables[-1].append(self._row)
        elif self._depth and tag in ("td", "th") and self._row is not None:
            self._cell = _Cell()
            self._row.append(self._cell)
        elif self._cell is not None and tag not in _STRUCTURE:
            self._cell.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._depth:
            self._depth -= 1
        elif tag in ("td", "th"):
            self._cell = None
        elif tag == "tr":
            self._row = None
        elif self._cell is not None and tag not in _STRUCTURE:
            self._cell.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.parts.append(data)


def _html_tables(fragment: str) -> list[list[list[_Cell]]]:
    """The tables of one HTML fragment, in page order."""
    parser = _Tables()
    parser.feed(fragment)
    parser.close()
    return parser.tables


def _table_rows(text: str) -> list[list[str]]:
    """The first table in `text`, in whichever form the page serves it, as rows of cells.

    The Markdoc form: a `{% table %}` block, one row per `\\n---\\n`-separated part, one
    cell per `* ` item. The HTML form: a `<table>` element, one row per `<tr>`, one cell
    per `<td>`/`<th>`, no separator row at all. Both come out as the same rows of strings,
    which is all the code below this line ever sees.
    """
    markdoc = _TABLE.search(text)
    if markdoc is not None:
        rows: list[list[str]] = []
        for row in _ROW_BREAK.split(markdoc["body"]):
            cells = [clean(cell) for cell in _ITEM.split("\n" + row)[1:]]
            if cells:
                rows.append(cells)
        return rows
    element = _HTML_TABLE.search(text)
    if element is None:
        return []
    found = _html_tables(element[0])
    return [[clean(cell.text()) for cell in row] for row in (found[0] if found else []) if row]


def _tab_bodies(body: str, tab_names: list[str]) -> list[tuple[str, str]]:
    """Each tab of a section, and the text holding its table, in both the forms served.

    The Markdoc form states them as `{% tab title="..." %}` blocks. The HTML form states
    each tab's label on a line of its own -- "Standard", "Batch" -- then its table, past a
    note where the tab carries one (the Contributor tab does). Which labels to look for is
    the mapping's business: `speeds` already names every tab this repository reads, and a
    name it lists is never a line of a table's own text. A section that states no tab at
    all -- one table and no label, as the Live and Lyria sections write it -- is the
    Standard tab, which is also what the Markdoc form falls back to with no `{% tab %}`.

    A tab Google renames is not read by the HTML form: its label is not one the mapping
    names, so its table is not split off the tab before it. The Markdoc form reports such a
    tab, and the run's entry floor is what catches the HTML form's.
    """
    found = [(tab["title"], tab["body"]) for tab in _TAB.finditer(body)]
    if found:
        return found
    labels = "|".join(sorted(re.escape(name) for name in tab_names))
    parts = re.split(r"(?m)^(" + labels + r")$", body)
    if len(parts) == 1:
        return [("Standard", body)]
    # What precedes the first label, then a label and its body alternately. The part before
    # the first label holds a table only for a section that writes one without a label, and
    # is dropped there like any other text with no table in it.
    return [("Standard", parts[0])] + list(zip(parts[1::2], parts[2::2]))


@dataclass
class Section:
    title: str
    anchor: str
    ids: list[str]
    tabs: dict[str, list[list[str]]]


def sections(page: str, mapping: JSONDict) -> list[Section]:
    """The page's sections, each with the rows of the table under every tab it states."""
    tab_names = list(cast("dict[str, str | None]", mapping["speeds"]))
    out: list[Section] = []
    for chunk in re.split(r"(?m)^## ", page)[1:]:
        title_line, _, body = chunk.partition("\n")
        anchor = _SECTION_ID.search(title_line)
        title = clean(_SECTION_ID.sub("", title_line))
        # The ids are the italic line under the title, `*[`id`](...), [`id`](...)*`: only
        # that line, since a warning further down may name another model.
        start = body.find("*[`")
        id_line = body[start:body.find("*", start + 1)] if start >= 0 else ""
        ids = list(dict.fromkeys(m["id"] for m in _MODEL_ID.finditer(id_line)))
        tabs: dict[str, list[list[str]]] = {}
        for title_tab, tab_body in _tab_bodies(body, tab_names):
            rows = _table_rows(tab_body)
            if rows:
                tabs[title_tab] = rows
        out.append(Section(title, anchor["id"] if anchor else "", ids, tabs))
    return out


# --------------------------------------------------------------------------------------
# A paid tier cell, clause by clause
# --------------------------------------------------------------------------------------


@dataclass
class Clause:
    amount: Decimal
    unit: str            # "mtok", "storage", "image", "song"
    kinds: list[str]     # token kinds: "text", "image", "audio", "video"; [] if none stated
    tier: str            # "", "low", "high"
    size: int | None     # the prompt size a tier names, in thousands
    through: dt.date | None
    starting: dt.date | None


def _date(text: str) -> dt.date:
    return dt.datetime.strptime(text, "%B %d, %Y").date()


def known_prose(words: str, prose: set[str], patterns: list[re.Pattern[str]]) -> bool:
    """Whether words after a figure are ones the mapping says carry no price of their own."""
    return words in prose or any(pattern.fullmatch(words) for pattern in patterns)


def clauses(cell: str, mapping: JSONDict, where: str) -> list[Clause]:
    """Every price a paid tier cell states, estimates left out."""
    kinds_known = cast("dict[str, list[str]]", mapping["kinds"])
    prose = set(cast("list[str]", mapping["prose_without_price"]))
    prose_patterns = [re.compile(pattern) for pattern in cast("list[str]", mapping["prose_without_price_patterns"])]
    # Google states a per-minute equivalent beside some rates, and marks the ones it
    # rounds with `~`: "$3.00 or $0.005/min (audio)", "$1.00 or ~$0.015/min (image/video
    # at 1 FPS)" -- the tilde appeared on 2026-12-17 and stopped the run. None of it is
    # read: the equivalent is the page's own arithmetic on the rate beside it, and that
    # rate is what is billed. A rate the page prices per minute outright -- "$0.09 per
    # minute, billed per second", on the Live duplex session -- says so without the word
    # "or", and is read, so it must not be swept up here.
    #
    # A figure restated as the sum it is made of goes the same way as the equivalents:
    # "$0.105 per minute, billed per second ($0.09 audio + $0.015 video)" is the rate
    # beside it taken apart, not a second price, and read as one its two parts would
    # each land in the field the whole already fills.
    text = re.sub(r"\s+or\s+~?\$[0-9.]+\s*/\s*min", "", cell)
    text = re.sub(r"\(\$[0-9.]+ per [a-z]+\)", "", text)
    text = re.sub(r"\s*\(\$[0-9.]+[^()$]*\+\s*\$[0-9.]+[^()$]*\)", "", text)
    text = re.split(r"(?i)equivalent to", text, maxsplit=1)[0]
    found: list[Clause] = []
    for match in re.finditer(r"\$(?P<amount>[0-9]+(?:\.[0-9]+)?)(?P<rest>[^$]*)", text):
        rest = match["rest"]
        unit = "mtok"
        storage = re.match(r"\s*/ 1,000,000 tokens per hour \(storage price\)", rest)
        per_item = re.match(r"\s*per (?P<item>image|song)\b", rest)
        per_minute = re.match(r"\s*per minute\b", rest)
        # Everywhere but one table the page states the token unit in the column heading
        # ("Paid Tier, per 1M tokens in USD") and leaves the cell a bare figure. The Live
        # duplex table heads its column "Paid Tier, in USD" instead and writes the unit in
        # each cell ("$1.50 per 1M tokens"), which read as nothing until 2026-12-17.
        per_mtok = re.match(r"\s*per (?:1M|1,000,000) tokens\b", rest)
        if storage:
            unit, rest = "storage", rest[storage.end():]
        elif per_item:
            unit, rest = per_item["item"], rest[per_item.end():]
        elif per_minute:
            unit, rest = "minute", rest[per_minute.end():]
        elif per_mtok:
            rest = rest[per_mtok.end():]
        kinds: list[str] = []
        stated = re.match(r"\s*\((?P<kinds>[^)]*)\)", rest)
        # A parenthesis straight after a figure is normally the kinds of token it prices
        # ("$0.50 (audio)"), and a word it does not know fails the run. The Live duplex
        # writes its caching note in that same place -- "$0.075 per 1M tokens (implicit
        # caching only, 95% discount)" -- so a parenthesis the mapping already knows as
        # prose is left where it is, for the check below to read as the note it is.
        if stated and unit == "mtok" and not known_prose(stated.group(0).strip(), prose, prose_patterns):
            words = re.split(r"\s*/\s*|\s+and\s+", stated["kinds"].strip())
            for word in words:
                if word not in kinds_known:
                    raise ScrapeError(f"{where}: ${match['amount']} is for {stated['kinds']!r}, "
                                      f"a kind of token the mapping does not name.")
                kinds += kinds_known[word]
            rest = rest[stated.end():]
        tier, size = "", None
        prompts = re.match(r"\s*,\s*prompts\s*(?P<op><=|>)\s*(?P<size>[0-9]+)k(?: tokens)?", rest)
        if prompts:
            tier, size = ("low" if prompts["op"] == "<=" else "high"), int(prompts["size"])
        through = re.search(r"through (" + _DATE + r")\.?", rest)
        starting = re.search(r"starting (" + _DATE + r")\.?", rest)
        leftover = rest
        for part in (prompts, through, starting):
            if part:
                leftover = leftover.replace(part.group(0), " ")
        # Whatever is left must be words the mapping knows to carry no price: a figure
        # followed by anything else ("per sticker", "per minute") is not placed by guess.
        # A sentence Google varies within -- the discount an implicit caching note states
        # -- is named as a pattern instead, so the note is read whatever it says there.
        words = re.sub(r"\s+", " ", leftover).strip()
        if not known_prose(words, prose, prose_patterns):
            raise ScrapeError(f"{where}: after ${match['amount']}, {rest.strip()!r} is not a clause this can read.")
        found.append(Clause(Decimal(match["amount"]), unit, sorted(set(kinds)), tier, size,
                            _date(through.group(1)) if through else None,
                            _date(starting.group(1)) if starting else None))
    return found


def valid_on(found: list[Clause], day: dt.date) -> list[Clause]:
    """The clauses that hold on `day`: undated ones, and dated ones whose dates include it."""
    return [c for c in found
            if (c.through is None or day <= c.through) and (c.starting is None or day >= c.starting)]


# --------------------------------------------------------------------------------------
# Rows into fields
# --------------------------------------------------------------------------------------


FIELD_BY_SIDE = {"in": "in_per_mtok", "out": "out_per_mtok", "cache": "cache_read_per_mtok"}
UNIT_FIELDS = {"storage": "cache_storage_per_mtok_hour", "image": "per_image", "song": "per_song"}

# The unit a field's own name states, read off the end of it. This repository spells the
# unit out in the key so that a consumer cannot apply a per-token price to a per-page
# model; that same spelling is what lets a row the mapping points straight at a field --
# Google's Live duplex session is priced by the minute, which is no side of a call -- be
# checked against the unit the cell states. Only the units such a row can state are
# listed: a field ending in anything else is a mapping mistake, reported, not guessed at.
FIELD_UNITS = (("mtok", "_per_mtok"), ("minute", "_minute"))


def field_unit(field: str) -> str | None:
    """The unit a field's name states, or None if it states none this can read."""
    for unit, suffix in FIELD_UNITS:
        if field.endswith(suffix):
            return unit
    return None


def row_fields(side: str | None, forced: list[str] | None, cell: str, mapping: JSONDict, day: dt.date,
               where: str, field: str | None = None) -> tuple[dict[str, Decimal], int | None]:
    """A row's prices as fields, and the threshold its prompt-length tiers state.

    A row the mapping points at a side of a call (`side`) publishes under the field that
    side and the kinds of token it names. A row it points at a field (`field`) publishes
    there whatever shape the row has, and the unit the field's name states has to be the
    unit the cell states: otherwise a per-minute row would be published as a token price.
    """
    prefixes = cast("dict[str, str | None]", mapping["kind_prefixes"])
    fields: dict[str, Decimal] = {}
    sizes: set[int] = set()
    found = clauses(cell, mapping, where)
    valid = valid_on(found, day)
    if found and not valid:
        raise ScrapeError(f"{where}: no price in {cell!r} holds on {day}. Its dates leave a gap.")
    for clause in valid:
        if field is not None:
            stated = field_unit(field)
            if stated is None:
                raise ScrapeError(f"{where}: the mapping writes this row into {field}, a name that states no unit.")
            if stated != clause.unit:
                raise ScrapeError(f"{where}: the row is priced per {clause.unit}, and the mapping writes it into "
                                  f"{field}, which states the unit {stated}.")
            names = [field]
        elif clause.unit != "mtok":
            if clause.unit not in UNIT_FIELDS:
                raise ScrapeError(f"{where}: the row is priced per {clause.unit}, and the mapping names no unit "
                                  f"field for it.")
            names = [UNIT_FIELDS[clause.unit]]
        else:
            if side is None:
                raise ScrapeError(f"{where}: the mapping names neither a side nor a field for this row.")
            kinds = forced if forced is not None else (clause.kinds or ["text"])
            names = []
            for kind in kinds:
                prefix = prefixes[kind]
                if prefix is None:
                    continue  # video: not published
                names.append(prefix + FIELD_BY_SIDE[side])
        for name in names:
            if clause.tier == "high":
                name += "_long_context"
            if clause.size is not None:
                sizes.add(clause.size)
            if name in fields and fields[name] != clause.amount:
                raise ScrapeError(f"{where}: two prices for {name} on {day}: {fields[name]} and {clause.amount}.")
            fields[name] = clause.amount
    if len(sizes) > 1:
        raise ScrapeError(f"{where}: prompt-length tiers at {sorted(sizes)}k; one threshold per model.")
    return fields, (sizes.pop() * 1000 + 1 if sizes else None)


def feature_spec(feature: str, mapping: JSONDict) -> JSONDict | None:
    """What the mapping says a row prices, or None if it names no such row.

    Read by name, then by name with a trailing qualifier dropped, because Google qualifies
    the row as it adds what the row covers: the same price appears as "Input price", as
    "Input price (text, image, video)", and -- from 2026-11-12 on Gemini Decision 1 -- as
    "Input price (text, image, video, audio, PDF)". Each of those is one price for every
    kind it names, so the words in the parenthesis are not parsed as kinds; a row that
    names kinds one price at a time ("Image input price") is listed with them instead.

    Dropping the qualifier can only turn a row the mapping does not name into one it does.
    A row that is still unknown is reported by its caller, never guessed at, and two rows
    that fold onto one field with different figures fail the run.

    The spec names either a `side` of a call, read with the kinds of token the cell states,
    or a `field` to write the price into -- for a row whose price is not per token at all,
    as the Live duplex session rate is per minute. The two are read by `row_fields`. A row
    the page announces without charging it yet also carries `coming_soon`, and the field it
    produces is named on the entry as one not yet in service.
    """
    features = cast("dict[str, JSONDict]", mapping["features"])
    known = features.get(feature)
    if known is not None:
        return known
    return features.get(re.sub(r"\s*\([^)]*\)\s*$", "", feature))


def tab_entry(section: Section, rows: list[list[str]], mapping: JSONDict, day: dt.date,
              where: str) -> tuple[list[tuple[str, JSONDict]], list[str]]:
    """One tab's table: the entry for every model of the section, or, for a section whose rows
    each name a model (Lyria 3), one entry per row."""
    ignored = set(cast("list[str]", mapping["features_ignored"]))
    header = rows[0] if rows else []
    if header[:2] != ["Feature", "Free Tier"] or len(header) != 3 or not header[2].startswith("Paid Tier"):
        raise ScrapeError(f"{where}: a table headed {header}, not Feature | Free Tier | Paid Tier.")
    entry: JSONDict = {}
    per_row: list[JSONDict] = []
    notes: list[str] = []
    threshold: int | None = None
    coming_soon: list[str] = []
    free_inputs = False
    for cells in rows[1:]:
        if len(cells) != 3:
            raise ScrapeError(f"{where}: a row of {len(cells)} cells: {cells!r}.")
        feature, free, paid = cells
        if feature in ignored:
            continue
        spec = feature_spec(feature, mapping)
        if spec is None:
            if re.search(r"\$[0-9]", paid) and re.search(r"per (song|image)", paid):
                fields, _ = row_fields("out", None, paid, mapping, day, where)
                per_row.append(dict(fields))
                continue
            notes.append(f"{where}: a row {feature!r} the mapping does not name; not read")
            continue
        if paid in ("Not available", "Not Supported", ""):
            if spec.get("side") == "in" and free == "Free of charge":
                free_inputs = True
            continue
        forced = cast("list[str] | None", spec.get("kinds"))
        named = cast("str | None", spec.get("field"))
        if named is None and spec.get("side") is None:
            raise ScrapeError(f"{where}: the mapping names the row {feature!r} with no side and no field.")
        fields, size = row_fields(cast("str | None", spec.get("side")), forced, paid, mapping, day,
                                  f"{where}, {feature}", field=named)
        # The page can state a rate it does not charge yet -- the duplex standby rate is
        # written beside "coming soon". The mapping says so on the row, and the fields it
        # produced are named on the entry so a consumer does not bill them yet.
        if spec.get("coming_soon") is True:
            coming_soon.extend(fields)
        for name, value in fields.items():
            if name in entry and entry[name] != value:
                raise ScrapeError(f"{where}: {name} is priced twice.")
            entry[name] = value
        if size is not None:
            if threshold is not None and threshold != size:
                raise ScrapeError(f"{where}: prompt-length tiers at two sizes.")
            threshold = size
    if threshold is not None:
        entry["long_context_threshold"] = threshold
    if coming_soon:
        entry["coming_soon"] = sorted(set(coming_soon))
    if not entry and not per_row and free_inputs:
        entry = {"free": True}
    if per_row:
        if entry:
            raise ScrapeError(f"{where}: rows priced per item and rows priced per token in one table.")
        if len(per_row) != len(section.ids):
            raise ScrapeError(f"{where}: {len(per_row)} priced rows for {len(section.ids)} model ids.")
        return list(zip(section.ids, per_row)), notes
    ids = section.ids or ([section.anchor] if section.anchor else [])
    return [(model_id, dict(entry)) for model_id in ids], notes


# --------------------------------------------------------------------------------------
# The tools table
# --------------------------------------------------------------------------------------


def tool_entries(section: Section, mapping: JSONDict) -> tuple[dict[str, JSONDict], list[str]]:
    specs = cast("list[JSONDict]", mapping["tools"])
    ignored = set(cast("list[str]", mapping["tools_ignored"]))
    rows = section.tabs.get("Standard") or []
    out: dict[str, JSONDict] = {}
    notes: list[str] = []
    named = {s["row"] for s in specs}
    for cells in rows[1:]:
        feature = cells[0]
        if feature in ignored:
            continue
        if feature not in named:
            notes.append(f"tools: a row {feature!r} the mapping does not name; not read")
    for spec in specs:
        cells = next((c for c in rows[1:] if c[0] == spec["row"]), None)
        if cells is None:
            raise ScrapeError(f"tools: no row {spec['row']!r}. The tools table has changed.")
        match = re.search(cast(str, spec["pattern"]), cells[2])
        if match is None:
            raise ScrapeError(f"tools: {spec['row']} is priced {cells[2]!r}, not as the mapping expects.")
        key = cast(str, spec["key"])
        out[key] = {"kind": "product", "display_name": cast(str, spec["display_name"]),
                    "per_1k_calls": check_price(f"{PROVIDER_ID}/{key}", "per_1k_calls", float(match["amount"]))}
    return out, notes


# --------------------------------------------------------------------------------------
# Putting it together
# --------------------------------------------------------------------------------------


def _batch_name(field_name: str) -> str:
    if field_name.endswith("_long_context"):
        return field_name[: -len("_long_context")] + "_batch_long_context"
    return field_name + "_batch"


def extract_models(page: str, mapping: JSONDict, day: dt.date) -> tuple[dict[str, JSONDict], list[str]]:
    speeds = cast("dict[str, str | None]", mapping["speeds"])
    skipped = set(cast("list[str]", mapping["sections_not_read"]))
    by_speed: dict[str, dict[str, JSONDict]] = {}
    products: dict[str, JSONDict] = {}
    notes: list[str] = []
    for section in sections(page, mapping):
        if section.anchor in skipped:
            continue
        if section.anchor == mapping["tools_section"]:
            products, tool_notes = tool_entries(section, mapping)
            notes += tool_notes
            continue
        if not section.tabs:
            notes.append(f"a section {section.title!r} with no price table; not read")
            continue
        for tab, rows in section.tabs.items():
            if tab not in speeds:
                notes.append(f"{section.title}: a tab {tab!r} the mapping does not name; not read")
                continue
            speed = speeds[tab]
            if speed is None:
                continue  # Contributor: invitation only
            entries, tab_notes = tab_entry(section, rows, mapping, day, f"{section.title} / {tab}")
            notes += tab_notes
            target = by_speed.setdefault(speed, {})
            for model_id, entry in entries:
                if model_id in target:
                    raise ScrapeError(f"{model_id}: priced in two sections.")
                if entry:
                    target[model_id] = entry
    models: dict[str, JSONDict] = {k: dict(v) for k, v in by_speed.get("standard", {}).items()}
    for model_id, entry in by_speed.get("batch", {}).items():
        if model_id not in models:
            notes.append(f"{model_id}: batch prices, and no standard price; its batch prices are not published")
            continue
        for name, value in entry.items():
            if name in ("long_context_threshold", "free"):
                continue
            models[model_id][_batch_name(name)] = value
    for speed in ("flex", "priority"):
        for model_id, entry in by_speed.get(speed, {}).items():
            key = f"{model_id} ({speed})"
            models[key] = dict(entry)
            models[key]["api_ids"] = [model_id]
    out: dict[str, JSONDict] = {}
    for key, entry in models.items():
        out[key] = {k: (check_price(f"{PROVIDER_ID}/{key}", k, float(v)) if isinstance(v, Decimal) else v)
                    for k, v in entry.items()}
        out[key].setdefault("display_name", key)
    clash = sorted(set(out) & set(products))
    if clash:
        raise ScrapeError(f"{clash} named both as a model and as a tool.")
    out.update(products)
    if len(out) < int(cast(int, mapping["min_entries"])):
        raise ScrapeError(f"only {len(out)} entries read. The page changed shape; refusing to publish so few.")
    return out, notes


def extract_new_models(
    fetch: Fetcher, mapping: JSONDict, current_block: JSONDict | None = None
) -> tuple[dict[str, JSONDict], list[str]]:
    """The one callback provider_runner needs. One source, read once, for the run's date.

    `current_block` is accepted and unused: the runner hands every provider the block it
    last published, and this one reads nothing out of it.
    """
    return extract_models(fetch(cast(str, mapping["source"])), mapping, provider_runner.run_date())


def main(argv: list[str] | None = None) -> int:
    return provider_runner.main(PROVIDER_ID, extract_new_models, DEFAULT_MAPPING, DEFAULT_CURRENT, CLI_SUMMARY, argv)


if __name__ == "__main__":
    raise SystemExit(main())
