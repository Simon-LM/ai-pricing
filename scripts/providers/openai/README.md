# OpenAI

`scrape.py` reads OpenAI's public pricing page every day (05:30 UTC,
`.github/workflows/refresh-openai.yml`) and works out what `providers.openai` should say.
No API key: the page is public.

## The source: the page's Markdown

OpenAI serves every docs page as Markdown too, at the page's address plus `.md`:
<https://developers.openai.com/api/docs/pricing.md>. It holds every tab of the rendered
page at once, as plain Markdown tables, with each model under the id the API takes. That
is what is read. (`openai.com/api/pricing` refuses automated readers; the docs page does
not.)

OpenAI publishes no price API to read instead, checked on 2026-11-18: `api.openai.com/v1/models`
answers 401 without a key, this scraper is never given one, and that list states no price
anyway. The page's Markdown is the one machine-readable form OpenAI serves, the choice
[docs/contributing.md](../../../docs/contributing.md) makes after a JSON API.

The page is a run of sections, each with one table per speed. A table belongs to the
last section and the last speed written above it, and is recognised by both and by its
header row, word for word, as `mapping.json`'s `tables` states them:

| section | speeds | header | published as |
| --- | --- | --- | --- |
| Flagship models | all five | Model, then input, output, cached input, 30m write, 12h write, for short and long context | `in_per_mtok`, `out_per_mtok`, `cache_read_per_mtok`, `cache_write_30m_per_mtok`, `cache_write_12h_per_mtok`, and their `_long_context` twins |
| Flagship models | all five | Model, Input, Output, Cached input | the same three fields |
| Images | Standard, Batch | Model, Modality, Input, Output, Cached input | text tokens in the plain fields, image tokens in `image_in_per_mtok`, `image_out_per_mtok`, `image_cache_read_per_mtok` |
| Realtime & Audio | Standard | the same | text, `audio_*` and `image_*` fields; `tts-1` and `tts-1-hd` in `per_mchars` |
| GPT-Live | Standard | Model, Price per minute | `per_conversation_minute` |
| Transcription | Standard | Model, Use case, Input, Output, Estimated cost | see below |
| Speech and transcription | Standard | Model, Use case, Audio input, Text input, Text output, Estimated cost | `audio_in_per_mtok`, `in_per_mtok`, `out_per_mtok`; see below |
| Speech and transcription | Standard | Model, Modality, Input, Output, Estimated cost | text and `audio_*` token rates; the estimate is not published |
| Audio understanding | Standard | Model, Modality, Input, Cached input | `audio_in_per_mtok`, `audio_cache_read_per_mtok` |
| Specialized models | Standard, Fast | Category, Model, prices | the same fields as the flagship models |
| Tools | — | Tool, Details, Pricing | per row, see below |

A table the page has and the mapping does not name is reported in the run's notes, and
its prices are not published: a unit is read from a header, and a new header is not a
unit this can trust. A table the mapping requires (`required_tables`) that the page
lacks fails the run, and so does a cell that is not a price (`$N`) or a dash.

A tab is headed by a bare line and by a `### <speed> pricing data` heading
(`Standard`, `### Standard pricing data`); until 2026-11-18 the Flex tab was headed
`#### Flex` instead, and both forms are listed in `speeds`. That heading names no price,
so a heading of that form the mapping does not name fails the run rather than leaving
the table below it read as the speed written above it: that is how the Flex tables were
read as Batch on 2026-11-18, which are the same prices, so nothing failed.

## The speeds

OpenAI sells most models at several speeds, each at its own price:

| speed | published as |
| --- | --- |
| Standard | the model's entry, `gpt-6-sol` |
| Batch | the same entry, in the `_batch` fields: `in_per_mtok_batch`, `cache_write_30m_per_mtok_batch_long_context`... |
| Flex, Fast, Ultrafast | an entry of its own, `gpt-6-sol (flex)`, `gpt-6-sol (fast)`, `gpt-6.1-sol (ultrafast)`, whose `api_ids` is the model's id |

Flex, Fast and Ultrafast are the same model, asked for with a setting of the request,
not another model: hence their own entry, as Anthropic's fast mode has. The page says
Fast was called Priority processing until 2026-07-30.

Ultrafast is the one speed the page states twice. Since 2026-11-18 the GPT-6.2 models
carry a promotion table, `### Ultrafast promotion pricing data`, and a list table,
`### Ultrafast list pricing data`, the prose above them saying which is in force: "For
GPT-6.2 Astra and GPT-6.2 Sol, Ultrafast costs 3 times the Standard rate through
February 28, 2027, and 6 times the Standard rate starting March 1, 2027 (Pacific
time)." The promotion table is read, as Ultrafast; the list table is named in
`tables_not_read` and not read, its prices being those of 2027-03-01. Read, both would
fail the run, both stating `gpt-6.2-astra.in_per_mtok`.

## Long context

The flagship tables price each model twice, "Use **Short** for up to 272,000 input
tokens. Above that, use **Long** where available." The second set is published in the
`_long_context` fields, with `long_context_threshold` 272001: a prompt of 272,000 tokens
is still billed at the short context rates. K is read as 1,000, in the model names that
state a size that way ("gpt-5.5 (<272K context length)") as on Perplexity's pages for
the same OpenAI models. The threshold is read from that sentence on every run, which
states the size in full since 2026-12-16 and as "≤272K" before that, in the same number
of tokens either way. A model name that carries its own must agree with it, and the note
is not part of the id.

The page also states a rule about the whole request. Until 2026-12-18 it named one model
per sentence -- "For GPT‑6.3 Astra, Long rates apply to the entire request." -- and the
marker was published on the entry that sentence names, and nowhere else, the id being read
from the sentence's own link. Since 2026-12-18 the page states it for every model at once
("Above 272,000 input tokens, Long rates apply to all input and output tokens in that
request."), and the marker is then written on every entry that carries long context
prices. An entry without long context prices never carries it: absent means the source
says nothing about that entry, not that it says the opposite.

The specialized models state long context the same way since 2026-11-18: a legal model
has a `(short context)` row and a `(long context)` row, which become one entry, and the
threshold of the page's note is published with it. A `(long context)` row with no note
on the page fails the run, as the flagship tables' long context prices do.

## Tokens that are not text

A model that takes or makes audio or images bills those tokens at their own rates. The
page states them row by row, a modality per row; the entry carries them all, so that one
entry prices a call:

```json
"gpt-realtime-2": {
  "in_per_mtok": 4.0, "out_per_mtok": 24.0, "cache_read_per_mtok": 0.4,
  "audio_in_per_mtok": 32.0, "audio_out_per_mtok": 64.0, "audio_cache_read_per_mtok": 0.4,
  "image_in_per_mtok": 5.0, "image_cache_read_per_mtok": 0.5
}
```

## Transcription

A model priced in tokens publishes its token prices. The current Speech and transcription
table names Audio input, Text input and Text output separately: they become
`audio_in_per_mtok`, `in_per_mtok` and `out_per_mtok`. Its Estimated cost column is, in
the page's own words, an estimate, and is not published when token prices exist. The older
Transcription table's single Input column publishes as `in_per_mtok`. A model priced only
per minute (Whisper, `gpt-transcribe`, the live transcription and translation models)
publishes that, in `per_audio_minute`. The page names Whisper "Whisper", not by an id: it
is keyed `whisper`.

The Speech and transcription Modality table publishes text and audio token rates in the
same fields. Its Estimated cost column is validated as a dash or a per-minute estimate,
and is never published. The Audio understanding table publishes Audio input and Cached
input as `audio_in_per_mtok` and `audio_cache_read_per_mtok`.

## The tools

| key | price on 2026-11-18 | field |
| --- | --- | --- |
| `web_search` | $10 per 1,000 calls | `per_1k_calls` |
| `web_search_preview (reasoning models)` | $10 per 1,000 calls | `per_1k_calls` |
| `web_search_preview (other models)` | $25 per 1,000 calls | `per_1k_calls` |
| `containers (1 GB)` ... `containers (64 GB)` | $0.03, $0.12, $0.48, $1.92 per 20-minute session | `per_session` |
| `file_search` | $2.50 per 1,000 calls | `per_1k_calls` |
| `file_search (storage)` | $0.10 per GB per day | `per_gb_day` |
| `chatkit (storage)` | $0.10 per GB per day | `per_gb_day` |

Each row is named in `mapping.json`'s `tools` with the pattern its price must match. A
row named there that the table lacks, or prices another way, fails the run; a row not
named there is reported and not read. The search content tokens the web search tools add
are billed at the model's rates (free with the preview tool on non-reasoning models).

`Video understanding / Frames and audio` is a declaration, not a priced product entry.
When present, the mapping validates the exact sentence `Model input rates No additional fee per call`.
No price is added: the model input rates are already published, and the page states no
additional fee per call.

## What is not published, and why

- **Regional processing and FedRAMP endpoints**, charged a 10% uplift for models released
  on or after 2026-03-05. A multiplier, not a price; every figure above is the global
  one.
- **The free storage**: file search and ChatKit storage give the first GB free (ChatKit's,
  per account per month). Only the price past it is published.
- **Containers are billed by the minute**, with a 5-minute minimum per session: the page
  states the price per 20-minute session, and that is what is published.
- **Promotional prices** are published as the page states them, with no end date in the
  file: GPT-5.6 Sol's until 2026-11-30, GPT-6 Astra for Law's, GPT-6.2 Astra for Law's
  and GPT-6 Rosalind's at least through 2026-12-31. The run publishes the new price the
  week the page changes it.
- **Ultrafast's list prices**, which take effect on 2027-03-01: their table is named in
  `tables_not_read`. See the speeds above.
- **The cost of a generated image.** The page sends to a calculator in the image
  generation guide; the token prices it builds on are published.
- **The models sold only to approved organisations**: the Specialized models whose
  category says "Trusted Access" (on 2026-11-18, Daybreak's cybersecurity models and
  Rosalind's life sciences models). Read from that category, as `restricted_marker`
  names it, not from a list of models.
- **Fine-tuning**, which the page says is closed to new users: its section is not read.
- **The cloud platforms** (Amazon Bedrock, Microsoft Azure), which bill OpenAI's models
  through their own pages.

## Checked on 2026-11-18

Against the page, by a human: the flagship tables at every speed, the image, realtime,
speech and transcription tables, the specialized models, the tools. The tests check every
row of the flagship models' plain Standard table against what is published.

That capture is the one that added the GPT-6.2 family (Standard, Batch, Flex where the
page states it, Fast, Ultrafast), the GPT-6.2 image models, and the legal models' short
and long context rows, and that headed the Flex tab `### Flex pricing data`: the
`gpt-6.2-*` figures, the Flex entries and the legal rows in `test_openai.py` were read
off it, and the fixture is a copy of it, byte for byte.
