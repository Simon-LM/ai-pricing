#!/usr/bin/env python3
"""Read Mistral's public prices and work out what pricing.json's providers.mistral
block should say.

Standard library only. It reads Mistral's public pages and nothing else, and it works
out one provider's block from them. NO KEY IS REQUIRED: without one, this run is exactly
what it was before the optional source below existed.

A SECOND SOURCE IS READ WHEN ONE IS OFFERED: <https://api.mistral.ai/v1/models>, read
only when MISTRAL_API_KEY is set in the environment. Mistral publishes no public pricing
endpoint -- the one that returns prices wants an admin key, which an open-source tool
must never ask for -- but the model list answers to any key an account holds, and it is
the one place that says which ids Mistral serves TODAY, aliases included, including the
models its documentation has not written a page for yet. It states NO PRICE. So it cannot
move a figure: the documentation still decides every price in the block, and a model this
source alone names is published sold-but-unpriced. What the API is read for is the rest
of the INVENTORY, and its answer is UNIONED with the documentation's, never allowed to
override it: an id nothing claims opens an entry of its own; and a model one entry already
states an id of adds the ids of it that nothing states yet, rather than opening a second
entry. Nothing is ever removed on that answer's word: the list is what ONE key may call
today, and a model can be missing from it for reasons that say nothing about whether
Mistral still sells it -- its id has not been added there yet, or that key is not
entitled to it. An absence is not a withdrawal, so an entry leaves the block only where
the documentation stops offering it, which the docs half decides on its own. A
request that FAILS contributes nothing at all -- a request that did not answer is not a
source that answered nothing -- so the block is then the documentation's alone, and the
run reports the check it could not make. The key comes from that environment variable and nowhere
else: never from a file, never written to a candidate, a log or a message, and never sent
to any host but that one.

This script DOES NOT WRITE pricing.json. It writes candidate files into an output
directory and reports which one, if any, the caller should promote. That is
deliberate: "leave pricing.json untouched on every failure path" is then a property
of the design rather than a branch of code somebody has to remember to get right.

ONE SOURCE FOR THE PRICES: <https://docs.mistral.ai/models>. Its index lists the
models currently offered, one card each, and the models it has deprecated further down
the same page as plain table rows; every link, card or row, goes to a page streaming a
machine-readable model object -- `{"name": "Codestral", "modelIds": ["codestral-2508"],
"pricing": [{"direction": "input", "priceUsd": 0.3, "unit": "/M Tokens"}]}` -- with a
`status` flag and the dates a deprecated model retires. It is by far the better source:
structured, with the unit stated per figure rather than implied by a label.

THE PAGE STREAMS A WHOLE MODEL OBJECT, not the handful of named keys it used to. It
carries `name` (the label to publish under), `modelIds` (what a caller passes as the
model), `isFree`, a `status` -- "ga", "deprecated" or "retired" -- and a `pricing` LIST,
one row per figure, each naming its `direction` ("input" or "output"), its `priceUsd`,
its `unit` and its `label`. A model the index lists but the page marks `retired` is
treated as gone, exactly like one that has left the index. One it marks `deprecated` is
still sold, so it stays published with its prices, carrying `deprecated: true`, the day
it was deprecated (`deprecated_since`, from `deprecatedAt`) and the day it retires
(`retires_on`, from `retiredAt`) where the page states them.

A SECOND PAGE IS READ FOR ONE SENTENCE: the batch API documentation,
<https://docs.mistral.ai/studio/batch-processing>, which states that batch API is
available for all models and offers a 50% discount on it. Mistral states that
discount as words, not as a figure beside each price, so the batch figures this
block publishes are WORKED OUT rather than read -- and every entry carrying one says
so, in `batch_derived`, so a consumer can tell the two kinds of claim apart. Which
units the discount may be applied to is decided in mapping.json's `batch` block, not
here, and the percentage is parsed rather than written down: the day Mistral says
30%, this block follows.

A PAGE THAT STOPS STATING IT IS REPORTED, NOT FATAL. On 2026-11-25 that page began
returning 404, and the run stopped before reading a single model: one sentence about a
discount withheld every model price in the block. It no longer does. When the discount
cannot be read, the block derives its figures on the rate its own published entries
record in `batch_derived` -- the rate Mistral last stated -- marks every figure derived
that way as unconfirmed, and reports what it could not check. Those figures still
publish, and the alert is a note prefixed `unconfirmed: `, which the workflow turns into
an issue of its own that closes on the first run that confirms the rate again.

A THIRD PAGE USED TO BE READ FOR ONE TABLE: the API pricing page,
<https://docs.mistral.ai/inference/pricing>, whose "Voice agents" section was the one
price on it no model page stated -- the Voice Agents API, billed per minute of
conversation, $0.04 with Mistral Small 4 and $0.08 with "larger models" on 2026-11-10.
On 2026-11-26 that section went: the page now renders its own model-family tables
("Generalist models", "Audio models", ...) and states no per-conversation-minute price
anywhere, and the section that carried it -- identified by a `sectionId` and a sentence
naming its unit -- is gone. The price cannot be read from anything that is left, so
this scraper does not guess one at it: the Voice Agents rows are now published as
sold-but-unpriced, the same treatment the other products get, from the row names the
mapping states -- still sold, with the last figure observed kept beside the marker, and
reported once. Reading the table is still attempted first, so that if Mistral states the
price in the old shape again it is read rather than missed.

The products -- web search, code execution, image generation, libraries, data
capture and the two classifier models -- used to come from
<https://mistral.ai/pricing/api>, once the only page that priced them. There is
nothing to call for any of them, and they carry `"kind": "product"`. Mistral
retired that page in October 2026: it states no product price any more, and no
replacement states one either. This scraper does not read it, nor any page, for
them -- the mapping's `products` list is their whole inventory now, kept by hand,
and every name in it is published sold-but-unpriced. The runner dates the
transition, keeps the last prices actually observed beside the marker, and reports
it once.

Reading only the pricing page, as an earlier version did, silently missed four
priced models the docs list and the pricing page did not: OCR 4.0, OCR 3, Leanstral
1.5, and Voxtral Mini Transcribe 2 -- the last of which the pricing page had dropped
while Mistral was still selling it, so this repository published it as withdrawn.
A marketing page is not an inventory.

Entries are keyed by the NAME the source states -- "ocr 4.0", "web search" -- not by
API model id. The docs pages do carry the ids, in a `modelIds` array; publishing them
is a separate decision, and this file makes it (see `api_ids` below) without using the
page's `aliases`, which repeat the slug -- a string nothing can be called as.

Outcomes, matching the three the workflow must implement:

  unchanged  figures identical -> out/stamped.json  (same figures, fresh checked_utc)
  changed    a figure moved    -> out/stamped.json and out/updated.json (the new figures)
  failure    fetch, parse or validation failed -> out/error.txt, exit code 1, no candidates

Usage:
    scripts/providers/mistral/scrape.py --out-dir .ci-out                      # live
    scripts/providers/mistral/scrape.py --out-dir .ci-out --offline m.json     # fixtures

`--offline` serves the pages from disk. `--offline-api <file>` does the same for the
optional API source, and is read only when MISTRAL_API_KEY is set: offline, a run that
has a key must never reach the network, so the payload comes from the file -- a file that
cannot be read is the offline form of a request that failed, and contributes nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, cast

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_SCRIPTS_DIR))

from fetch import FETCH_TIMEOUT_SECONDS, USER_AGENT  # noqa: E402
import nextjs_flight  # noqa: E402
import provider_runner  # noqa: E402
from provider_runner import UNCONFIRMED_PREFIX, Fetcher, ScrapeError  # noqa: E402
from pricing_validate import JSONDict, check_price  # noqa: E402

PROVIDER_ID = "mistral"

REPO_ROOT = _SCRIPTS_DIR.parent
DEFAULT_MAPPING = Path(__file__).resolve().parent / "mapping.json"
DEFAULT_CURRENT = REPO_ROOT / "pricing.json"

# The API's own model list: an OPTIONAL second source, read only when the environment
# says so. Every other source this file reads is a page anyone can open; this one wants
# a key, and it states no price -- so it is never where a figure comes from. What it is
# good for is the other half of the inventory: it lists every id Mistral answers to
# today, aliases included, including the models its documentation has yet to write a page
# for. Read, its answer is UNIONED with what the documentation states and never allowed
# to override it; not read, nothing about this run changes.
API_MODELS_URL = "https://api.mistral.ai/v1/models"
API_KEY_ENV = "MISTRAL_API_KEY"

# Replaced in tests, as fetch.OPEN is: the one credentialed request this repository makes
# has to be exercisable without a socket, and a 401 is not something to arrange by hand
# against Mistral's real endpoint. Declared as a callable so a stand-in can be assigned to
# it without a `type: ignore`, exactly as the shared fetcher does.
_OPEN: Callable[..., Any] = urllib.request.urlopen

# What an entry the API alone names records in its internal `unpriced` marker, and why.
# provider_runner pops the marker, stamps `unpriced_since`, keeps any prices observed
# since beside it and reports the transition once -- so what a consumer reads in the file
# is the date, not this sentence. It says the one honest thing that can be said about an
# id the documentation has not priced: it is sold and callable, and nothing states what
# it costs.
_API_ONLY_REASON = "the API serves this id; the documentation states no price yet"

# Kept as its own constant rather than read off __doc__: the module docstring is
# stripped to None under `python -OO`, which would otherwise take this script down
# for a reason with nothing to do with argparse.
CLI_SUMMARY = "Read Mistral's public prices and work out what providers.mistral should say."

# How the docs index links a model, in the two shapes the page uses. A CURRENT model is
# a card: an <a> covering the whole card, pointing at the model's page, whose label --
# hidden from sight -- is the model's name. A model Mistral has deprecated or retired is
# a row of the "Deprecated & retired models" table further down the same page instead, a
# differently styled link with a visible title. Both are read: a deprecated model is
# still sold and must keep being visited, and the page that says "retired" is what tells
# the two apart. Matching bare hrefs would pull in every model either table names, so
# each shape is matched by its own markup.
_INDEX_CARD = re.compile(
    r'<a[^>]+href="(?P<href>/models/[a-z0-9.-]+)"[^>]*>'
    r'\s*<span class="opacity-0">(?P<name>[^<]*)</span>'
)
_INDEX_ROW = re.compile(
    r'<a class="w-full min-w-0 flex gap-1 hover:underline" href="(?P<href>/models/[a-z0-9.-]+)">'
    r'\s*<p class="text-button-small font-mistral truncate">(?P<name>[^<]*)</p></a>'
)

# How the batch discount is stated on the batch API page: "at a 50% discount", "We
# offer a 50% discount on batch API". Matched loosely on the number so that a change
# from 50 to 30 is followed rather than ignored, and never matched on the sentence
# around it, which is marketing copy and gets rewritten.
_BATCH_DISCOUNT = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*discount", re.I)

# How a published entry records the rate its batch figures were derived from: "50% off
# the stated rate, as Mistral's batch API documentation states". Read back out of
# `batch_derived` when the page that states the rate cannot be read, so that the
# fallback is the rate Mistral actually last said rather than a number written into this
# file. Anchored at the start and matched loosely after the rate: the wording on either
# side of it has changed once already (the unconfirmed form says something else after the
# comma) and neither half is the figure.
_PUBLISHED_BATCH_RATE = re.compile(r"^(?P<percent>\d+(?:\.\d+)?)% off the stated rate")


# --------------------------------------------------------------------------------------
# docs.mistral.ai -- the models
# --------------------------------------------------------------------------------------


def parse_index(html_text: str) -> dict[str, str]:
    """Return {page path: model name} for every model the docs index links.

    Both the current models, one card each, and the deprecated and retired ones the
    table further down lists as rows. A deprecated model is still sold, so it must keep
    being visited, and only its own page can say whether the source has really stopped
    offering it. Keyed by path, so a model listed in both shapes -- or twice, as the page
    has been seen to render its cards -- is visited once.
    """
    found = {m.group("href"): m.group("name").strip() for m in _INDEX_CARD.finditer(html_text)}
    found.update({m.group("href"): m.group("name").strip() for m in _INDEX_ROW.finditer(html_text)})
    if not found:
        raise ScrapeError(
            "no model card found on the docs index. The layout has changed: this scraper "
            "expects each model to be linked from a card whose hidden label -- a span "
            "carrying the opacity-0 class -- is the model name, or from a row of the "
            "deprecated-models table."
        )
    return found


def _first_model_record(node: object) -> JSONDict | None:
    """The first dict below `node` carrying both `slug` and `pricing`, or None.

    Both keys together, not either alone: the page's route params carry a `slug`, and
    objects nested inside the model -- its licence, its capabilities -- carry one too,
    so `slug` on its own is not the model; and a licence carries no `pricing`. The pair
    is unique to the model object.
    """
    if isinstance(node, dict):
        if "slug" in node and "pricing" in node:
            return cast(JSONDict, node)
        for value in node.values():
            record = _first_model_record(value)
            if record is not None:
                return record
    elif isinstance(node, list):
        for item in node:
            record = _first_model_record(item)
            if record is not None:
                return record
    return None


def find_model_record(html_text: str) -> JSONDict | None:
    """The model object a docs model page streams, or None if it streams none.

    The page renders its content from an object it streams in a Flight payload, split
    into records by a `\\n<id>:` boundary. Each record is tried on its own and walked
    for the model object, because the object is nested inside the rendered tree rather
    than being a record of its own. A record that does not parse is skipped: a page
    carries many, this is after one, and a malformed record elsewhere is not a reason to
    fail. Looking a value up by key instead -- `find_value(html, "name")` -- answers with
    a licence's name, which is why the object is located by its two unique keys.
    """
    for chunk in nextjs_flight.decoded_chunks(html_text):
        for part in re.split(r"\n[0-9a-z]{1,3}:", chunk):
            part = part.strip()
            if '"slug"' not in part or '"pricing"' not in part:
                continue
            try:
                payload = json.loads(part)
            except json.JSONDecodeError:
                continue
            record = _first_model_record(payload)
            if record is not None:
                return record
    return None


def parse_model_page(html_text: str, path: str) -> tuple[str, JSONDict, list[str]]:
    """Return (name, model object, api ids) for one docs model page.

    The whole object is returned rather than the handful of fields read out of it,
    because the caller needs several -- the price list, the status, the deprecation
    dates -- and re-walking the page for each would be the same parse done twice.

    The api ids are the strings a caller passes as the model, which the page states in
    `modelIds`, most specific first and usually ending in a `-latest` alias. Not the
    object's `aliases`, which repeat the page's own slug -- a string no API answers to.
    """
    record = find_model_record(html_text)
    if record is None:
        raise ScrapeError(
            f"{path}: the page streams no model object. The data shape has changed: no "
            f"record on it carries both a `slug` and a `pricing` list."
        )

    name = record.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ScrapeError(
            f"{path}: the model object states no name. Its data shape has changed, and "
            f"the key this model would be published under cannot be read."
        )

    api_ids: list[str] = []
    model_ids = record.get("modelIds")
    if model_ids:
        if not isinstance(model_ids, list) or not all(isinstance(i, str) for i in model_ids):
            raise ScrapeError(
                f"{path}: modelIds is not a list of strings. The data shape has changed, "
                f"and publishing a malformed identifier is worse than publishing none."
            )
        # Order is meaning here, so it is preserved rather than sorted: the versioned id
        # comes first and the moving alias last. Duplicates would fail validation, and
        # the page has been seen to repeat its payload.
        api_ids = list(dict.fromkeys(i.strip() for i in cast("list[str]", model_ids) if i.strip()))

    return name.strip(), record, api_ids


def _stated_day(record: JSONDict, key: str, path: str) -> str | None:
    """The day of an ISO timestamp the model object states, or None if it states none.

    `deprecatedAt` and `retiredAt` arrive as full timestamps -- "2026-10-31T00:00:00.000Z"
    -- and what is published is the day alone. A value that is present and is not one is
    a shape change, not a missing date, so it fails the run rather than quietly
    publishing a model with no retirement date.
    """
    value = record.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d{2}-\d{2}", value):
        raise ScrapeError(
            f"{path}: {key} is not an ISO timestamp ({value!r}). The data shape has changed."
        )
    return value[:10]


def docs_entry(model_id: str, record: JSONDict, mapping: JSONDict) -> tuple[JSONDict, list[str]]:
    """Turn one docs model object into an entry, plus anything a human should see."""
    notes: list[str] = []

    # `free` is stated by the source itself rather than inferred from a figure of 0,
    # so it is taken as said -- unlike OVH's catalog, which has no such flag and where
    # "every unit is 0" is the only thing that can stand in for one.
    if record.get("isFree") is True:
        return {"free": True}, notes

    denominators: JSONDict = mapping["denominators"]
    labels: JSONDict = mapping["labels"]
    entry: JSONDict = {}

    rows = record.get("pricing")
    if not isinstance(rows, list):
        raise ScrapeError(
            f"{model_id}: the model object's pricing is not a list. The data shape has changed."
        )

    for row in cast("list[JSONDict]", rows):
        if not isinstance(row, dict):
            raise ScrapeError(f"{model_id}: a pricing row is not an object.")

        # `direction` names the side; `unit` names the figure's unit, as the old page's
        # "denominator" did. Read once: the page decides what is in each cell, so each is
        # `Any` until it has been looked at, and only a string can name a row in `labels`.
        direction = row.get("direction")
        unit = row.get("unit")
        label = row.get("label")
        price = row.get("priceUsd")

        # A zero here is this source saying "this side is not billed" -- Voxtral TTS
        # charges for the audio it generates and nothing for the text it is given. It is
        # not the ambiguous zero OVH's catalog produces, because this source states
        # `isFree` separately when a model is actually free, so there is nothing to
        # report and nothing to publish.
        if not isinstance(price, bool) and isinstance(price, (int, float)) and price == 0:
            continue

        side = direction if isinstance(direction, str) else None
        by_label = labels.get(label) if isinstance(label, str) else None
        field = by_label or (
            denominators.get(side, {}).get(unit)
            if side is not None and isinstance(unit, str)
            else None
        )
        if field is None:
            where = side if side is not None else "a side the page does not name"
            notes.append(
                f"{model_id}: {where} priced at {price!r} per {unit!r}"
                + (f" (labelled {label!r})" if label else "")
                + f", a unit {DEFAULT_MAPPING.name} has no field for. That price is not "
                f"published. Add it to the mapping's 'denominators' table to publish it."
            )
            continue

        if field in entry:
            raise ScrapeError(
                f"{model_id}.{field}: two prices map to it. Refusing to guess which "
                f"one is the real figure."
            )
        entry[field] = check_price(f"{PROVIDER_ID}/{model_id}", field, price)

    return entry, notes


def parse_batch_discount(html_text: str, url: str) -> Decimal:
    """The batch discount Mistral states on that page, as a fraction: 0.5 for 50%.

    The page states it in prose, twice, and the two must agree. Reading it rather than
    writing it down is what makes a change to it a change here instead of a silent
    disagreement.

    Raising when it cannot be read is not the same as stopping the run: the caller
    catches this exception, falls back on the rate the published block records, and
    publishes on that with an alert. The three messages below are therefore written to
    be read by a human on their own, as the body of that alert -- each says what the
    page did and what the figure cannot rest on.
    """
    found = {Decimal(m.group(1)) for m in _BATCH_DISCOUNT.finditer(html_text)}
    if not found:
        raise ScrapeError(
            f"{url} no longer states a batch discount in the form '<n>% discount'"
        )
    if len(found) > 1:
        raise ScrapeError(
            f"{url} states more than one batch discount "
            f"({', '.join(f'{d:g}%' for d in sorted(found))}); which applies to which "
            f"unit is stated nowhere"
        )

    percent = found.pop()
    if not 0 < percent < 100:
        raise ScrapeError(
            f"{url} states a batch discount of {percent:g}%, which is not a discount. "
            f"The figure is read as a percentage off, so this is a misread rather than a "
            f"price."
        )
    return percent / 100


def read_batch_discount(fetch: Fetcher, url: str) -> tuple[Decimal | None, str | None]:
    """The discount, and why it could not be read if it could not.

    Two things are kept apart on purpose: a page that cannot be fetched at all
    (ScrapeError from the fetcher) and a page that arrives and does not state the rate
    (ScrapeError from the parser). Both leave the run without a confirmed rate, and both
    are reported the same way, so this returns one reason rather than distinguishing them
    by the type of a re-raised exception.
    """
    try:
        return parse_batch_discount(fetch(url), url), None
    except ScrapeError as exc:
        return None, str(exc)


def published_batch_rate(current_block: JSONDict | None) -> Decimal | None:
    """The rate the published block says its batch figures were derived from.

    Read back out of `batch_derived`, so the fallback is whatever Mistral last said
    rather than a number kept in this repository. Every entry carrying a derived figure
    records the same rate; anything else -- no marked entry, a rate that is not a
    fraction strictly between 0 and 1, or two rates that disagree -- returns None rather
    than a guess. The caller then publishes no batch figure and says so: a missing figure
    is a gap, a wrong one is a wrong bill.
    """
    rates: set[Decimal] = set()
    for entry in (current_block or {}).get("models", {}).values():
        if not isinstance(entry, dict):
            continue
        marker = _PUBLISHED_BATCH_RATE.match(cast(str, entry.get("batch_derived") or ""))
        if marker is None:
            continue
        rate = Decimal(marker.group("percent")) / 100
        if not 0 < rate < 1:
            return None
        rates.add(rate)
    return rates.pop() if len(rates) == 1 else None


def derive_batch(
    model_id: str,
    entry: JSONDict,
    fields: list[str],
    discount: Decimal,
    confirmed: bool = True,
) -> None:
    """Add the discounted figure of every unit the mapping says is batched, in place.

    In place, on an entry that already carries the rates the source states, because the
    two are read side by side: `in_per_mtok` is what Mistral writes and
    `in_per_mtok_batch` is the discount off it, and a consumer that cannot tell them
    apart would apply the wrong one to a batch run.

    Decimal throughout, for the reason the Scaleway scraper gives: a 30% discount on
    0.7 is 0.48999999999999994 as a float multiply, and that noise would publish a
    wrong figure and churn in a diff a human reads for real price movements.

    The marker is written once for the entry rather than per field. It says the same
    thing about all of them, and a consumer that finds one `_batch` figure in an entry
    carrying it knows to treat all of them the same way.

    `confirmed` says whether this run read the rate off the page or fell back on the
    rate the block last recorded. It changes the marker and nothing else -- the figures
    are derived the same way either way -- because the marker is the one place a
    consumer can see which of the two it is looking at.

    Nothing is reported. This runs for every priced model every week, and a note
    repeating a fact nobody can act on is how a channel that has to still work the day
    something real happens gets muted. The marker is the record; a change to the rate
    shows up in the diff as the figures and the marker moving together. An unconfirmed
    run is the exception, and that note is written once by the caller, not per model.
    """
    derived = [field for field in fields if field in entry and f"{field}_batch" not in entry]
    if not derived:
        return

    # Written as a whole number of percent rather than as the fraction it is derived
    # from: "50%", not "50.0%", so that the marker reads the way the page states it.
    percent = (discount * 100).normalize()

    for field in derived:
        discounted = Decimal(repr(entry[field])) * (Decimal(1) - discount)
        entry[f"{field}_batch"] = check_price(
            f"{PROVIDER_ID}/{model_id}", f"{field}_batch", float(discounted)
        )

    if confirmed:
        entry["batch_derived"] = (
            f"{percent:f}% off the stated rate, as Mistral's batch API documentation states"
        )
    else:
        entry["batch_derived"] = (
            f"{percent:f}% off the stated rate, the rate Mistral last stated: this run "
            f"could not confirm it against the batch API page"
        )


def extract_docs_models(
    fetch: Fetcher, mapping: JSONDict, current_block: JSONDict | None = None
) -> tuple[dict[str, JSONDict], list[str]]:
    """Read every model the docs index currently lists, and price it.

    `current_block` is the published block, read when the batch discount cannot be
    read off its page and to avoid repeating an identifier gap already published: it
    holds the rate Mistral last stated, in the `batch_derived` markers, and a figure
    derived on that rate is still worth publishing -- marked, and reported -- where
    publishing nothing is not.
    """
    batch = mapping.get("batch")
    if not isinstance(batch, dict) or not batch.get("source") or not batch.get("fields"):
        raise ScrapeError(
            f"{DEFAULT_MAPPING.name} declares no usable 'batch' block. The batch figures "
            f"published for this provider are derived from the sentence that block names "
            f"the source of; without it there is nothing to derive them from, and "
            f"publishing the model prices alone would drop figures the file already "
            f"carries."
        )
    batch_source = cast(str, batch["source"])
    batch_fields = cast("list[str]", batch["fields"])

    models: dict[str, JSONDict] = {}
    notes: list[str] = []

    # Declared before the discount is read, because the notes below are what turns a
    # page this run could not read into an alert, and they describe the figures the loop
    # is about to derive.
    discount, unreadable = read_batch_discount(fetch, batch_source)
    if unreadable is not None:
        discount = published_batch_rate(current_block)
        if discount is None:
            notes.append(
                f"{UNCONFIRMED_PREFIX}{unreadable}. No published entry records a rate to "
                f"fall back on either, so no batch figure is published on this run."
            )
        else:
            notes.append(
                f"{UNCONFIRMED_PREFIX}{unreadable}. The batch figures are derived on the "
                f"{(discount * 100).normalize():f}% rate Mistral last stated, the "
                f"rate the published "
                f"block records, and every entry carrying one is marked as unconfirmed."
            )

    index = parse_index(fetch(mapping["source"]))
    base = mapping["source"].split("/models", 1)[0]

    for path in sorted(index):
        name, record, api_ids = parse_model_page(fetch(base + path), path)
        model_id = name.lower()

        # Listed but marked retired: treated as not offered, exactly like one that has
        # left the index. The runner keeps it, dated, rather than deleting it.
        if record.get("status") == "retired":
            continue

        # The page streams no price at all for this model -- Shieldstral, at public
        # preview, states an empty `pricing` list. There is nothing to publish and
        # nothing to mark: `unpriced` says "still sold, at a price this file cannot
        # read", which is not what an empty list says. An entry this file already
        # publishes and whose page loses every price is marked absent by the runner,
        # like anything else the source stops offering.
        if not record.get("pricing"):
            continue

        if model_id in models:
            raise ScrapeError(
                f"two docs pages are both called {name!r}. Refusing to guess which one "
                f"carries the real price."
            )

        entry, entry_notes = docs_entry(model_id, record, mapping)
        notes += entry_notes
        if not entry:
            # Published carrying the shared `unpriced` marker rather than dropped.
            # Mistral still lists this model and still calls it paid; dropping it would
            # make "sold, at a price this file cannot read" indistinguishable from
            # "gone". provider_runner stamps the date, keeps any price observed before
            # this happened, and reports the transition once instead of every week.
            unpriced: JSONDict = {"unpriced": "no price on this page could be published at all"}
            entry = unpriced
        elif discount is not None:
            # Only where there is a rate to take a percentage off. A model the page
            # marks free arrives here too and derives nothing, which is the same
            # outcome by the same route: no rate, no figure.
            #
            # `discount` is None only when this run could not read the rate and the
            # block records none to fall back on: no figure that week, rather than one
            # derived from a number nobody can point at.
            derive_batch(model_id, entry, batch_fields, discount, unreadable is None)

        # A model the page marks deprecated is still sold, so it stays published with its
        # prices -- these three fields are the only thing telling a consumer to plan for
        # the withdrawal. Written only where the page states them: a page that deprecates
        # a model without dating it leaves the dates off rather than having one guessed
        # at. Which models are deprecated is the page's own `status`, and only `retired`
        # means gone.
        if record.get("status") == "deprecated":
            entry["deprecated"] = True
            deprecated_since = _stated_day(record, "deprecatedAt", path)
            if deprecated_since is not None:
                entry["deprecated_since"] = deprecated_since
            retires_on = _stated_day(record, "retiredAt", path)
            if retires_on is not None:
                entry["retires_on"] = retires_on

        entry["display_name"] = model_id
        if api_ids:
            entry["api_ids"] = api_ids
        else:
            published = (current_block or {}).get("models", {}).get(model_id)
            retires_on = entry.get("retires_on")
            retirement_passed = (
                isinstance(retires_on, str)
                and retires_on < provider_runner.run_date().isoformat()
            )
            already_reported = published is not None and "api_ids" not in published
            if not already_reported and not retirement_passed:
                notes.append(
                    f"{model_id}: the page states no callable identifier. Its price is "
                    f"published, but a consumer has nothing to pass as the model."
                )
        models[model_id] = entry

    if not models:
        raise ScrapeError(
            "not a single model on the docs site could be published. Either Mistral "
            "restructured it, or the pages are not what they look like. Refusing to "
            "publish an empty block."
        )
    return models, notes


# --------------------------------------------------------------------------------------
# api.mistral.ai/v1/models -- the model list, read only when a key is offered
# --------------------------------------------------------------------------------------


def _api_models_from_body(body: str) -> list[JSONDict]:
    """The entries of the API's model list, out of the body it answered with.

    Each entry has to carry an `id` and a `name`, both non-empty strings: those two are
    the whole of what the union below is built on, so one of them missing is a shape
    change rather than an entry to step over. A body that does not parse, or is not the
    `{"data": [...]}` list this endpoint serves, is the same thing -- one read that
    states nothing usable -- and both raise, so that the caller can fall back on the
    documentation alone and say so, rather than act on half an inventory.
    """
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise ScrapeError(f"{API_MODELS_URL} did not answer with JSON: {exc}") from exc

    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise ScrapeError(
            f"{API_MODELS_URL} did not answer with the {{'data': [...]}} list of models it "
            f"serves. The shape has changed, and nothing is read from it until a human "
            f"has looked."
        )

    models: list[JSONDict] = []
    for item in data:
        model_id = item.get("id") if isinstance(item, dict) else None
        name = item.get("name") if isinstance(item, dict) else None
        if (
            not isinstance(model_id, str)
            or not model_id.strip()
            or not isinstance(name, str)
            or not name.strip()
        ):
            raise ScrapeError(
                f"{API_MODELS_URL} lists a model with no usable 'id' or 'name' ({item!r}). "
                f"The shape has changed, and an entry this file cannot key or label is not "
                f"one to publish."
            )
        models.append(cast(JSONDict, item))
    return models


def _fetch_api_models(api_key: str) -> str:
    """One GET of the model list, with the key in the header and nowhere else.

    urllib directly rather than the shared fetcher, because that one is built to send no
    credentials at all, and that is a property worth keeping for every other source this
    repository reads. The one exception is this endpoint, and it lives here, beside the
    union that needs it.

    Nothing below formats the key into a message: the failures are built from the url and
    the status, so a wrong or expired key is reported as an HTTP status and never as the
    value it was sent as.
    """
    request = urllib.request.Request(
        API_MODELS_URL,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    try:
        with _OPEN(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            if response.status != 200:
                raise ScrapeError(f"{API_MODELS_URL} returned HTTP {response.status}")
            charset = response.headers.get_content_charset() or "utf-8"
            return response.read().decode(charset, errors="replace")
    except urllib.error.HTTPError as exc:
        raise ScrapeError(f"{API_MODELS_URL} returned HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ScrapeError(f"{API_MODELS_URL} could not be fetched: {exc}") from exc


def read_api_models(offline_path: str | None) -> tuple[list[JSONDict] | None, str | None]:
    """The API's model list, and why it could not be read when it could not.

    Three outcomes, and the caller has to tell them apart:

      (None, None)    the source was not asked: MISTRAL_API_KEY is not set, which is the
                      normal key-free run and changes nothing about the block;
      (models, None)  the API answered, and the union acts on the answer;
      (None, reason)  the API was asked and did not answer -- a network error, a non-200,
                      a body that is not the list, or, offline, a payload that cannot be
                      read. It then contributes NOTHING, and the block is exactly what
                      the documentation produced.

    The same shape as `read_batch_discount`, and for the same reason: one of the two is a
    read that failed and one is a read that was never tried, and only the caller can
    decide what each of them means.

    The key is read from the environment and nowhere else -- not from a file, not from an
    argument -- and it is not used for anything else here. Offline it is not even sent
    anywhere: it only decides that the file is read at all, so that a test and a live run
    take the same branch for the same reason.
    """
    api_key = os.environ.get(API_KEY_ENV)
    if not api_key:
        return None, None

    try:
        if offline_path is not None:
            return _api_models_from_body(
                Path(offline_path).read_text(encoding="utf-8", errors="replace")
            ), None
        return _api_models_from_body(_fetch_api_models(api_key)), None
    except ScrapeError as exc:
        return None, str(exc)
    except OSError as exc:
        return None, f"{offline_path} could not be read: {exc}"


def _api_model_groups(api_models: list[JSONDict]) -> list[tuple[str, list[str]]]:
    """The models the API serves, one group each: (the name it states, every id of it).

    The endpoint answers with one entry PER ID, each repeating the model's `name` and
    listing its siblings in `aliases`, so `codestral-2508`, `codestral-latest`,
    `mistral-code-latest` and `mistral-code-fim-latest` arrive as four entries that are
    one model. Only an `id` is a string a caller can pass; `name` is a label, and for
    several models it is the id itself -- which is why reading the answer entry by entry,
    on the name, publishes one model a second time for every label it happens to carry.

    The entries are therefore joined by the strings they state: an entry's `id` and
    everything it lists in `aliases` are one model, and a string two entries state joins
    them. What is published is the ids the answer lists as entries -- an `id`, not an
    alias, which joins a group here but is not a string the endpoint offers as a model of
    its own. The group is named after the first id that opened it, in the endpoint's own
    order, and its ids are listed in the order they arrived, so the same answer is read
    the same way twice running.
    """
    parent: dict[str, str] = {}
    name_of: dict[str, str] = {}
    listed: list[str] = []

    def root(model_id: str) -> str:
        while parent[model_id] != model_id:
            parent[model_id] = parent[parent[model_id]]
            model_id = parent[model_id]
        return model_id

    for model in api_models:
        model_id = cast(str, model["id"])
        if model_id not in parent:
            parent[model_id] = model_id
        name_of[model_id] = cast(str, model["name"]).strip()
        listed.append(model_id)
        for alias in cast("list[str]", model.get("aliases") or []):
            if not isinstance(alias, str) or not alias.strip():
                continue
            parent.setdefault(alias, alias)
            left, right = root(model_id), root(alias)
            if left != right:
                parent[right] = left

    groups: dict[str, list[str]] = {}
    for model_id in dict.fromkeys(listed):
        groups.setdefault(root(model_id), []).append(model_id)

    return [(name_of[ids[0]], ids) for ids in groups.values()]


def union_api_models(
    models: dict[str, JSONDict], api_models: list[JSONDict]
) -> dict[str, JSONDict]:
    """The documentation's entries and the API's model list, unioned: a new dict.

    The documentation still decides every PRICE: nothing here can reach one, and an entry
    this adds carries no figure at all. The API brings the other half of the INVENTORY --
    the ids Mistral actually answers to, which the docs index states for the models it
    lists and cannot state for the ones it has no page for yet.

    The answer is one entry per id, so the ids are first gathered into the models they
    belong to -- an entry's `id` and the ids it lists in `aliases` are one model, which is
    what `_api_model_groups` does. Then, one model at a time:

    * a model some entry already claims -- one of its ids is in that entry's `api_ids` --
      adds the ids of it that nothing states yet: the model is known, so they are more
      strings it can be called as. Appended after the ids the documentation states, which
      keeps that order -- most specific first -- rather than interleaving a ranking
      neither source states;
    * a model nothing claims opens an entry of its own, keyed by its lowercased `name`
      and carrying the `unpriced` marker: sold and callable, with no price, because the
      source the prices come from states none for it. `unpriced` is this file's way of
      saying exactly that, and provider_runner stamps the date, keeps any price observed
      since and reports the transition once. Where that key is already an entry's -- the
      API's own label for a model the documentation keys the same way -- its ids join
      that entry instead of opening a second one beside it.

    Nothing is ever REMOVED here, and that is the point worth stating. The list is what
    one key may call today, and a model can be missing from it for reasons that say
    nothing about whether Mistral still sells it: the id has not been added there yet --
    this source was never read before, so nothing had been -- or this key is not entitled
    to it. Read as a set of ids to compare against, an absence marked an entry gone: GLM
    5.4 was dated as withdrawn the day after it arrived, because its id had not reached a
    list nobody had ever consulted. An absence is not a withdrawal, so an entry leaves the
    block only where the documentation stops offering it, which the docs half decides on
    its own.

    Called only when the API answered. A request that failed does not reach here at all.
    """
    groups = _api_model_groups(api_models)

    owner_of: dict[str, str] = {}
    for key, entry in models.items():
        for api_id in cast("list[str]", entry.get("api_ids") or []):
            owner_of.setdefault(api_id, key)

    merged = {key: dict(entry) for key, entry in models.items()}

    def add_ids(key: str, ids: list[str]) -> None:
        """Append the ids of one model to entry `key`, in the order the API lists them.

        An id another entry already states is left out: the same string in two entries is
        one string too many, and it is already published where it belongs.
        """
        entry = merged[key]
        stated = cast("list[str]", entry.get("api_ids") or [])
        extra = [api_id for api_id in ids if api_id not in stated and api_id not in owner_of]
        if not extra:
            return
        entry["api_ids"] = stated + extra
        for api_id in extra:
            owner_of[api_id] = key

    for name, ids in groups:
        owner = next((owner_of[api_id] for api_id in ids if api_id in owner_of), None)
        if owner is None:
            key = name.lower()
            if key not in merged:
                merged[key] = {"display_name": name, "api_ids": [], "unpriced": _API_ONLY_REASON}
            owner = key
        add_ids(owner, ids)

    return merged


# --------------------------------------------------------------------------------------
# the products -- one hand-held list, published sold-but-unpriced
# --------------------------------------------------------------------------------------


# What the products' `unpriced` marker says, now that no page states their price any
# more. The runner folds it into the transition note it prints once, then drops it:
# what a consumer reads in pricing.json is `unpriced_since`, not why the figure stopped.
_NO_SOURCE_REASON = (
    "Mistral no longer states a price for this product: the page that used to carry "
    "product prices was retired in October 2026, and this provider no longer reads it"
)


def frozen_products(mapping: JSONDict) -> dict[str, JSONDict]:
    """Every product the mapping names, published as sold-but-unpriced, with the reason.

    Nothing is read for these any more. The page that used to price them was retired
    by Mistral in October 2026, no page states a product price, and the mapping's
    `products` list is the inventory now -- the one place a human adds a name. The
    reason is the whole of the marker: the runner copies the prices last actually
    observed from the published entry, stamps the date of the transition, and reports
    it once. What this function may not do is DROP a product instead -- an entry that
    is still sold must never be published as one the source has withdrawn.
    """
    return {
        name: {"kind": "product", "display_name": name, "unpriced": _NO_SOURCE_REASON}
        for name in mapping["products"]
    }


# --------------------------------------------------------------------------------------
# docs.mistral.ai/inference/pricing -- the Voice Agents API
# --------------------------------------------------------------------------------------


# The heading every section of the API pricing page carries, in the streamed tree.
_SECTION_HEADING = re.compile(r'"sectionId":"([a-z0-9-]+)"')

# What the Voice Agents rows' `unpriced` marker says now that the section carrying their
# price is gone. The runner folds it into the transition note it prints once, then
# drops it: what a consumer reads is `unpriced_since`, not why the figure stopped.
#
# On 2026-11-26 that section went. The page now renders its own model-family tables
# ("Generalist models", "Audio models", ...) and states no per-conversation-minute
# figure anywhere; the words "billed per minute of conversation" are gone, and so is
# the `sectionId` the section used to be found by. "Voice agents" survives only as a
# navigation link to /studio/audio/voice-agents. Nothing left on the page says what the
# API costs, and a figure nobody wrote down cannot be published.
_VOICE_NO_SOURCE_REASON = (
    "the Voice Agents section of the API pricing page no longer states a price, and no "
    "other page states one either"
)


def _voice_agents_unpriced(
    spec: JSONDict, url: str, current_block: JSONDict | None = None
) -> tuple[dict[str, JSONDict], list[str]]:
    """The Voice Agents rows the mapping names, published sold-but-unpriced.

    The price cannot be read any more: on 2026-11-26 the section that carried it went,
    and the page states no per-conversation-minute figure anywhere. Guessing one is not
    an option, and neither is dropping an entry Mistral still bills or failing the whole
    run over one unreadable table. So the rows the mapping lists are published the way
    the products are -- still sold, still not free, with no price this file can state --
    and the runner stamps the transition, keeps the last figure observed beside the
    marker, and reports it once. The row names travel in the mapping so that the same
    keys are produced whether the price is read or not. When every row already carries
    `unpriced_since` in `current_block`, the scraper note is not repeated either.
    """
    prefix = cast(str, spec["key_prefix"])
    entries: dict[str, JSONDict] = {
        key: {"kind": "product", "display_name": key, "unpriced": _VOICE_NO_SOURCE_REASON}
        for key in (f"{prefix} ({row.strip().lower()})" for row in cast("list[str]", spec["rows"]))
    }
    published = (current_block or {}).get("models", {})
    already_unpriced = all(
        published.get(key, {}).get("unpriced_since") for key in entries
    )
    if already_unpriced:
        notes = []
    else:
        notes = [
            f"{url}: the {spec['section']!r} section that priced the Voice Agents API is no "
            f"longer on the page, and nothing else states a price for it. Its rows are "
            f"published sold-but-unpriced; put the price back in the mapping's "
            f"`voice_agents` block when a page states it again."
        ]
    return entries, notes


def _section_props(text: str, section_id: str) -> JSONDict | None:
    """The props of the section element `{"id": "<section_id>", ...}`, or None."""
    at = text.find(f'{{"id":"{section_id}",')
    if at < 0:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(text, at)
    except json.JSONDecodeError:
        return None
    return cast(JSONDict, value) if isinstance(value, dict) else None


def _children(node: object) -> Iterator[object]:
    """The elements and text below a node of the streamed tree, in order.

    An element is streamed as `["$", type, key, props]`; its content is
    `props["children"]`, a string, an element, or a list of either.
    """
    if isinstance(node, list):
        if len(node) == 4 and node[0] == "$" and isinstance(node[3], dict):
            yield node
        else:
            for item in node:
                yield from _children(item)
    elif isinstance(node, str):
        yield node


def _content(element: object) -> object:
    """What an element `["$", type, key, props]` holds: `props["children"]`."""
    return cast(JSONDict, cast("list[object]", element)[3]).get("children")


def _text(node: object) -> Iterator[str]:
    """Every string of text below a node, in order."""
    for child in _children(node):
        if isinstance(child, str):
            yield child
        else:
            yield from _text(_content(child))


def _rows(node: object) -> Iterator[tuple[str, str]]:
    """Every two-cell table row below a node: an element whose children are exactly
    two elements, each holding one string."""
    for child in _children(node):
        if isinstance(child, str):
            continue
        inner = _content(child)
        cells = [c for c in _children(inner) if not isinstance(c, str)]
        texts = [_content(c) for c in cells]
        if len(cells) == 2 and all(isinstance(t, str) for t in texts):
            yield cast(str, texts[0]), cast(str, texts[1])
        else:
            yield from _rows(inner)


def voice_agent_entries(
    html_text: str, spec: JSONDict, current_block: JSONDict | None = None
) -> tuple[dict[str, JSONDict], list[str]]:
    """The Voice Agents API's prices, from the API pricing page's "Voice agents" table.

    The section is read strictly where it is still there: it must say what its unit is,
    in the words the mapping states, and every row must price one figure per minute.
    Anything else fails the run rather than publish a rate in a unit that may have
    changed.

    Where the section is gone -- as it was by 2026-11-26 -- the rows the mapping names
    are published sold-but-unpriced instead of failing the run. A price nobody states
    cannot be published either way; failing would take every model price in the block
    down with it, which is the worse trade and the one that already happened once. The
    reading is attempted first, so a price Mistral states in the old shape again is read
    rather than missed.
    """
    section = cast(str, spec["section"])
    url = cast(str, spec["source"])
    text = next((c for c in nextjs_flight.decoded_chunks(html_text) if f'"sectionId":"{section}"' in c), None)
    if text is None:
        return _voice_agents_unpriced(spec, url, current_block)

    notes = [
        f"{url}: a section {other!r} that lists no model and that nothing here reads; "
        f"any price in it is not published"
        for other in dict.fromkeys(_SECTION_HEADING.findall(text))
        if other != section and "slugs" not in (_section_props(text, other) or {})
    ]

    props = _section_props(text, section)
    if props is None:
        raise ScrapeError(f"{url}: the {section!r} section could not be read. The data shape has changed.")
    unit = cast(str, spec["unit"])
    if not any(unit in line for line in _text(props.get("children"))):
        raise ScrapeError(
            f"{url}: the {section!r} section no longer says it is {unit!r}. Its unit may "
            f"have changed; nothing is published from it until a human has looked."
        )

    suffix = cast(str, spec["price_suffix"])
    # The stream escapes a string's leading "$" as "$$".
    price_form = re.compile(r"\$?\$([0-9]+(?:\.[0-9]+)?)" + re.escape(suffix))
    header = tuple(cast("list[str]", spec["header"]))
    field = cast(str, spec["field"])
    entries: dict[str, JSONDict] = {}
    for label, cell in _rows(props.get("children")):
        if (label.strip(), cell.strip()) == header:
            continue
        match = price_form.fullmatch(cell.strip())
        if match is None:
            raise ScrapeError(
                f"{url}: the {section!r} section prices {label!r} at {cell!r}, not a "
                f"price per {suffix!r} this can read."
            )
        key = f"{spec['key_prefix']} ({label.strip().lower()})"
        if key in entries:
            raise ScrapeError(f"{url}: {key!r} is priced twice. Refusing to guess which one is real.")
        entries[key] = {
            "kind": "product",
            "display_name": key,
            field: check_price(f"{PROVIDER_ID}/{key}", field, float(match[1])),
        }
    if not entries:
        raise ScrapeError(f"{url}: the {section!r} section prices nothing. Its layout has changed.")
    return entries, notes


def extract_new_models(
    fetch: Fetcher,
    mapping: JSONDict,
    current_block: JSONDict | None = None,
    api_offline: str | None = None,
) -> tuple[dict[str, JSONDict], list[str]]:
    """The one callback provider_runner needs: the docs site, the Voice Agents prices,
    the frozen products, and the API's model list where one is offered this run.

    `current_block` is handed on to the docs half, which is the only part of the run that
    needs it: it is the published block the batch rate is read back out of when the page
    that states that rate cannot be read.

    The models half is read strictly, exactly as before. The products half reads
    nothing: it republishes every name the mapping's `products` list holds, and the
    runner dates the state, keeps the last prices actually observed beside the marker
    and reports the transition once. The two halves are checked for a key claimed
    twice, because one key cannot be both a model and a product.

    `api_offline` is where the API's own payload is read from instead of the network, and
    is only consulted when the environment says to read the API at all -- see
    `read_api_models`, whose three answers are what make the difference between "the API
    listed something we have not got" and "the API did not answer", and so between the
    ids it confirms and a block left exactly as the documentation states it.
    """
    models, notes = extract_docs_models(fetch, mapping, current_block)

    api_models, api_unreadable = read_api_models(api_offline)
    if api_unreadable is not None:
        # The API was offered and did not answer. Its contribution this run is NOTHING:
        # the union is not reached and the block is the documentation's own. The doubt is
        # reported on its own channel, as the batch rate's is: it is not inventory news,
        # it is a check this run could not make.
        notes.append(
            f"{UNCONFIRMED_PREFIX}{API_KEY_ENV} is set but the API's model list could not be "
            f"read ({api_unreadable}). This run published the inventory the documentation "
            f"states and nothing else: no id was confirmed on the API's account. A "
            f"request that did not answer is not a source that answered nothing."
        )
    elif api_models is not None:
        models = union_api_models(models, api_models)

    spec = cast(JSONDict, mapping["voice_agents"])
    voice, voice_notes = voice_agent_entries(fetch(cast(str, spec["source"])), spec, current_block)
    notes += voice_notes

    products = frozen_products(mapping)

    clash = sorted(set(models) & set(products))
    if clash:
        raise ScrapeError(
            f"{clash} is published both as a model from the docs site and as a product "
            f"from mapping.json's products list. One key cannot be two things; resolve "
            f"it by hand."
        )
    clash = sorted(set(voice) & (set(models) | set(products)))
    if clash:
        raise ScrapeError(
            f"{clash} is published both from the Voice Agents table and as a model or as "
            f"a product from mapping.json's products list. One key cannot be two things; "
            f"resolve it by hand."
        )

    return {**models, **voice, **products}, notes


def split_offline_api(argv: list[str]) -> tuple[list[str], str | None]:
    """Take `--offline-api <file>` out of the command line and return the rest of it.

    Its own little parser, deliberately not a flag on provider_runner's: that one is
    shared by every provider's scraper, and this source is Mistral's alone -- the only
    provider that has been given an optional, key-gated second one. Everything else on
    the command line is handed on untouched for provider_runner to read.

    `allow_abbrev=False` is load-bearing, not tidiness: without it argparse reads the
    shared `--offline` -- the pages' own manifest -- as an abbreviation of this flag and
    swallows its file, which would send an offline run looking for its fixtures in the
    wrong place with nothing to say about why.
    """
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument(
        "--offline-api",
        help="read this local file as the API's model list instead of fetching it (tests)",
    )
    known, rest = parser.parse_known_args(argv)
    return rest, cast("str | None", known.offline_api)


def main(argv: list[str] | None = None) -> int:
    rest, api_offline = split_offline_api(list(sys.argv[1:] if argv is None else argv))

    def extract(
        fetch: Fetcher, mapping: JSONDict, current_block: JSONDict | None
    ) -> tuple[dict[str, JSONDict], list[str]]:
        """`extract_new_models` with this run's API payload bound in.

        provider_runner hands its callback three things and nothing about the command
        line, which is right: which provider reads what is the provider's own business.
        """
        return extract_new_models(fetch, mapping, current_block, api_offline)

    return provider_runner.main(PROVIDER_ID, extract, DEFAULT_MAPPING, DEFAULT_CURRENT, CLI_SUMMARY, rest)


if __name__ == "__main__":
    raise SystemExit(main())
