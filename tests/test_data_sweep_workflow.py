import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SWEEP = ROOT / ".github" / "workflows" / "data-sweep.yml"


def extract_top_level_block(text: str, key: str) -> str:
    pattern = re.compile(rf"^{re.escape(key)}:\s*\n(.*?)(?=^[A-Za-z0-9_-]+:|\Z)", re.MULTILINE | re.DOTALL)
    match = pattern.search(text)
    return match.group(1) if match else ""


class DataSweepWorkflowTest(unittest.TestCase):
    """Step 5 workflow contract (PR-A sweep + PR-B rewiring)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.sweep = SWEEP.read_text(encoding="utf-8")
        cls.on_block = extract_top_level_block(cls.sweep, "on")

    def test_trigger_set_is_dispatch_call_and_weekly_schedule_no_push(self) -> None:
        # PR-B: manual dispatch + reusable call (daily chain) + the
        # weekly full-sweep schedule; never a push trigger (data
        # commits are made by this workflow itself, D6).
        self.assertIn("workflow_dispatch:", self.on_block)
        self.assertIn("workflow_call:", self.on_block)
        self.assertIn("schedule:", self.on_block)
        for forbidden in ("push:", "pull_request"):
            self.assertNotIn(forbidden, self.on_block)

    def test_changed_day_collection_is_second_not_only_collection(self) -> None:
        # L2 (wording): on a changed day the caller's check job has
        # already collected the index once for its status/issue
        # outputs, so this sweep's collection is the second; quiet
        # days never reach this workflow and collect nowhere.
        self.assertIn("already collected the index once for its status/issue outputs", self.sweep)
        self.assertIn("quiet days collect nowhere", self.sweep)

    def test_weekly_schedule_slot(self) -> None:
        # DESIGN-era wiring (PR-B): Sat 17:47 UTC, 90 min before the
        # Pages weekly render, clear of the daily check's 18:17 UTC.
        self.assertIn("- cron: '47 17 * * 6'", self.on_block)

    def test_call_mode_input_and_schedule_weekly_fallback(self) -> None:
        self.assertIn("workflow_call:", self.on_block)
        call_block = self.on_block.split("workflow_call:", 1)[1].split("schedule:", 1)[0]
        self.assertIn("mode:", call_block)
        # Schedule events carry no inputs: both mode consumers fall
        # back to weekly explicitly.
        self.assertGreaterEqual(self.sweep.count("${{ inputs.mode || 'weekly' }}"), 2)

    def test_mode_input_is_weekly_or_daily_diff(self) -> None:
        self.assertIn("mode:", self.on_block)
        self.assertIn("- weekly", self.on_block)
        self.assertIn("- daily-diff", self.on_block)
        self.assertIn("scripts/data_sweep.py --mode daily-diff", self.sweep)
        self.assertIn("scripts/data_sweep.py --mode weekly", self.sweep)

    def test_permissions_and_concurrency_for_data_commits(self) -> None:
        permissions = extract_top_level_block(self.sweep, "permissions")
        self.assertIn("contents: write", permissions)
        concurrency = extract_top_level_block(self.sweep, "concurrency")
        self.assertIn("group:", concurrency)
        self.assertIn("cancel-in-progress: false", concurrency)

    def test_bot_identity_matches_existing_automation(self) -> None:
        self.assertIn('github-actions[bot]', self.sweep)
        self.assertIn("41898282+github-actions[bot]@users.noreply.github.com", self.sweep)

    def test_previous_index_preserved_before_collection_overwrites_it(self) -> None:
        preserve_at = self.sweep.index("cp data/status/latest.json previous-index.json")
        collect_at = self.sweep.index("scripts/daily_check.py --mode collect")
        self.assertLess(preserve_at, collect_at)
        self.assertIn("--previous-index previous-index.json", self.sweep)
        # The pre-run manifest snapshot feeds the validate count guard.
        self.assertIn("cp data/manifest.json pre-run-manifest.json", self.sweep)
        self.assertIn("--previous-manifest pre-run-manifest.json", self.sweep)

    def test_validate_runs_before_commit_only_when_stored(self) -> None:
        validate_at = self.sweep.index("scripts/data_layer.py")
        commit_at = self.sweep.index("git commit -m")
        self.assertLess(validate_at, commit_at)
        self.assertIn("steps.counts.outputs.stored", self.sweep)

    def test_validate_and_commit_gate_includes_pruned(self) -> None:
        # PR-B prune-only weeks (stored=0, pruned>0) must still
        # validate and commit their deletions; a shrink-guard-blocked
        # run (stored=0, pruned=0) keeps both gates closed.
        self.assertIn('"pruned": str(pruned)', self.sweep)
        self.assertIn("steps.counts.outputs.pruned", self.sweep)
        gate = "steps.counts.outputs.pruned != '' && steps.counts.outputs.pruned != '0'"
        self.assertGreaterEqual(self.sweep.count(gate), 2)

    def test_commit_message_minus_d_derived_from_manifest_diff(self) -> None:
        # The -D count comes from diff_manifests(pre, post) deletions,
        # so weekly prunes surface without extra plumbing.
        self.assertIn('data_layer.diff_manifests(pre, post)["counts"]', self.sweep)
        self.assertIn('diff_counts.get("deleted")', self.sweep)

    def test_commit_scope_is_only_the_data_paths(self) -> None:
        self.assertIn("git add data/laws data/manifest.json", self.sweep)
        for forbidden in ("git add .", "git add data/status", "git add data\n"):
            self.assertNotIn(forbidden, self.sweep)
        # DESIGN D6: data/** must never become a push path anywhere.
        self.assertNotIn("'data/**'", self.sweep)
        self.assertNotIn('"data/**"', self.sweep)

    def test_commit_message_convention_present(self) -> None:
        # DESIGN section 5:
        # data: <trigger> <date> -- +A/-D/~C laws (source-only S, text T), parser <sha7>, schema vN
        pattern = (
            r'data: \{trigger\} \{date\} — \+{added\}/-{deleted\}/~{changed} '
            r"laws \(source-only \{source_only\}, text \{text\}\), parser \{parser_sha7\}, schema v\{schema\}"
        )
        self.assertRegex(self.sweep, pattern)
        self.assertIn('"sweep-weekly"', self.sweep)
        self.assertIn('"sweep-daily"', self.sweep)

    def test_push_is_bounded_rebase_retry_never_force(self) -> None:
        self.assertRegex(self.sweep, r"for attempt in 1 2 3")
        self.assertIn("git rebase", self.sweep)
        self.assertNotIn("--force", self.sweep)

    def test_coverage_uploaded_always_and_failures_fail_last(self) -> None:
        self.assertIn("actions/upload-artifact@v4", self.sweep)
        self.assertIn("coverage-report.json", self.sweep)
        upload_at = self.sweep.index("Upload coverage report")
        fail_at = self.sweep.index("Fail when the sweep reported failures")
        commit_at = self.sweep.index("git commit -m")
        self.assertLess(commit_at, upload_at)
        self.assertLess(upload_at, fail_at)
        self.assertIn("driver_exit", self.sweep)
        # The driver step records its exit code instead of failing in
        # place, so good laws still commit before the job fails.
        self.assertIn('echo "driver_exit=$driver_exit" >> "$GITHUB_OUTPUT"', self.sweep)

    def test_workflow_publishes_nothing(self) -> None:
        # It declares its own workflow_call trigger (PR-B daily
        # chain), but it never calls another workflow or publishes.
        for forbidden in ("upload-pages-artifact", "deploy-pages", "uses: ./.github/workflows/pages.yml"):
            self.assertNotIn(forbidden, self.sweep)


if __name__ == "__main__":
    unittest.main()
