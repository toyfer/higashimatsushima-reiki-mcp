import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def read_workflow(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8")


def extract_top_level_block(text: str, key: str) -> str:
    pattern = re.compile(rf"^{re.escape(key)}:\s*\n(.*?)(?=^[A-Za-z0-9_-]+:|\Z)", re.MULTILINE | re.DOTALL)
    match = pattern.search(text)
    return match.group(1) if match else ""


class WorkflowSecurityAndSafetyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pages = read_workflow("pages.yml")
        cls.test_wf = read_workflow("test.yml")
        cls.daily = read_workflow("daily-reiki-check.yml")
        cls.deploy = read_workflow("deploy-worker.yml")

    def test_pr_test_workflow_is_read_only_and_never_deploys(self) -> None:
        on_block = extract_top_level_block(self.test_wf, "on")
        self.assertIn("pull_request:", on_block)
        self.assertIn("contents: read", self.test_wf)
        self.assertIn("python -m unittest discover", self.test_wf)
        self.assertIn("npm test", self.test_wf)
        for forbidden in ("secrets.", "wrangler deploy", "deploy-pages", "upload-pages-artifact", "CLOUDFLARE"):
            self.assertNotIn(forbidden, self.test_wf)

    def test_deploy_workflows_ignore_pull_requests(self) -> None:
        self.assertNotIn("secrets.", self.pages)
        for name, text in (
            ("pages.yml", self.pages),
            ("deploy-worker.yml", self.deploy),
            ("daily-reiki-check.yml", self.daily),
        ):
            on_block = extract_top_level_block(text, "on")
            self.assertIsNone(re.search(r"^\s*pull_request(?:_target)?:", on_block, re.MULTILINE), name)

    def test_pages_build_guards_against_sample_overwrite_and_broken_full_build(self) -> None:
        self.assertNotIn("Continuing because this is a manual run", self.pages)
        self.assertIn("allow_sample_overwrite", self.pages)
        self.assertIn("mode=skip", self.pages)
        self.assertIn("mode=full", self.pages)
        self.assertIn("--fail-on-error", self.pages)
        self.assertIn("BUILD_COMMIT:", self.pages)
        self.assertIn("scripts/daily_check.py", self.pages)
        self.assertIn("scripts/search_index.py", self.pages)

    def test_daily_check_separates_permissions_and_hands_off_status(self) -> None:
        jobs_block = extract_top_level_block(self.daily, "jobs")
        check_job, rest = jobs_block.split("\n  data-sweep:", 1)
        sweep_job, publish_job = rest.split("\n  publish:", 1)
        self.assertNotIn("pages: write", check_job)
        self.assertNotIn("id-token: write", check_job)
        # The sweep caller carries only what the called data-sweep
        # workflow needs to commit data; the publish caller mirrors
        # the old full-build set pages.yml declares.
        self.assertIn("contents: write", sweep_job)
        self.assertNotIn("pages: write", sweep_job)
        for perm in ("actions: read", "pages: write", "id-token: write", "contents: read"):
            self.assertIn(perm, publish_job)
        # pages.yml still accepts a status artifact input for manual
        # callers, but the daily chain no longer hands one off.
        self.assertIn("status_artifact:", self.pages)
        self.assertNotIn("status_artifact: reiki-status", self.daily)

    def test_daily_chain_sweeps_then_renders_from_data(self) -> None:
        # PR-B / review F3: on changed days only, daily-diff sweep
        # first, then a from-data Pages render (checkout_ref makes its
        # checkout land on the sweep's data commit, H1). The fetch
        # full-build call is gone.
        self.assertIn("uses: ./.github/workflows/data-sweep.yml", self.daily)
        self.assertLess(
            self.daily.index("uses: ./.github/workflows/data-sweep.yml"),
            self.daily.index("uses: ./.github/workflows/pages.yml"),
        )
        self.assertIn("mode: daily-diff", self.daily)
        self.assertIn("from_data: true", self.daily)
        self.assertNotIn("full_build: true", self.daily)
        jobs_block = extract_top_level_block(self.daily, "jobs")
        _check, rest = jobs_block.split("\n  data-sweep:", 1)
        sweep_job, publish_job = rest.split("\n  publish:", 1)
        self.assertIn("needs: check", sweep_job)
        self.assertIn("needs: [check, data-sweep]", publish_job)
        for job in (sweep_job, publish_job):
            self.assertIn("needs.check.outputs.changed == 'true'", job)
        # F3 stays visibly closed: quiet days are one city fetch (the
        # menu check). On changed days collection runs twice (check
        # job for its status/issue outputs, then the called sweep).
        self.assertIn("F3", self.daily)
        self.assertIn("exactly one city fetch", self.daily)
        self.assertIn("collects once for its status/issue outputs", self.daily)
        self.assertIn("called sweep collects again", self.daily)
        self.assertNotIn("index collection runs only inside that called sweep", self.daily)

    def test_daily_publish_passes_branch_ref_as_checkout_ref(self) -> None:
        # H1: a reusable call's checkout defaults to the caller event
        # commit (pre-sweep), so the publish caller must pass its
        # branch ref; the needs ordering guarantees the sweep that
        # pushed to that ref has finished before publish starts.
        jobs_block = extract_top_level_block(self.daily, "jobs")
        _check, rest = jobs_block.split("\n  data-sweep:", 1)
        sweep_job, publish_job = rest.split("\n  publish:", 1)
        self.assertIn("needs: [check, data-sweep]", publish_job)
        self.assertIn("checkout_ref: ${{ github.ref_name }}", publish_job)
        self.assertNotIn("checkout_ref:", sweep_job)

    def test_pages_checkout_ref_input_defaults_empty_and_is_consumed(self) -> None:
        # H1: both the call and the (symmetric) dispatch inputs declare
        # checkout_ref, defaulting to empty -- actions/checkout's own
        # default is the triggering event ref/SHA, so unset means no
        # ref override and every existing path behaves as before.
        on_block = extract_top_level_block(self.pages, "on")
        blocks = re.findall(r"checkout_ref:\n(.*?)type: string", on_block, re.DOTALL)
        self.assertEqual(len(blocks), 2)
        for block in blocks:
            self.assertIn("required: false", block)
            self.assertIn("default: ''", block)
        self.assertIn("ref: ${{ inputs.checkout_ref }}", self.pages)
        self.assertNotIn("inputs.checkout_ref ||", self.pages)

    def test_pages_records_checked_out_head_for_build_and_guard(self) -> None:
        # H1: github.sha is the caller event SHA in a reusable call,
        # so the build's commit_sha (BUILD_COMMIT) and the issue-#74
        # guard's HEAD must be the actually checked-out HEAD. With no
        # checkout_ref the checkout defaults to the event SHA, so this
        # is the same value as before on every existing path.
        checkout_at = self.pages.index("uses: actions/checkout@v7")
        record_at = self.pages.index("id: checkout_head")
        guard_at = self.pages.index("Guard against sample downgrade")
        self.assertLess(checkout_at, record_at)
        self.assertLess(record_at, guard_at)
        self.assertIn('echo "sha=$(git rev-parse HEAD)" >> "$GITHUB_OUTPUT"', self.pages)
        self.assertIn("HEAD_SHA: ${{ steps.checkout_head.outputs.sha }}", self.pages)
        self.assertEqual(self.pages.count("BUILD_COMMIT: ${{ steps.checkout_head.outputs.sha }}"), 2)
        self.assertNotIn("BUILD_COMMIT: ${{ github.sha }}", self.pages)
        self.assertNotIn("HEAD_SHA: ${{ github.sha }}", self.pages)

    def test_pages_scheduled_and_push_paths_render_from_data(self) -> None:
        # PR-B: the guard emits an effective from_data per event --
        # schedule and both builder-change push branches render from
        # data; the build/collect steps consume the guard output
        # (push/schedule events have no inputs).
        self.assertGreaterEqual(self.pages.count('echo "from_data=true" >> "$GITHUB_OUTPUT"'), 5)
        schedule_branch = re.search(
            r'if \[ "\$EVENT_NAME" = "schedule" \]; then(.*?)\n\s*fi', self.pages, re.DOTALL
        )
        self.assertIsNotNone(schedule_branch)
        self.assertIn('from_data=true', schedule_branch.group(1))
        self.assertIn("steps.guard.outputs.from_data", self.pages)
        self.assertIn("steps.guard.outputs.from_data != 'true'", self.pages)
        # Weekly slot unchanged, 90 min after the sweep's 17:47 UTC.
        self.assertIn("- cron: '17 19 * * 6'", self.pages)
        # Push sample also renders from data; manual sample stays fetch.
        self.assertIn("python scripts/build_static_api.py --from-data --data-root data --limit 5 --delay 0", self.pages)
        # Manual dispatch inputs still work (from_data default false).
        on_block = extract_top_level_block(self.pages, "on")
        self.assertIn("from_data:", on_block)
        self.assertIn("default: false", on_block)

    def test_pages_from_data_deploys_via_explicit_call_not_push_paths(self) -> None:
        # DESIGN D6: data commits deploy via explicit workflow_call with
        # from_data=true; data/** must never become a push trigger.
        self.assertIn("from_data:", self.pages)
        self.assertIn("--from-data", self.pages)
        self.assertIn("FROM_DATA", self.pages)
        self.assertIn("scripts/data_layer.py", self.pages)
        self.assertNotIn("'data/**'", self.pages)
        self.assertNotIn('"data/**"', self.pages)
        on_block = extract_top_level_block(self.pages, "on")
        self.assertIn("workflow_call:", on_block)

    def test_worker_uses_lockfile_v3_and_npm_ci(self) -> None:
        lock = ROOT / "worker" / "package-lock.json"
        self.assertTrue(lock.exists())
        lock_data = json.loads(lock.read_text(encoding="utf-8"))
        self.assertEqual(lock_data.get("lockfileVersion"), 3)
        for name, text in (("test.yml", self.test_wf), ("deploy-worker.yml", self.deploy)):
            self.assertIn("npm ci", text, name)
            self.assertNotIn("npm install", text, name)


if __name__ == "__main__":
    unittest.main()
