# How it works

How `pricing.json` is kept current: where each price is read, what a daily run does,
when it refuses to publish, and how it tells a human.

## One block, one reader, per provider

Each provider has, and keeps to itself:

- a scraper, `scripts/providers/<key>/scrape.py`, which reads only that provider's
  public pages or API and works out only `providers.<key>`;
- a mapping, `scripts/providers/<key>/mapping.json`, written by a human: how the
  source states its units, its tables, its sentences, translated into this file's
  fields. **It holds no list of models**: the source says which models exist, every day;
- a workflow, `.github/workflows/refresh-<key>.yml`, which runs that scraper every day
  (Hugging Face's runs on demand only since 2026-11-25);
- its own `checked_utc`, `updated`, `source` and `currency` in the file.

What all of them share is written once, in
[`scripts/provider_runner.py`](../scripts/provider_runner.py): reading the published
file, comparing, keeping withdrawn entries, writing the candidates. A scraper supplies
only how to read its source. A run only ever rewrites its own block; every other block
is carried through byte for byte, in the same order, so a diff shows only what moved.

The daily steps shared by these workflows live in
[`.github/actions/refresh-provider/action.yml`](../.github/actions/refresh-provider/action.yml),
a composite action. Each `refresh-<key>.yml` keeps its own name, schedule, permissions,
concurrency group and provider inputs -- scraper, test module, labels and source
labels/URLs -- then calls that action. Provider exceptions stay in inputs instead of
being duplicated as step code. Mistral alone passes its optional API key and enables
the `unconfirmed` report; Hugging Face remains manual and outside this migration.
A dry-run reads, tests and reports, but skips commits, pushes, issues and comments,
including on failure paths.

No scraper is given an API key **to read a price**. Every source a price comes from is
public:

| how the prices are stated | providers |
| --- | --- |
| a public JSON API | Eden AI, Hugging Face's router, OVH's catalog, Scaleway's product catalogue |
| data embedded in a page (a Next.js or Mintlify payload) | Mistral's documentation, xAI's pricing page, Perplexity's pricing calculator |
| a page's Markdown version | OpenAI, Google's Gemini API |
| tables and sentences of a rendered page | Anthropic, Google Cloud, Perplexity's models page |

**One source is read with a key, and states no price.** When `MISTRAL_API_KEY` is set in
its environment, Mistral's scraper also reads <https://api.mistral.ai/v1/models>: the
list of ids Mistral answers to today, aliases and undocumented models included. It states
no price at all, so no figure in that block rests on it -- it decides the *inventory*, and
an entry only it names is published sold-but-unpriced. A request that does not answer
contributes nothing and is reported; without the variable the block is the documentation's
own and the run is exactly what it was before that source existed. The key is read from
that variable and nowhere else, is never written to a candidate file, a log or an issue,
and travels only in the request header.

Each provider's own README says which page, what is read on it, and what is not
published and why.

## A day's run

Each workflow runs every day at its own time, half an hour apart so that no two start in
the same minute: Google Cloud at 02:30 UTC, Scaleway 03:00, Google 03:30, Mistral 04:00,
Anthropic 04:30, OVH 05:00, OpenAI 05:30, Eden AI 06:00, Perplexity 06:30, xAI 07:30.
**Hugging Face is the exception since 2026-11-25**: its 07:00 daily run was removed
because the router listing it reads carries no partner route any more, so its block is
published on demand only. All of them also run on demand, from the Actions tab. All of
them share one concurrency group, `pricing-json-writes`, since they write the same file:
a second run waits for the first instead of racing it.

A run has four outcomes, never a fifth:

| outcome | what happens |
| --- | --- |
| nothing changed | nothing is committed, except on Mondays and on a run started by hand, when the block's `checked_utc` stamp is committed |
| something changed | the new file is committed to `main`, the same morning |
| a check failed | nothing is written, the job fails, and an issue is opened |
| the publish was refused | the figures were read and are right, and `git push` would not take them: `main` keeps the block's last figures and stamp, the job fails, and an issue is opened |

"Something changed" is wider than "a price moved": a model added, withdrawn or renamed
publishes too. **There is no review gate.** The provider already changed its price;
holding the new file back would only publish a figure known to be stale. What a reviewer
would catch, a misread figure, is caught earlier and harder, below.

## When a run refuses to publish

A run publishes nothing, and fails, whenever it cannot trust what it read:

- the page cannot be fetched, or no longer has the shape the scraper reads: a table is
  gone, a column was renamed, a sentence was reworded;
- a figure is stated in a unit the mapping does not know, or in a form the scraper
  cannot place;
- a figure lies outside the plausible range for its unit, or moved by more than a factor
  of 5 since the last run;
- an entry is priced twice where the source states one price, so which figure is real
  is unknown (a source known to list some models twice, as Eden AI does, holds that
  entry instead, below);
- the block's currency changed;
- the file about to be committed fails the tests that describe a published file. These
  run on the candidate, after the scrape and before the commit: on 2026-09-14, testing
  the old file instead let a block its own tests reject reach `main`.

**A model appearing or disappearing is not on that list.** It says nothing about whether
the other prices were read correctly, so it never holds them back: it is published, and
reported.

**A source that did not answer is asked again.** Getting no answer is not the same as
getting a bad one. A daily check is one sample of a service that is not always up:
on 2026-11-30 OVH's catalog API answered HTTP 504 to the 05:06 run, the first failure in
thirty runs, and that single missed sample left the block a week behind — an unchanged
provider is only re-stamped on Mondays — and opened a failure issue. The shared reader
now tries three times, seconds apart, before a fetch failure counts. What is *not*
retried is just as deliberate: a 4xx, a body under the size floor and a body that is not
JSON are answers, about the source's content or about the request itself, and a second
identical read would only delay a report nobody should miss. The same reader serves every
provider, so the rule holds for every provider at once.

**What a run cannot read alone is held, not guessed.** A model listed twice at two prices
keeps its last published price under `disputed_since` until a human picks; a figure in a
unit the mapping does not know is reported and left out; the rest of the block publishes.

Every figure that reaches `main` is a dated commit: `git log -- pricing.json` is the
history of every price move, with the figures in the diff.

## How a human hears about it

Every message is an issue assigned to the repository owner, which GitHub sends by email
without anyone watching the repository.

| when | what |
| --- | --- |
| a run fails | one issue per outage and per provider, commented on each day it keeps failing; `pricing.json` untouched |
| a run cannot publish | one issue per provider, naming the run and carrying what `git push` answered, when the figures were read and committed but the push was refused. Added 2026-11-16: Google's run was refused that morning while its neighbours pushed fine, and a provider that cannot publish goes on reading as refreshed while its figures age |
| what a source offers changes | one issue per provider, naming what appeared, disappeared, went unpriced or was dropped after a year, commented on while the note still stands rather than opened again. Scoped to `inventory-change:<provider>`, as a failure is to `scraper-failure:<provider>`: until 2026-11-16 the run that saw a change raised a fresh issue each time, and one unread row on Google's page became five issues in five days |
| every Monday at 08:00 UTC | one report, whether or not anything is wrong, saying which providers were checked that morning; closed when every one was. A provider whose refresh no longer runs on a schedule is named there as `manual only` rather than counted as missing, so a deliberate silence never arrives as an alarm |

**The Monday report exists because silence proves nothing.** A workflow that never ran,
disabled by GitHub after 60 idle days, broken by an edit to its own YAML or never
scheduled, raises no failure: the file just stops moving. A report that arrives every
Monday is the alarm for that case, because a report that does not arrive is itself the
alarm. [`scripts/weekly_report.py`](../scripts/weekly_report.py) reads the stamps and
nothing else.

**The Monday stamp keeps the schedules alive.** GitHub disables a scheduled workflow
after 60 days without a commit, and only commits reset that timer. Each block's stamp,
committed every Monday, is both a statement to consumers ("verified unchanged today")
and what keeps its workflow running. On the other days an unchanged run commits nothing,
so the history holds one stamp a week per provider rather than seven.

**A second source is read where the first one lags.** OVH serves its catalog both as a
page and as a public JSON API, and the page trails the API: on 2026-11-17 nine models
reached the API at 10:23 and 10:53 UTC and the page still did not list them hours later.
The scraper reads the API, so a model OVH puts on sale is published on the next run
rather than whenever the page catches up.

## Why a repository, and not a scraper in each program

Someone has to read a provider's page; the question is where. A program that read the
page itself would not crash when the page was redesigned: it would read the **wrong
number** and show it, in every installation at once. Here, the page is read in one
place, checked against bounds that stop a misread figure from being committed, and every
change is a dated line a human can read back.

It also makes a price a public fact rather than one project's private one, turns
`git log` on one JSON file into a price history across providers, and lets a correction
reach every consumer without anyone shipping a release.

The rationale and the contract this file is bound by are written up in
[ProcraFiler's `docs/ai-pricing-source.md`](https://github.com/Simon-LM/ProcraFiler/blob/main/docs/ai-pricing-source.md),
the first program to read it.

## What this repository does not do

- **Convert currencies.** A block is in the currency its provider states.
- **Estimate a bill.** It knows prices, not volumes or token counts.
- **Touch anyone's account.** It reads public pages, and holds no key except Mistral's
  optional `MISTRAL_API_KEY`, which is sent to nothing but that provider's own model-list
  endpoint and never written anywhere.
