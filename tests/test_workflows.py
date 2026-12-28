"""What the daily workflows are allowed to run, and where the full suite still runs.

Standard library only, like everything else here -- these read the YAML as text rather
than parsing it, because a PyYAML dependency would have to be installed on a runner that
deliberately installs nothing.

This pins one property, learned the hard way on 2026-09-07. Every refresh workflow used
to run `unittest discover -s tests`, the whole suite. OVH put a new model on sale, an OVH
test fixture went stale, and the resulting red blocked Eden AI's and Hugging Face's
refreshes -- whose own scrapes had succeeded, with figures that were simply thrown away.
Two providers went a week without an update over a fixture belonging to a third.

So a refresh runs the shared tests plus its own provider's, and no other provider's. That
is easy to undo by "simplifying" the step back to a discover, and nothing else would
notice, which is what these tests are for.

A second property joined it on 2026-09-14, learned the same way. Those tests read the
committed pricing.json -- the file as it stood *before* the scrape -- while the file a
refresh commits is a candidate built after it. Nothing tested the candidate, and a block
its own tests reject reached main and stayed red there, unnoticed because the one job
that runs the full suite is never triggered by a push made with GITHUB_TOKEN. Each
refresh now re-runs its checks against the candidate before committing, and tests.yml
runs on workflow_run as the net beneath that. Both are equally easy to drop by accident.

A third joined on 2026-11-16. An inventory note -- a source adding, dropping or renaming
something -- used to open an issue every time it was raised, and one unread row on
Google's page was raised on five consecutive days. Each refresh now looks for its own
open note first and comments on it instead, which is a two-line condition that a later
edit can quietly put back.

A fourth joined on 2026-11-20. A route the router stops listing for a few minutes reads
exactly like one it has withdrawn: the candidate marked it absent, the cross-source check
against OVH's own catalog fell below its floor, and the run opened an issue about a fault
that had healed before anyone read it. Hugging Face's refresh now reads the router a second
time, minutes later, and publishes that read -- another guard that only the tests below
would notice going away.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = REPO_ROOT / ".github" / "workflows"

sys.path.insert(0, str(REPO_ROOT / "scripts"))

# Refreshes that no longer run on a schedule, so the two cron tests below skip them by
# name. Since 2026-11-25 Hugging Face's Inference Providers router lists no partner route
# any more (OVHcloud and Scaleway sell their own API directly), so its daily cron was
# removed from refresh-huggingface.yml and the provider is kept for manual runs only.
#
# The set lives in scripts/weekly_report.py rather than here because the Monday receipt
# has to know the same thing: a frozen stamp is what a disabled refresh looks like, and a
# receipt that reads it as a provider falling behind emails about it every week -- which
# is what it did until 2026-12-08. One set, so restoring a schedule is one edit. The slug
# stays in PROVIDER_MODULES: every other invariant below still applies to the file.
from weekly_report import DISABLED_REFRESHES  # noqa: E402

# provider slug -> the test modules only that provider's refresh may name
PROVIDER_MODULES = {
    "anthropic": ["tests.scraper_tests.test_anthropic"],
    "edenai": ["tests.scraper_tests.test_edenai"],
    "google": ["tests.scraper_tests.test_google"],
    "googlecloud": ["tests.scraper_tests.test_googlecloud"],
    "huggingface": ["tests.scraper_tests.test_huggingface"],
    "mistral": ["tests.scraper_tests.test_mistral"],
    "openai": ["tests.scraper_tests.test_openai"],
    "ovh": ["tests.scraper_tests.test_ovh"],
    "perplexity": ["tests.scraper_tests.test_perplexity"],
    "scaleway": ["tests.scraper_tests.test_scaleway"],
    "xai": ["tests.scraper_tests.test_xai"],
}

# Run by every refresh, because they cover the plumbing they all share.
SHARED_MODULES = [
    "tests.test_pricing_validate",
    "tests.test_provider_runner",
    "tests.test_nextjs_flight",
    "tests.test_weekly_report",
]


def names(module: str, text: str) -> bool:
    """Whether `text` names `module` itself, not a longer one it begins: the Google Cloud
    workflow runs tests.scraper_tests.test_googlecloud, which is not test_google."""
    return re.search(re.escape(module) + r"(?![A-Za-z0-9_])", text) is not None


REFRESH_ACTION = REPO_ROOT / ".github" / "actions" / "refresh-provider" / "action.yml"

# Values used to read the effective Google workflow: the caller envelope plus the
# composite action with its provider inputs resolved. Dry-run expressions stay visible
# so their guards can be audited independently.
PROVIDER_VALUES = {
    "google": {
        "provider-name": "Google",
        "slug": "google",
        "test-module": "tests.scraper_tests.test_google",
        "scrape-script": "scripts/providers/google/scrape.py",
        "scrape-name": "Read the Google Gemini API pricing page",
        "source-page": "https://aistudio.google.com/docs/pricing.md",
        "source-label": "Page",
        "source-page-secondary": "''",
        "source-secondary-label": "''",
        "api-key": "''",
        "report-unconfirmed": "'false'",
        "event_name": "${{ github.event_name }}",
        "github-token": "${{ secrets.GITHUB_TOKEN }}",
    },
}


ACTION_CALL = "uses: ./.github/actions/refresh-provider"
INPUT_KEYS = {
    "provider-name", "slug", "test-module", "scrape-script", "scrape-name",
    "source-page", "source-label", "source-page-secondary", "source-secondary-label",
    "dry_run", "event_name", "github-token", "api-key", "report-unconfirmed",
}


def caller_inputs(caller: str) -> dict[str, str]:
    """Read the actual `with` values, so mutations in the caller are visible."""
    if ACTION_CALL not in caller:
        return {}
    values: dict[str, str] = {}
    for line in caller.split(ACTION_CALL, 1)[1].splitlines()[1:]:
        if re.match(r"^\s*- ", line):
            break
        match = re.match(r"^\s+([a-zA-Z0-9_-]+):\s*(.*?)\s*$", line)
        if match and match.group(1) in INPUT_KEYS:
            values[match.group(1)] = match.group(2)
    return values


def resolve_action(caller: str, action: str, defaults: dict[str, str]) -> str:
    values = dict(defaults)
    values.update(caller_inputs(caller))
    for key, value in values.items():
        action = action.replace("${{ inputs." + key + " }}", value)
    return caller + "\n" + action


def workflow(slug: str) -> str:
    caller = (WORKFLOWS / f"refresh-{slug}.yml").read_text(encoding="utf-8")
    if ACTION_CALL not in caller or not REFRESH_ACTION.is_file():
        return caller
    action = REFRESH_ACTION.read_text(encoding="utf-8")
    return resolve_action(caller, action, PROVIDER_VALUES.get(slug, {}))


class TestEffectiveWorkflowView(unittest.TestCase):
    def setUp(self) -> None:
        self.caller = (WORKFLOWS / "refresh-google.yml").read_text(encoding="utf-8")
        self.action = REFRESH_ACTION.read_text(encoding="utf-8")

    def test_caller_module_mutation_is_visible(self) -> None:
        mutated = self.caller.replace(
            "test-module: tests.scraper_tests.test_google",
            "test-module: tests.scraper_tests.test_openai",
        )
        self.assertNotEqual(mutated, self.caller)
        resolved = resolve_action(mutated, self.action, PROVIDER_VALUES["google"])
        self.assertTrue(names("tests.scraper_tests.test_openai", resolved))
        self.assertFalse(names("tests.scraper_tests.test_google", resolved))

    def test_candidate_check_mutation_is_visible(self) -> None:
        mutated = self.action.replace("AI_PRICING_FILE=", "AI_PRICING_REMOVED=")
        self.assertNotEqual(mutated, self.action)
        resolved = resolve_action(self.caller, mutated, PROVIDER_VALUES["google"])
        self.assertNotIn("AI_PRICING_FILE=", resolved)


class TestEveryRefreshRunsDaily(unittest.TestCase):
    """Since 2026-11-10 every provider is checked every day, so that a price a provider
    changes on a stated date is published that morning, and an unchanged scheduled run
    commits its stamp on Mondays only: the stamp the 08:00 Monday report reads, and the
    commit that keeps a schedule alive past GitHub's 60 idle days.

    Hugging Face left this on 2026-11-25 (see DISABLED_REFRESHES): its cron was removed
    and it is checked on demand only, so the two cron tests skip it by name."""

    def test_every_refresh_is_scheduled_every_day(self) -> None:
        for slug in (s for s in PROVIDER_MODULES if s not in DISABLED_REFRESHES):
            with self.subTest(provider=slug):
                crons = re.findall(r'cron: "([^"]+)"', workflow(slug))
                self.assertEqual(len(crons), 1, crons)
                self.assertRegex(crons[0], r"^[0-9]+ [0-9]+ \* \* \*$")

    def test_an_unchanged_scheduled_run_commits_on_mondays_only(self) -> None:
        guard = ('if [ "${{ github.event_name }}" = "schedule" ] && [ "$(date -u +%u)" != "1" ]; then')
        for slug in PROVIDER_MODULES:
            with self.subTest(provider=slug):
                text = workflow(slug)
                self.assertEqual(text.count(guard), 1)
                # The guard sits in the unchanged branch, before the stamp is copied in.
                self.assertLess(text.index(guard), text.index("cp .ci-out/stamped.json pricing.json"))
                self.assertGreater(text.index(guard), text.index("cp .ci-out/updated.json pricing.json"))

    def test_no_two_refreshes_start_in_the_same_minute(self) -> None:
        crons = [
            re.findall(r'cron: "([^"]+)"', workflow(slug))[0]
            for slug in PROVIDER_MODULES
            if slug not in DISABLED_REFRESHES
        ]
        self.assertEqual(len(crons), len(set(crons)), crons)


class TestARefreshRunsOnlyItsOwnProvidersTests(unittest.TestCase):
    def test_every_refresh_names_its_own_provider(self) -> None:
        for slug, modules in PROVIDER_MODULES.items():
            text = workflow(slug)
            for module in modules:
                self.assertTrue(
                    module in text, f"refresh-{slug}.yml does not run {module}"
                )

    def test_no_refresh_names_another_providers_tests(self) -> None:
        """The whole point. A provider's weekly job must not be gated on a fixture that
        belongs to someone else."""
        for slug, own in PROVIDER_MODULES.items():
            text = workflow(slug)
            for other_slug, others in PROVIDER_MODULES.items():
                if other_slug == slug:
                    continue
                for module in others:
                    if module in own:  # no overlap today, but do not assume it
                        continue
                    self.assertFalse(
                        names(module, text),
                        f"refresh-{slug}.yml runs {module}, so a problem in "
                        f"{other_slug} can stop {slug} from publishing.",
                    )

    def test_no_refresh_discovers_the_whole_suite(self) -> None:
        """`discover -s tests` is exactly how the single point of failure got there."""
        for slug in PROVIDER_MODULES:
            self.assertFalse(
                "discover -s tests" in workflow(slug),
                f"refresh-{slug}.yml discovers the whole suite again, which makes every "
                f"other provider able to block it. Name its modules instead.",
            )

    def test_every_refresh_runs_the_shared_tests(self) -> None:
        for slug in PROVIDER_MODULES:
            text = workflow(slug)
            for module in SHARED_MODULES:
                self.assertTrue(
                    module in text, f"refresh-{slug}.yml does not run {module}"
                )


class TestDryRunHasNoSideEffects(unittest.TestCase):
    def test_google_failure_report_skips_gh_only_in_dry_run(self) -> None:
        text = workflow("google")
        guard = 'if [ "${{ inputs.dry_run }}" = "true" ]; then'
        self.assertIn(guard, text)
        start = text.index(guard)
        else_match = re.search(r"\n\s*else\n", text[start:])
        assert else_match is not None
        else_at = start + else_match.start()
        dry_branch = text[start:else_at]
        self.assertNotIn("gh issue", dry_branch)
        self.assertIn("cat /tmp/issue-body.md", dry_branch)
        self.assertIn("EXISTING=\"$(gh issue list", text[else_at:])


class TestScheduledRunsPublish(unittest.TestCase):
    """Scheduled runs have no dispatch input and must still publish."""

    def test_only_an_explicit_dry_run_suppresses_publication(self) -> None:
        text = REFRESH_ACTION.read_text(encoding="utf-8")
        self.assertNotIn("inputs.dry_run == 'false'", text)
        for step in ("Commit the figures", "Report inventory changes", "Report unconfirmed figures"):
            with self.subTest(step=step):
                start = text.index(f"- name: {step}")
                condition = text.index("if:", start)
                self.assertIn("inputs.dry_run != 'true'", text[condition:text.index("\n", condition)])

    def test_dry_run_truth_table(self) -> None:
        def publication_allowed(value: str) -> bool:
            return value != "true"

        self.assertFalse(publication_allowed("true"))
        self.assertTrue(publication_allowed("false"))
        self.assertTrue(publication_allowed(""))


class TestTheCandidateIsTestedBeforeItIsPublished(unittest.TestCase):
    """The file a refresh commits is not the file its tests read. Asking the question
    of the candidate too is what stops a block that fails its own tests from being
    published, which is exactly what happened on 2026-09-14."""

    def test_every_refresh_tests_the_file_it_is_about_to_commit(self) -> None:
        for slug in PROVIDER_MODULES:
            self.assertIn(
                "AI_PRICING_FILE=",
                workflow(slug),
                f"refresh-{slug}.yml never points the tests at its candidate, so it "
                f"can publish a block that fails them.",
            )

    def test_the_candidate_is_tested_before_it_is_committed(self) -> None:
        """Order is the whole point. After the commit it is already published."""
        for slug in PROVIDER_MODULES:
            text = workflow(slug)
            self.assertLess(
                text.index("AI_PRICING_FILE="),
                text.index("- name: Commit the figures"),
                f"refresh-{slug}.yml tests its candidate after committing it.",
            )

    def test_a_candidate_that_fails_stops_the_refresh(self) -> None:
        """The step runs with continue-on-error, so its outcome has to be read back
        or a failure is merely printed and then published anyway."""
        for slug in PROVIDER_MODULES:
            self.assertIn(
                "steps.verify.outcome == 'failure'",
                workflow(slug),
                f"refresh-{slug}.yml does not act on its candidate check failing.",
            )

    def test_a_refresh_tests_its_candidate_with_its_own_provider_only(self) -> None:
        """The same rule as the first test run: one provider's candidate check must not
        be gated on another provider's fixtures."""
        for slug, own in PROVIDER_MODULES.items():
            after = workflow(slug).split("AI_PRICING_FILE=", 1)[1].split("- name:", 1)[0]
            for other_slug, others in PROVIDER_MODULES.items():
                if other_slug == slug:
                    continue
                for module in others:
                    if module in own:
                        continue
                    self.assertFalse(
                        names(module, after),
                        f"refresh-{slug}.yml checks its candidate with {module}.",
                    )


class TestARefreshSurvivesAHumanPushingAtTheSameTime(unittest.TestCase):
    def test_the_push_rebases_and_retries(self) -> None:
        """A human pushing to main mid-run makes the bot's push non-fast-forward. The
        figures are correct and the only quarrel is position in history, so failing
        there opens a failure issue about nothing -- and a failure issue that means
        nothing is how a real one stops being read."""
        for slug in PROVIDER_MODULES:
            text = workflow(slug)
            self.assertIn(
                "git pull --rebase origin main",
                text,
                f"refresh-{slug}.yml fails its whole run if anyone pushes while it is "
                f"working.",
            )


class TestARefusedPushIsReported(unittest.TestCase):
    """Since 2026-11-16. Google's run read its page, found the figures unchanged,
    committed its stamp and had the push refused on all three attempts -- "Permission to
    Simon-LM/ai-pricing.git denied to github-actions[bot]" -- while the runs minutes
    before and after it pushed fine. The run went red and nothing else said so: Google
    went on reading as refreshed while its figures aged, and the only other word was the
    Monday report a week later. A refused push now gets what a failed scrape gets, an
    issue naming the provider and what git answered. The push is still retried first,
    because a human pushing mid-run is the ordinary reason a push is rejected and the
    figures are right either way.
    """

    def test_every_refresh_reports_a_refused_push(self) -> None:
        for slug in PROVIDER_MODULES:
            with self.subTest(provider=slug):
                text = workflow(slug)
                self.assertIn(
                    "scripts/report_push_failure.py",
                    text,
                    f"refresh-{slug}.yml fails silently when GitHub refuses its push.",
                )
                self.assertLess(
                    text.index('if [ -z "$pushed" ]'),
                    text.index("scripts/report_push_failure.py"),
                    f"refresh-{slug}.yml reports a push failure it does not have.",
                )

    def test_the_report_comes_before_the_run_is_failed(self) -> None:
        for slug in PROVIDER_MODULES:
            text = workflow(slug)
            self.assertLess(
                text.index("scripts/report_push_failure.py"),
                text.index("could not be pushed after three tries"),
                f"refresh-{slug}.yml exits before it reports the refusal.",
            )

    def test_the_refusal_is_captured_for_the_issue(self) -> None:
        """Without git's own words the issue cannot say whether the refusal was a
        permission one, a network one, or a repository rule."""
        for slug in PROVIDER_MODULES:
            self.assertIn(
                "git push 2>",
                workflow(slug),
                f"refresh-{slug}.yml throws away what git said about the refusal.",
            )

    def test_the_step_that_reports_can_call_gh(self) -> None:
        """`gh` reads its token from the environment, and this step is not the one that
        files the scraper-failure issue, so the token has to be on it."""
        for slug in PROVIDER_MODULES:
            text = workflow(slug)
            step = text.index("- name: Commit the figures")
            call = text.index("scripts/report_push_failure.py")
            self.assertIn(
                "GH_TOKEN:",
                text[step:call],
                f"refresh-{slug}.yml calls gh with no token, so the issue it opens "
                f"would never be opened.",
            )

    def test_it_names_the_provider_it_is_reporting(self) -> None:
        """One issue per provider: a shared label would let a stuck xAI push suppress a
        fresh Google one."""
        for slug in PROVIDER_MODULES:
            after = workflow(slug).split("scripts/report_push_failure.py", 1)[1]
            self.assertIn(
                f"--slug {slug}",
                after,
                f"refresh-{slug}.yml reports a push failure under another provider's name.",
            )


class TestAnInventoryChangeIsReportedOnce(unittest.TestCase):
    """Since 2026-11-16. An inventory note is raised when a source adds, drops or
    renames something, and the run that sees it used to open a new issue every time.
    Google's page carried one row its mapping did not name from 2026-11-12, and five
    days meant five issues -- #45, #47, #48, #50, #53 -- four of which were closed
    unread, saying the same thing as the fifth. A note now comments on the provider's
    open issue if there is one, scoped to inventory-change:<slug> as scraper-failure is
    scoped, so a second provider's note is never buried in the first one's thread.
    """

    def inventory_step(self, slug: str) -> str:
        """The Report inventory changes step alone, up to the next step in the file."""
        text = workflow(slug)
        start = text.index("- name: Report inventory changes")
        rest = text[start:]
        end = rest.find("\n      - ", 1)
        return rest if end == -1 else rest[:end]

    def test_every_refresh_comments_on_the_open_issue(self) -> None:
        for slug in PROVIDER_MODULES:
            with self.subTest(provider=slug):
                step = self.inventory_step(slug)
                self.assertIn(
                    f"--label inventory-change:{slug}",
                    step,
                    f"refresh-{slug}.yml does not look for its own open issue, so a "
                    f"standing note opens one issue per day.",
                )
                self.assertLess(
                    step.index("EXISTING="),
                    step.index("gh issue create"),
                    f"refresh-{slug}.yml decides to open an issue before it looks "
                    f"whether one is already open.",
                )
                self.assertIn(
                    "gh issue comment",
                    step,
                    f"refresh-{slug}.yml cannot comment, so a repeat note duplicates.",
                )

    def test_a_new_issue_is_labelled_for_its_provider(self) -> None:
        """Without the provider's own label the next run cannot find it."""
        for slug in PROVIDER_MODULES:
            with self.subTest(provider=slug):
                step = self.inventory_step(slug)
                after = step.split("gh issue create", 1)[1]
                self.assertIn(
                    f"--label inventory-change:{slug}",
                    after,
                    f"refresh-{slug}.yml opens an issue the next run cannot find.",
                )
                self.assertIn(
                    "--label inventory-change ",
                    after,
                    f"refresh-{slug}.yml drops the shared label a reader filters on.",
                )

    def test_no_step_still_calls_the_check_weekly(self) -> None:
        """The checks are daily since 2026-11-10; a body saying otherwise dates the
        reader's copy of the file wrongly."""
        for slug in PROVIDER_MODULES:
            with self.subTest(provider=slug):
                step = self.inventory_step(slug).lower()
                self.assertNotIn("weekly", step)
                self.assertNotIn("last week", step)


class TestTypeCheckingNeverGatesAPrice(unittest.TestCase):
    """pyright checks source code. Whether a price was read correctly is a different
    question, and letting a type error stop the weekly publication would be the same
    mistake as gating a refresh on another provider's fixtures."""

    def test_no_refresh_runs_the_type_checker(self) -> None:
        for slug in PROVIDER_MODULES:
            self.assertNotIn(
                "pyright",
                workflow(slug),
                f"refresh-{slug}.yml can be stopped from publishing a correct price by "
                f"a type error.",
            )

    def test_something_actually_runs_it(self) -> None:
        """The config sat here for weeks with no job honouring it, which is exactly how
        five errors accumulated unseen."""
        tests_yml = (WORKFLOWS / "tests.yml").read_text(encoding="utf-8")
        self.assertIn("pyright", tests_yml, "pyrightconfig.json is decoration again.")
        self.assertTrue(
            (REPO_ROOT / "pyrightconfig.json").is_file(),
            "the type checker runs with no configuration to honour.",
        )

    def test_the_checker_version_is_pinned(self) -> None:
        """An unpinned checker starts failing on its own release schedule, on a commit
        that changed nothing."""
        tests_yml = (WORKFLOWS / "tests.yml").read_text(encoding="utf-8")
        self.assertRegex(
            tests_yml,
            r"pyright@\d+\.\d+\.\d+",
            "tests.yml runs whatever pyright npm serves that day.",
        )


class TestTheSchemaArtifactNeverGatesAPrice(unittest.TestCase):
    """Same rule as the type checker, for the same reason. A pricing.schema.json that
    has drifted from the validator is a red build; it says nothing about whether a
    price was read correctly."""

    def test_no_refresh_checks_the_schema_artifact(self) -> None:
        for slug in PROVIDER_MODULES:
            text = workflow(slug)
            for marker in ("build_schema", "test_pricing_schema"):
                self.assertNotIn(
                    marker,
                    text,
                    f"refresh-{slug}.yml can be stopped from publishing a correct price "
                    f"by a stale schema artifact.",
                )

    def test_no_refresh_installs_anything(self) -> None:
        """The scrapers run on the standard library alone. The schema checks need a
        JSON Schema implementation, and that must stay on the developer side of the
        line -- a refresh that pip-installs can fail for reasons that have nothing to
        do with the page it came to read."""
        for slug in PROVIDER_MODULES:
            self.assertNotIn(
                "pip install",
                workflow(slug),
                f"refresh-{slug}.yml installs a dependency; its scrape can now fail "
                f"because an index was slow.",
            )

    def test_something_still_checks_it(self) -> None:
        tests_yml = (WORKFLOWS / "tests.yml").read_text(encoding="utf-8")
        self.assertIn("build_schema.py --check", tests_yml)
        self.assertIn("tests.test_pricing_schema", tests_yml)
        self.assertTrue(
            (REPO_ROOT / "pricing.schema.json").is_file(),
            "the contract declares a schema_version whose schema is not published.",
        )


class TestTheFullSuiteStillRunsSomewhere(unittest.TestCase):
    def test_the_push_workflow_discovers_everything(self) -> None:
        """Scoping the refreshes is only safe because this one is not scoped: a change
        that breaks another provider's tests must still fail before it reaches main."""
        self.assertTrue(
            "discover -s tests" in (WORKFLOWS / "tests.yml").read_text(encoding="utf-8"),
            "tests.yml no longer runs the whole suite, so nothing does.",
        )

    def test_the_full_suite_runs_after_every_refresh(self) -> None:
        """`on: push` does not cover the bot's commits -- a push made with GITHUB_TOKEN
        triggers nothing -- and those are most of the commits this repository gets.

        The name is read out of each refresh file rather than written here twice, so
        renaming a workflow without updating tests.yml fails instead of silently
        unhooking it."""
        tests_yml = (WORKFLOWS / "tests.yml").read_text(encoding="utf-8")
        self.assertIn("workflow_run:", tests_yml, "tests.yml never sees a bot commit.")
        for slug in PROVIDER_MODULES:
            first_line = workflow(slug).splitlines()[0]
            name = first_line.split("name:", 1)[1].strip()
            self.assertIn(
                f'"{name}"',
                tests_yml,
                f"tests.yml does not run after refresh-{slug}.yml ({name!r}).",
            )

    def test_the_net_is_not_gated_on_the_refresh_succeeding(self) -> None:
        """A refresh pushes its commit and only then reports inventory changes. That
        last step failing -- one flaky GitHub API call -- concludes the run as failure
        with the commit already on main, and a `conclusion == 'success'` guard would
        skip this job exactly then, on the one commit most worth looking at."""
        tests_yml = (WORKFLOWS / "tests.yml").read_text(encoding="utf-8")
        self.assertNotIn(
            "workflow_run.conclusion == 'success'",
            tests_yml,
            "tests.yml skips the safety net whenever a refresh concludes failure, "
            "including after it has already pushed.",
        )


class TestAFailedCandidateGetsASecondRead(unittest.TestCase):
    """Since 2026-11-20 Hugging Face reads the router again before the run is called a
    failure.

    That morning the router stopped listing eight ovhcloud routes for a few minutes. The
    candidate marked them absent, the cross-source check against OVH's own catalog fell
    below its floor, and the run opened an issue about a state that had healed by the
    time anyone read it. One read of a service this repository does not control decided
    the day, so there are now two, minutes apart.
    """

    def test_the_router_is_read_a_second_time_before_anything_is_reported(self) -> None:
        text = workflow("huggingface")
        self.assertEqual(text.count("--out-dir .ci-out-second"), 1)
        self.assertLess(
            text.index("/tmp/candidate.log"),
            text.index("--out-dir .ci-out-second"),
            "the second read has to come after the first candidate failed its tests.",
        )

    def test_the_second_read_is_the_one_that_gets_committed(self) -> None:
        """The commit step copies a file out of .ci-out and says in its message which of
        the two candidates it published, so both have to follow the second read."""
        text = workflow("huggingface")
        self.assertIn("REFRESH_OUTCOME=$retry_outcome", text)
        self.assertIn('OUTCOME="${REFRESH_OUTCOME:-${{ steps.scrape.outputs.outcome }}}"', text)

    def test_a_second_read_that_fails_too_still_fails_the_run(self) -> None:
        """The retry may only turn a false alarm into a quieter one: if the same fault
        is there minutes later, the run has to stay red and the issue has to be filed."""
        text = workflow("huggingface")
        self.assertIn("The second read failed the same way. That is a fault, not a blip.", text)
        self.assertLess(
            text.index("The second read failed the same way"),
            text.index("- name: Report failure and stop"),
            "the guard must leave the reporter that files the issue in place.",
        )


if __name__ == "__main__":
    unittest.main()
