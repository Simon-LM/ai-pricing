"""Sanity checks applied to every scraped figure before it may be published.

The premise of these checks is that this repository reads a marketing page that
nobody promised to keep stable. A figure that lands far outside a plausible range,
or that jumps by an implausible factor, almost never means "the price moved" -- it
means the page changed shape and the parser latched onto the wrong number. In both
cases the correct answer is to refuse, report, and keep the old file.

pricing.json holds one block per provider, under `providers.<name>`, because the
same model name can mean two different prices at two different providers (a Mistral
model resold on OVH is not the same bill as calling Mistral directly). The units,
bounds and per-model checks in this file are provider-agnostic and shared by every
provider's own scraper; `validate_document` walks every provider block with the
same rules, so a corruption in one provider's block is caught even by a run that
only touched another provider's.

Standard library only. Imported by each provider's scrape.py and exercised
directly by the tests.

Named `pricing_validate`, not `validate`: a package literally called `validate`
ships in Debian/Ubuntu's system Python (`/usr/lib/python3/dist-packages/validate`,
a configobj compatibility shim). `sys.path.insert(0, ...)` in scrape.py makes this
file win at runtime regardless of name, but a static analyzer does not execute that
line, so a same-named local module is silently shadowed by the unrelated system
package during static analysis, and would be shadowed at runtime too in any
invocation that does not happen to run through scrape.py's own sys.path trick.
"""

from __future__ import annotations

import re
from typing import Any, TypeAlias, cast

# A pricing.json-shaped object, or one of its "models" entries. Named for what it is
# rather than left as a bare `dict`, so a type checker can tell an entry apart from,
# say, the mapping's field spec, instead of collapsing everything to Unknown.
JSONDict: TypeAlias = dict[str, Any]

# A price outside this range, in the file's currency unit, is treated as a parsing
# accident rather than a price. Suggested by the specification (section 4.3).
MIN_PLAUSIBLE = 0.001
MAX_PLAUSIBLE = 1000.0

# A figure that moves by more than this factor in either direction is refused for
# the same reason. Mistral has never moved a price this far in one step; a parser
# that reads the wrong column easily does.
MAX_CHANGE_FACTOR = 5.0

# The units a price field may carry. The unit is part of the key name so that a
# consumer cannot silently apply a per-token price to a per-page model, which also
# means an unknown key here is a contract violation, not a new feature.
#
# `in_per_mtok`/`out_per_mtok` are specifically the two sides of a token price. A
# product billed at one flat per-million-token rate with no input/output split gets
# `per_mtok` instead, and one billed per million tokens for a named operation gets
# its own key (`index_per_mtok`, `train_per_mtok`) -- rather than being folded into
# `in_per_mtok`, which would quietly make "input tokens" mean four different things
# depending on the entry.
#
# A `_batch` suffix marks the same unit sold in a deferred, discounted consumption
# mode: `in_per_mtok_batch` is per million input tokens, in batch. It is its own key
# for the reason `per_1k_annotated_pages` is: an entry carries one of each field, and
# the two are genuinely different prices for the same unit, so folding them together
# would leave a consumer applying the realtime rate to a batch run, or the reverse.
# The suffix is written out per unit rather than grouped into a `batch` object so
# that every existing rule -- the unit is part of the key name, one plausible range
# per unit, one change factor per field -- keeps working unchanged.
#
# A source that states a batch rate gets one, read like any other figure. A source
# that states only a rule -- Mistral says "we offer a 50% discount on batch API" and
# states no rate per model -- gets one too, but then the entry says so in
# `batch_derived`, because a consumer must be able to tell a number the provider wrote
# from one this repository worked out. What no source gets is a figure halved on a
# hunch: Scaleway's own catalogue halves 31 of its 32 batch rates and leaves the 32nd
# at 5.50 -> 2.70, so "batch is always half" is false at the one provider that states
# the rates at all.
KNOWN_PRICE_FIELDS = (
    # token prices
    "in_per_mtok",
    "out_per_mtok",
    "per_mtok",
    "cache_read_per_mtok",
    # Writing to a prompt cache, priced apart from reading it back. Anthropic states two
    # rates, by how long the cache is kept: 5 minutes (1.25x the input rate on
    # 2026-11-10) or 1 hour (2x). Two keys, because both are sold for the same model.
    "cache_write_5m_per_mtok",
    "cache_write_1h_per_mtok",
    # OpenAI keeps a written prompt cache 30 minutes or 12 hours, each at its own rate.
    "cache_write_30m_per_mtok",
    "cache_write_12h_per_mtok",
    # Tokens that are not text, priced apart from text by the same model: OpenAI's
    # real-time and audio models bill audio tokens, its image and real-time models
    # image tokens. The plain in/out/cache_read fields stay the text rates.
    "audio_in_per_mtok",
    "audio_out_per_mtok",
    "audio_cache_read_per_mtok",
    "image_in_per_mtok",
    "image_out_per_mtok",
    "image_cache_read_per_mtok",
    # and video tokens, as Google prices them (Gemini Omni's video output, video input).
    "video_in_per_mtok",
    "video_out_per_mtok",
    "video_cache_read_per_mtok",
    # Keeping a context cache, as Google bills it: per million tokens kept, per hour.
    "cache_storage_per_mtok_hour",
    "index_per_mtok",
    "train_per_mtok",
    "per_mchars",
    # token prices, batch
    "in_per_mtok_batch",
    "out_per_mtok_batch",
    "cache_read_per_mtok_batch",
    "cache_write_30m_per_mtok_batch",
    "cache_write_12h_per_mtok_batch",
    "image_in_per_mtok_batch",
    "image_out_per_mtok_batch",
    "image_cache_read_per_mtok_batch",
    "audio_in_per_mtok_batch",
    "audio_out_per_mtok_batch",
    "audio_cache_read_per_mtok_batch",
    "video_in_per_mtok_batch",
    "video_out_per_mtok_batch",
    "video_cache_read_per_mtok_batch",
    "cache_storage_per_mtok_hour_batch",
    # token prices past a long-context threshold: once a request's prompt reaches
    # `long_context_threshold` tokens, every token in it is billed at these rates
    # instead (xAI states both, model by model, from 2026; Eden AI states some too).
    "in_per_mtok_long_context",
    "out_per_mtok_long_context",
    "cache_read_per_mtok_long_context",
    "cache_write_5m_per_mtok_long_context",
    "cache_write_1h_per_mtok_long_context",
    "cache_write_30m_per_mtok_long_context",
    "cache_write_12h_per_mtok_long_context",
    # and in batch: Anthropic states Claude Haiku 5.5's batch rates for prompts over
    # 100,000 tokens as figures of their own.
    "in_per_mtok_batch_long_context",
    "out_per_mtok_batch_long_context",
    "cache_read_per_mtok_batch_long_context",
    "cache_write_30m_per_mtok_batch_long_context",
    "cache_write_12h_per_mtok_batch_long_context",
    # document prices
    "per_1k_pages",
    # Mistral's OCR models bill a second, higher rate for pages it also annotates.
    # Its own key rather than a second per_1k_pages, because an entry has one of each
    # field and the two are genuinely different prices for the same thousand pages.
    "per_1k_annotated_pages",
    "per_1k_chars",
    # document prices, batch
    "per_1k_pages_batch",
    "per_1k_annotated_pages_batch",
    # audio prices
    "per_audio_minute",
    "per_audio_second",
    "per_audio_minute_batch",
    # per-operation prices
    "per_call",
    "per_1k_calls",
    # Perplexity's Monitor API bills each succeeded Search run it makes, and each page
    # URL the Context API fetches. Its own fields rather than per_1k_calls: a run is not
    # a call, and a fetched URL is not a page read out of a document.
    "per_1k_runs",
    "per_1k_urls",
    # Perplexity bills its sandbox per container session, a 20-minute billing window.
    "per_session",
    # xAI bills its X search by what a call brings back, not by the call: so many
    # dollars per thousand posts, and another rate per thousand user profiles.
    "per_1k_posts",
    "per_1k_profiles",
    "per_1k_images",
    "per_image",
    # Google's Gemini 2.5 Flash Image is also sold in batch, per image.
    "per_image_batch",
    # Google's Lyria music models, per song generated.
    "per_song",
    # xAI's image and video models bill what they are given as well as what they
    # make: so much per image sent in, and per second of video sent in.
    "per_input_image",
    "per_video_second",
    "per_input_video_second",
    # A voice agent, billed for as long as the conversation lasts: Mistral's Voice
    # Agents API, xAI's real-time voice models and Google's Gemini Live duplex, all
    # per minute. Not per_audio_minute, which is audio sent in to be transcribed: a
    # minute of conversation covers listening, thinking and answering. Google sells
    # three states of that same minute apart -- audio alone, audio carrying video at
    # 1 FPS, and a session standing by -- and the qualifier says which one a figure
    # buys. All three end in the unit, `_minute`, as every key here does.
    "per_conversation_minute",
    "per_video_conversation_minute",
    "per_standby_conversation_minute",
    # xAI's real-time voice models also bill each text input sent into a conversation.
    "per_text_input",
    # Anthropic's code execution tool, billed for the time its container runs, and
    # Claude Managed Agents, billed for the time a session runs.
    "per_container_hour",
    "per_session_hour",
    # Storage, per gigabyte and per day: OpenAI's file search and ChatKit uploads.
    "per_gb_day",
    # subscription prices
    "per_model_month",
)

# "Plausible" is a statement about a unit, not about a number. One minute of audio
# costs three thousandths of a dollar, so the range that catches a misparse for
# per_audio_minute is not the range that catches one for per_1k_pages. Keeping a
# single global floor of 0.001 would leave audio prices barely a factor of 3 above
# it, and would refuse an ordinary price cut as though the page had broken.
#
# Only floors are relaxed here. The ceiling stays where the specification put it:
# raising it would let a real misparse through, which is the failure that matters.
#
# A batch key is a different key, so it needs its own entry: the floor it would
# otherwise inherit is a per-million-token one, which is far above a discounted audio
# rate -- Scaleway's whisper-large-v3 batch rate is 0.0015 per minute, which the
# default floor would pass by a factor of 1.5 and then refuse the next ordinary cut.
PRICE_BOUNDS = {
    "per_audio_minute": (0.0001, MAX_PLAUSIBLE),
    "per_audio_minute_batch": (0.0001, MAX_PLAUSIBLE),
    # A second is roughly 1/60th of a minute, so its floor is lower again: OVH's
    # whisper-large-v3-turbo prices at ~0.0000128 per second, which the
    # per_audio_minute floor above would already reject outright.
    "per_audio_second": (0.000001, MAX_PLAUSIBLE),
    # Fractions of a cent each: xAI's grok-imagine-image takes $0.002 per input image,
    # its real-time voice $0.004 per text input. The default floor of 0.001 would leave
    # them less than the change factor above it, and refuse an ordinary price cut.
    "per_input_image": (0.0001, MAX_PLAUSIBLE),
    "per_text_input": (0.0001, MAX_PLAUSIBLE),
}

# What an entry under `models` actually is. "model" is the default and is left
# unwritten in the file; "product" is a billable thing that is not a model and has no
# API model id (Mistral's web search, code execution, image generation and the like).
KNOWN_KINDS = ("model", "product")

# Everything an entry may carry that is not a price. Named rather than written inline
# at the check below, because the published JSON Schema is generated from these
# constants: a second copy of this list is a second definition of the contract, and
# the two would eventually disagree about which is true.
NON_PRICE_ENTRY_FIELDS = (
    "display_name",
    "free",
    "kind",
    "absent_since",
    "unpriced_since",
    "disputed_since",
    "deprecated",
    "deprecated_since",
    "retires_on",
    "api_ids",
    "batch_derived",
    "coming_soon",
    "long_context_threshold",
    "long_context_entire_request",
)

# The prices that apply past the threshold. A `_long_context` price means nothing
# without the size it starts at, and a threshold means nothing without a price for
# past it, so each requires the other.
LONG_CONTEXT_FIELDS = tuple(f for f in KNOWN_PRICE_FIELDS if f.endswith("_long_context"))

# An entry whose source no longer offers it is NOT deleted on the spot. It keeps the
# last prices that were actually observed, frozen, and gains `absent_since` -- the day
# the source was first seen without it. Deleting immediately would be the automatic
# behaviour, and it is the wrong one: a consumer that still references the model would
# lose its price with no warning and no way to look up what it used to be, and a
# price series would develop a hole exactly where a comparison is most interesting.
#
# The entry is dropped once it has been absent for this long. A year rather than a
# few months on purpose: the projects reading this file are not all actively
# maintained, and one that quietly still names a withdrawn model should have a stale
# figure and an `absent_since` date to notice, for a good while, rather than a
# KeyError.
#
# A price carrying `absent_since` is a LAST KNOWN price, not a current one. Consumers
# must treat the two differently; that is the entire point of the field.
ABSENT_RETENTION_DAYS = 365

SCHEMA_VERSION = 2

_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


class ValidationError(Exception):
    """A scraped value may not be published. Always fatal: never downgraded to a warning."""


def check_price(model_id: str, field: str, value: object) -> float:
    """Return `value` as a float, or raise if it cannot be a real price."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(
            f"{model_id}.{field}: expected a number, got {type(value).__name__} ({value!r})"
        )
    value = float(value)
    if value != value or value in (float("inf"), float("-inf")):
        raise ValidationError(f"{model_id}.{field}: not a finite number ({value!r})")

    low, high = PRICE_BOUNDS.get(field, (MIN_PLAUSIBLE, MAX_PLAUSIBLE))
    if not (low <= value <= high):
        raise ValidationError(
            f"{model_id}.{field}: {value} is outside the plausible range "
            f"[{low}, {high}] for this unit. This normally means the page changed "
            f"shape and the wrong number was read, not that the price moved."
        )
    return value


def check_change(model_id: str, field: str, old: float, new: float) -> None:
    """Raise if a figure moved further than a real price plausibly moves."""
    if old <= 0 or new <= 0:
        raise ValidationError(f"{model_id}.{field}: non-positive price ({old} -> {new})")
    factor = new / old if new > old else old / new
    if factor > MAX_CHANGE_FACTOR:
        raise ValidationError(
            f"{model_id}.{field}: {old} -> {new} is a factor of {factor:.1f}, over the "
            f"limit of {MAX_CHANGE_FACTOR}. Refusing to publish. If this change is real, "
            f"edit pricing.json by hand -- a jump this large is not published unreviewed."
        )


def validate_document(doc: Any) -> None:
    """Check a complete pricing.json-shaped document, independently of any scrape.

    `doc` is `Any`, not `JSONDict`, on purpose: this is the function that establishes
    the shape is a dict at all. It is normally handed the direct result of
    `json.loads()` on a file this repository does not fully trust even when it wrote
    it -- a corrupted commit, a bad hand-edit -- so the isinstance check below is
    load-bearing, not decoration.

    Every provider block is checked, not just the one a caller happens to be
    updating: a scrape that only touches `providers.mistral` still writes out the
    full document, and a corruption sitting untouched in `providers.ovh` must fail
    the same way a fresh one would, rather than ride along because nobody looked.
    """
    if not isinstance(doc, dict):
        raise ValidationError(f"document must be an object, got {type(doc).__name__}")
    doc = cast(JSONDict, doc)

    if doc.get("schema_version") != SCHEMA_VERSION:
        raise ValidationError(
            f"schema_version must be {SCHEMA_VERSION}, got {doc.get('schema_version')!r}"
        )

    providers = doc.get("providers")
    if not isinstance(providers, dict) or not providers:
        raise ValidationError("providers must be a non-empty object")
    providers = cast("dict[str, Any]", providers)

    for provider_id, block in providers.items():
        if not isinstance(block, dict):
            raise ValidationError(f"providers.{provider_id}: entry must be an object")
        _validate_provider_block(provider_id, cast(JSONDict, block))


def _validate_provider_block(provider_id: str, block: JSONDict) -> None:
    """Check one `providers.<id>` block: its own metadata, then its own models.

    A provider's `checked_utc`/`updated`/`source`/`currency` are its own, not the
    file's: providers scrape on different schedules, from different pages, and
    sometimes in different currencies, so there is deliberately no file-wide
    equivalent of these four fields to fall back to.
    """
    for field in ("checked_utc", "updated", "source", "currency"):
        if not isinstance(block.get(field), str) or not block[field]:
            raise ValidationError(f"providers.{provider_id}: missing or empty required field: {field}")

    if not _ISO_UTC.match(block["checked_utc"]):
        raise ValidationError(
            f"providers.{provider_id}: checked_utc must be YYYY-MM-DDTHH:MM:SSZ, "
            f"got {block['checked_utc']!r}"
        )
    if not _ISO_DAY.match(block["updated"]):
        raise ValidationError(
            f"providers.{provider_id}: updated must be YYYY-MM-DD, got {block['updated']!r}"
        )

    # Optional, and only meaningful for a provider whose block is built from more than
    # one page. `source` stays the single required one, so a consumer that reads it and
    # nothing else is unaffected; `sources` is the honest full list for the reader who
    # clicks through to check a figure and would otherwise land on a page that does not
    # carry it. It must contain `source` rather than replace it, so the two cannot
    # disagree about where these numbers came from.
    if "sources" in block:
        sources = block["sources"]
        if not isinstance(sources, list) or not sources:
            raise ValidationError(
                f"providers.{provider_id}: sources must be a non-empty list of urls"
            )
        for url in cast("list[Any]", sources):
            if not isinstance(url, str) or not url:
                raise ValidationError(
                    f"providers.{provider_id}: every entry in sources must be a non-empty string"
                )
        if block["source"] not in sources:
            raise ValidationError(
                f"providers.{provider_id}: sources does not list source "
                f"({block['source']!r}). One of the two is wrong about where this "
                f"block's figures came from."
            )

    models = block.get("models")
    if not isinstance(models, dict) or not models:
        raise ValidationError(f"providers.{provider_id}: models must be a non-empty object")
    models = cast("dict[str, Any]", models)

    for model_id, entry in models.items():
        full_id = f"{provider_id}/{model_id}"
        if not isinstance(entry, dict):
            raise ValidationError(f"{full_id}: entry must be an object")
        entry = cast(JSONDict, entry)

        prices = [k for k in entry if k in KNOWN_PRICE_FIELDS]
        free = entry.get("free")

        # A model that a provider deliberately gives away is published as
        # `"free": true` with no price field at all, never as a price of 0. The two
        # are not the same statement: 0 is also exactly what a broken parser reads
        # off a page whose layout moved, and check_price's floor exists to catch
        # precisely that. Keeping "free" out of the number space means the floor
        # never has to be relaxed to accommodate it.
        if "free" in entry and free is not True:
            raise ValidationError(
                f"{full_id}: 'free' may only be the literal true. A model that is not "
                f"free omits the field; false, 0 and null are all ways of writing "
                f"something this field cannot mean."
            )
        if free is True and prices:
            raise ValidationError(
                f"{full_id}: marked free but also carries price field(s) {prices}. "
                f"One of the two is wrong and nothing here can tell which."
            )
        if free is True and "unpriced_since" in entry:
            raise ValidationError(
                f"{full_id}: marked free and also unpriced_since. The source cannot both "
                f"be giving this away and be declining to say what it costs."
            )
        if free is not True and not prices and "unpriced_since" not in entry:
            raise ValidationError(
                f'{full_id}: no price field and not marked free. Expected one of '
                f'{list(KNOWN_PRICE_FIELDS)}, "free": true, or "unpriced_since".'
            )

        # Mistral's pricing page bills models and non-model products side by side --
        # web search, code execution and image generation are priced per call, not per
        # token, and have no API model id at all. They are published here because a
        # consumer estimating a bill needs them, but a consumer iterating "models"
        # must be able to tell them apart from something it can actually call as a
        # model. Absent means "model": the common case stays unannotated.
        kind = entry.get("kind")
        if kind is not None and kind not in KNOWN_KINDS:
            raise ValidationError(
                f"{full_id}: kind must be one of {list(KNOWN_KINDS)}, got {kind!r}"
            )

        # The strings a caller passes as the model, when the source states them. Most
        # specific first, as the source orders them: the versioned id, then any shorter
        # aliases, then usually a `-latest` one whose meaning moves without warning.
        #
        # This is a MODEL IDENTIFIER, not a URL. It goes in the request body; the
        # endpoint a consumer posts to is the provider's, and this file does not
        # publish endpoints.
        if "api_ids" in entry:
            api_ids = entry["api_ids"]
            if (
                not isinstance(api_ids, list)
                or not api_ids
                or not all(isinstance(i, str) and i for i in api_ids)
            ):
                raise ValidationError(
                    f"{full_id}: api_ids must be a non-empty list of non-empty strings, "
                    f"got {api_ids!r}. An entry with nothing to call omits the field."
                )
            if len(set(api_ids)) != len(api_ids):
                raise ValidationError(f"{full_id}: api_ids repeats an identifier: {api_ids!r}")

        # A model a provider has marked deprecated is still sold, so it is still
        # published with its prices -- unlike a free model, which replaces them. The
        # field is the source's own statement that a withdrawal is planned, and it is
        # kept to the literal true for the reason `free` is: absent means "not
        # deprecated", and false, 0 and null are ways of writing something it cannot
        # mean. The dates beside it are optional and only where the source states them.
        if "deprecated" in entry and entry["deprecated"] is not True:
            raise ValidationError(
                f"{full_id}: 'deprecated' may only be the literal true. An entry that is "
                f"not deprecated omits the field; false, 0 and null are all ways of "
                f"writing something this field cannot mean."
            )

        # absent_since is set on the day the source was first seen without this entry,
        # and cleared the day it comes back. unpriced_since is set on the day the source
        # was first seen offering it WITHOUT a usable price, and cleared the day it
        # quotes one. Both change what every price beside them means -- last known
        # rather than current -- so both formats are pinned as tightly as `updated` is,
        # and a value that is not a plain day is refused rather than published as
        # something a consumer would have to guess at.
        #
        # They say different things and a consumer must not merge them:
        #
        #   absent_since    the source no longer offers this at all
        #   unpriced_since  the source still offers it, still says it is not free, and
        #                   states no price this file can publish. It may carry the last
        #                   prices observed before that happened, or no price at all if
        #                   it was never quoted one.
        #   disputed_since  the source lists this model more than once, with different
        #                   prices. The prices beside it are the last ones published
        #                   before that; a human picks the real entry in the provider's
        #                   mapping, and the marker goes the day that choice applies.
        #
        # deprecated_since and retires_on say the opposite of a marker: the source still
        # offers this, still prices it, and has announced that it will stop. A consumer
        # planning a migration reads them, and the prices beside them are current ones.
        for field in (
            "absent_since",
            "unpriced_since",
            "disputed_since",
            "deprecated_since",
            "retires_on",
        ):
            if field not in entry:
                continue
            day = entry[field]
            if not isinstance(day, str) or not _ISO_DAY.match(day):
                raise ValidationError(
                    f"{full_id}: {field} must be a plain day, YYYY-MM-DD, got {day!r}. "
                    f"An entry it does not apply to omits the field; null and false are "
                    f"ways of writing something it cannot mean."
                )

        unknown = [
            k
            for k in entry
            if k not in KNOWN_PRICE_FIELDS and k not in NON_PRICE_ENTRY_FIELDS
        ]
        if unknown:
            raise ValidationError(f"{full_id}: unknown field(s) {unknown}")

        # A `_batch` figure is normally one the source states, read like any other. When
        # it is not -- when the source states the discount as a sentence rather than a
        # figure per model -- the entry says so, and names the rule it was worked out
        # from. Absent means every `_batch` field beside it was read as stated, which is
        # the common case and stays unannotated. A consumer must be able to tell a number
        # a provider wrote from one this repository derived; the two are not the same
        # kind of claim and must never be silently interchangeable.
        if "batch_derived" in entry:
            derived = entry["batch_derived"]
            if not isinstance(derived, str) or not derived.strip():
                raise ValidationError(
                    f"{full_id}: batch_derived must be a non-empty string naming the rule "
                    f"and the rate, got {derived!r}. An entry whose batch figures were read "
                    f"as stated omits the field; true and null are ways of writing "
                    f"something it cannot mean."
                )
            if not [k for k in prices if k.endswith("_batch")]:
                raise ValidationError(
                    f"{full_id}: batch_derived is set but no '_batch' price field is. The "
                    f"marker explains a derived figure, and there is none here to explain."
                )

        # A provider can state a price before it charges it: Google writes the Live
        # duplex "standby" rate at $0.02 a minute and says "coming soon" beside it,
        # while an open session still bills at the full rate. The figure is published
        # because the source states it -- dropping it would leave a hole a consumer
        # cannot see -- and `coming_soon` names it so that nobody bills it yet. Named
        # by field rather than flagged with a bare true: an entry holds several prices
        # and a boolean would leave the consumer guessing which one is not in service,
        # and a marker with no price beside it would explain nothing.
        if "coming_soon" in entry:
            announced = entry["coming_soon"]
            if (
                not isinstance(announced, list)
                or not announced
                or not all(isinstance(f, str) and f for f in announced)
            ):
                raise ValidationError(
                    f"{full_id}: coming_soon must be a non-empty list of price field "
                    f"names, got {announced!r}. An entry whose prices are all in service "
                    f"omits the field."
                )
            if len(set(announced)) != len(announced):
                raise ValidationError(
                    f"{full_id}: coming_soon names a field twice: {announced!r}"
                )
            for field in announced:
                if field not in KNOWN_PRICE_FIELDS:
                    raise ValidationError(
                        f"{full_id}: coming_soon names {field!r}, which is not a price "
                        f"field of this format."
                    )
                if field not in prices:
                    raise ValidationError(
                        f"{full_id}: coming_soon names {field!r}, but the entry carries no "
                        f"such price. The marker explains a price beside it, and there is "
                        f"none here to explain."
                    )

        long_prices = [k for k in prices if k in LONG_CONTEXT_FIELDS]
        if "long_context_threshold" in entry:
            threshold = entry["long_context_threshold"]
            if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 1:
                raise ValidationError(
                    f"{full_id}: long_context_threshold must be a positive whole number of "
                    f"prompt tokens, got {threshold!r}."
                )
            if not long_prices:
                raise ValidationError(
                    f"{full_id}: long_context_threshold is set but no '_long_context' price "
                    f"is. A threshold with nothing billed past it says nothing."
                )
        elif long_prices:
            raise ValidationError(
                f"{full_id}: {long_prices} need long_context_threshold. A long-context price "
                f"without the prompt size it starts at cannot be applied to any request."
            )

        if "price" in entry:
            raise ValidationError(
                f"{full_id}: generic 'price' field is forbidden -- the unit must be in the key name"
            )

        if not isinstance(entry.get("display_name"), str) or not entry["display_name"]:
            raise ValidationError(f"{full_id}: missing or empty display_name")

        for field in prices:
            check_price(full_id, field, entry[field])


def diff_models(old_models: dict[str, JSONDict], new_models: dict[str, JSONDict]) -> list[str]:
    """Return a human-readable list of the differences between two `models` blocks.

    Empty list means the figures are identical and only `checked_utc` needs committing.
    """
    lines: list[str] = []

    for model_id in sorted(set(old_models) | set(new_models)):
        old = old_models.get(model_id)
        new = new_models.get(model_id)

        if old is None:
            lines.append(f"+ {model_id}: added ({_render(new)})")
            continue
        if new is None:
            lines.append(f"- {model_id}: removed (was {_render(old)})")
            continue

        for field in sorted(set(old) | set(new)):
            before, after = old.get(field), new.get(field)
            if before != after:
                lines.append(f"~ {model_id}.{field}: {before!r} -> {after!r}")

    return lines


def _render(entry: JSONDict | None) -> str:
    # entry is only ever None here if a model_id from the union of both key sets
    # somehow belongs to neither dict, which cannot happen; None is accepted so the
    # type checker does not have to take that on faith.
    if entry is None:
        return "(missing)"
    if entry.get("free") is True:
        return "free"
    prices = ", ".join(f"{k}={v}" for k, v in sorted(entry.items()) if k in KNOWN_PRICE_FIELDS)
    # An entry the source offers without stating a price has nothing in the number
    # space, and "added ()" in a commit message reads as a bug rather than as the
    # statement it is.
    if "unpriced_since" in entry:
        return f"unpriced{f'; last known {prices}' if prices else ''}"
    return prices
