import contextlib
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import build_static_api
import data_layer
import data_sweep


def make_page(title: str, sentence: str) -> str:
    # Synthetic page with the real anatomy (see test_data_layer.py):
    # head/chrome, primary body, secondary (h2 + datenumber),
    # tab-area TOC, shoshi block, duplicate main_rules rendering.
    return (
        "<html><head><title>head-title-marker</title></head><body><p>chrome-marker</p>"
        '<div id="primary" class="joubun showhistory">'
        f"<p>○{title}</p><p>令和7年4月1日</p><p>条例第1号</p>"
        f"<p>(趣旨)</p><p>第1条　{sentence}</p>"
        "</div><!-- /本文 -->"
        '<div class="secondary"><div class="heading-area">'
        f'<h2 class="heading-lv2A">{title}</h2>'
        '<p class="datenumber-area mt04">令和7年4月1日　条例第1号</p>'
        "</div></div>"
        '<div class="tab-area"><p class="toc_item-chapter">toc-marker</p></div>'
        '<div id="shoshi-inf" class="tab-body"><div class="shoshi"><div>'
        '<span class="taikei-item">第1編 総規</span></div>'
        "<table><tr><td>◆</td><td>令和7年4月1日</td><td>条例第1号</td></tr></table>"
        "</div></div><!-- /書誌情報 -->"
        '<div class="main_rules"><p>duplicate-marker</p></div>'
        "</body></html>"
    )


def law_entry(law_id: str, title: str = "条例", source_page: str = "https://example.invalid/taikei/page1.html") -> dict:
    return {
        "id": law_id,
        "title": title,
        "url": f"https://example.invalid/reiki_honbun/{law_id}.html",
        "source_page": source_page,
    }


def fake_fetch(pages: dict[str, str], calls: list[str] | None = None, fail_ids: set[str] | None = None):
    def fetch(url: str) -> tuple[str, str]:
        if calls is not None:
            calls.append(url)
        for law_id, text in pages.items():
            if url.endswith(f"/{law_id}.html"):
                if fail_ids and law_id in fail_ids:
                    raise RuntimeError(f"fetch boom {law_id}")
                return text, hashlib.sha256(text.encode("utf-8")).hexdigest()
        raise AssertionError(f"unexpected fetch: {url}")

    return fetch


class WeeklySweepTest(unittest.TestCase):
    def test_weekly_stores_all_on_empty_manifest_then_nothing_on_identical_rerun(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            pages = {
                "r122RG00000001": make_page("A", "a。"),
                "r122RG00000002": make_page("B", "b。"),
            }
            index = {law_id: law_entry(law_id, title=t) for law_id, t in (("r122RG00000001", "A"), ("r122RG00000002", "B"))}
            fetch = fake_fetch(pages)
            report = data_sweep.run_sweep(
                index, {}, root, mode="weekly", parser_commit="p1", delay=0, fetch_fn=fetch
            )
            self.assertEqual(report["counts"], {"index_total": 2, "selected": 2, "stored": 2, "unchanged": 0, "pruned": 0, "failed": 0, "skipped": 0})
            self.assertEqual([entry["outcome"] for entry in report["laws"]], ["stored", "stored"])
            self.assertEqual(report["mode"], "weekly")
            self.assertEqual(report["parser_commit"], "p1")
            manifest_before = (root / "manifest.json").read_bytes()
            entry_before = dict(data_layer.load_manifest(root)["laws"]["r122RG00000001"])
            law_before = (root / "laws" / "r122RG00000001" / "law.json").read_bytes()

            # Second identical run: real fetch times differ, content does not.
            report = data_sweep.run_sweep(
                index, {}, root, mode="weekly", parser_commit="p1", delay=0, fetch_fn=fetch
            )
            self.assertEqual(report["counts"]["stored"], 0)
            self.assertEqual(report["counts"]["unchanged"], 2)
            self.assertEqual([entry["outcome"] for entry in report["laws"]], ["unchanged", "unchanged"])
            self.assertEqual((root / "manifest.json").read_bytes(), manifest_before)
            self.assertEqual(data_layer.load_manifest(root)["laws"]["r122RG00000001"], entry_before)
            self.assertEqual((root / "laws" / "r122RG00000001" / "law.json").read_bytes(), law_before)
            self.assertEqual(data_layer.validate_data(root), [])


class DailyDiffSelectionTest(unittest.TestCase):
    def test_daily_diff_picks_exactly_new_retitled_moved_and_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            kept = "r122RG00000001"  # unchanged in index, in manifest -> skipped
            retitled = "r122RG00000002"
            moved = "r122RG00000003"
            missing = "r122RG00000004"  # unchanged in index, absent from manifest
            new = "r122RG00000005"
            pages = {
                kept: make_page("Keep", "keep。"),
                retitled: make_page("NewTitle", "retitled。"),
                moved: make_page("Moved", "moved。"),
                missing: make_page("Missing", "missing。"),
                new: make_page("BrandNew", "new。"),
            }
            # Manifest already holds kept/retitled/moved (old versions).
            data_layer.store_sweep_laws(
                root,
                [
                    {
                        "id": law_id,
                        "text": pages[law_id],
                        "wire_sha256": hashlib.sha256(pages[law_id].encode("utf-8")).hexdigest(),
                        "fetched_at": "2026-12-01T00:00:00+00:00",
                        "index_title": title,
                        "source_url": f"https://example.invalid/reiki_honbun/{law_id}.html",
                    }
                    for law_id, title in ((kept, "Keep"), (retitled, "OldTitle"), (moved, "Moved"))
                ],
                parser_commit="p1",
            )
            previous = {
                kept: law_entry(kept, "Keep"),
                retitled: law_entry(retitled, "OldTitle"),
                moved: law_entry(moved, "Moved", source_page="https://example.invalid/taikei/old.html"),
                missing: law_entry(missing, "Missing"),
            }
            moved_now = law_entry(moved, "Moved", source_page="https://example.invalid/taikei/new.html")
            moved_now["url"] = "https://example.invalid/reiki_honbun/r122RG00000003.html"  # same url, page moved
            current = {
                kept: law_entry(kept, "Keep"),
                retitled: law_entry(retitled, "NewTitle"),
                moved: moved_now,
                missing: law_entry(missing, "Missing"),
                new: law_entry(new, "BrandNew"),
            }
            calls: list[str] = []
            report = data_sweep.run_sweep(
                current,
                previous,
                root,
                mode="daily-diff",
                parser_commit="p1",
                delay=0,
                fetch_fn=fake_fetch(pages, calls),
            )
            fetched_ids = sorted(url.rsplit("/", 1)[-1].removesuffix(".html") for url in calls)
            self.assertEqual(fetched_ids, sorted([retitled, moved, missing, new]))
            by_id = {entry["id"]: entry for entry in report["laws"]}
            self.assertEqual(by_id[kept]["outcome"], "skipped")
            self.assertEqual((by_id[retitled]["selection_reason"], by_id[retitled]["outcome"]), ("retitled", "stored"))
            # Moved by source_page only (same url/title/body): fetched per
            # D4, then the changed-only store reports it unchanged --
            # source_page is not a manifest field (D2 carries source_url
            # only), so there is nothing to persist for this law.
            self.assertEqual((by_id[moved]["selection_reason"], by_id[moved]["outcome"]), ("moved", "unchanged"))
            self.assertEqual((by_id[missing]["selection_reason"], by_id[missing]["outcome"]), ("missing_from_manifest", "stored"))
            self.assertEqual((by_id[new]["selection_reason"], by_id[new]["outcome"]), ("new_in_index", "stored"))
            self.assertEqual(
                report["counts"],
                {"index_total": 5, "selected": 4, "stored": 3, "unchanged": 1, "pruned": 0, "failed": 0, "skipped": 1},
            )
            # The retitle landed in the manifest via the changed-only store.
            self.assertEqual(data_layer.load_manifest(root)["laws"][retitled]["index_title"], "NewTitle")
            self.assertEqual(data_layer.validate_data(root), [])

    def test_select_laws_url_move_is_moved(self) -> None:
        # URL-move branch of select_laws (F2): same title and
        # source_page, changed url -> selected as moved. The law is
        # in the manifest, so missing_from_manifest cannot mask it.
        law_id = "r122RG00000001"
        previous = {law_id: law_entry(law_id, "Same")}
        current = {law_id: law_entry(law_id, "Same")}
        current[law_id]["url"] = "https://example.invalid/reiki_honbun/moved/r122RG00000001.html"
        self.assertEqual(current[law_id]["source_page"], previous[law_id]["source_page"])
        self.assertEqual(
            data_sweep.select_laws("daily-diff", current, previous, {law_id}),
            {law_id: "moved"},
        )


class WeeklyPruneTest(unittest.TestCase):
    """PR-B weekly prune: driver level (store level is in test_data_layer)."""

    def _seed_ten(self, root: Path) -> tuple[list[str], dict[str, str], dict[str, dict]]:
        ids = [f"r122RG{10000000 + i:08d}" for i in range(1, 11)]
        pages = {law_id: make_page(f"T{i}", f"sentence {i}。") for i, law_id in enumerate(ids, start=1)}
        index = {law_id: law_entry(law_id, title=f"T{i}") for i, law_id in enumerate(ids, start=1)}
        data_layer.store_sweep_laws(
            root,
            [
                {
                    "id": law_id,
                    "text": pages[law_id],
                    "wire_sha256": hashlib.sha256(pages[law_id].encode("utf-8")).hexdigest(),
                    "fetched_at": "2026-12-01T00:00:00+00:00",
                    "index_title": index[law_id]["title"],
                    "source_url": index[law_id]["url"],
                }
                for law_id in ids
            ],
            parser_commit="p1",
        )
        return ids, pages, index

    def test_weekly_prunes_index_absent_law_and_reports_pruned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            ids, pages, index = self._seed_ten(root)
            kept, doomed = ids[:9], ids[9]
            current = {law_id: index[law_id] for law_id in kept}
            report = data_sweep.run_sweep(
                current, {}, root, mode="weekly", parser_commit="p1", delay=0, fetch_fn=fake_fetch(pages)
            )
            self.assertEqual(report["counts"]["pruned"], 1)
            self.assertEqual(report["counts"]["unchanged"], 9)
            by_id = {entry["id"]: entry for entry in report["laws"]}
            self.assertEqual(by_id[doomed]["outcome"], "pruned")
            self.assertEqual(by_id[doomed]["reason"], "absent_from_index")
            self.assertFalse(report.get("prune_blocked"))
            self.assertFalse((root / "laws" / doomed).exists())
            self.assertEqual(sorted(data_layer.load_manifest(root)["laws"]), kept)
            self.assertEqual(data_layer.validate_data(root), [])

    def test_daily_diff_with_missing_id_does_not_prune(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            ids, pages, index = self._seed_ten(root)
            current = {law_id: index[law_id] for law_id in ids[:9]}
            calls: list[str] = []
            report = data_sweep.run_sweep(
                current,
                current,
                root,
                mode="daily-diff",
                parser_commit="p1",
                delay=0,
                fetch_fn=fake_fetch(pages, calls),
            )
            self.assertEqual(report["counts"]["pruned"], 0)
            self.assertEqual(calls, [])
            self.assertTrue((root / "laws" / ids[9] / "law.json").exists())
            self.assertEqual(sorted(data_layer.load_manifest(root)["laws"]), ids)
            self.assertEqual(data_layer.validate_data(root), [])

    def test_shrink_guard_blocks_prune_before_any_fetch(self) -> None:
        # Index at 50% of the corpus: blocked run, nothing fetched,
        # stored, or pruned.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            ids, pages, index = self._seed_ten(root)
            current = {law_id: index[law_id] for law_id in ids[:5]}
            calls: list[str] = []
            report = data_sweep.run_sweep(
                current, {}, root, mode="weekly", parser_commit="p1", delay=0, fetch_fn=fake_fetch(pages, calls)
            )
            self.assertTrue(report["prune_blocked"])
            self.assertEqual(report["shrink_guard"]["index_total"], 5)
            self.assertEqual(report["shrink_guard"]["manifest_count"], 10)
            self.assertEqual(report["counts"]["pruned"], 0)
            self.assertEqual(report["counts"]["stored"], 0)
            self.assertEqual(calls, [])
            self.assertEqual(sorted(data_layer.load_manifest(root)["laws"]), ids)
            for law_id in ids:
                self.assertTrue((root / "laws" / law_id / "law.json").exists())
            self.assertEqual(data_layer.validate_data(root), [])

    def test_shrink_guard_cli_exits_nonzero_and_writes_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            ids, _pages, index = self._seed_ten(root)

            def forbidden(url: str) -> tuple[str, str]:
                raise AssertionError("must not fetch when the shrink guard blocks")

            index_path = Path(tmp) / "latest.json"
            index_path.write_text(
                json.dumps({"laws": [index[law_id] for law_id in ids[:5]]}, ensure_ascii=False),
                encoding="utf-8",
            )
            coverage = Path(tmp) / "coverage.json"
            argv = [
                "data_sweep.py",
                "--mode", "weekly",
                "--index", str(index_path),
                "--data-root", str(root),
                "--coverage-report", str(coverage),
                "--delay", "0",
                "--parser-commit", "p1",
            ]
            with unittest.mock.patch.object(data_sweep, "fetch_text", forbidden), unittest.mock.patch.object(sys, "argv", argv):
                self.assertEqual(data_sweep.main(), 1)
            report = json.loads(coverage.read_text(encoding="utf-8"))
            self.assertTrue(report["prune_blocked"])
            self.assertEqual(report["counts"]["pruned"], 0)
            self.assertEqual(sorted(data_layer.load_manifest(root)["laws"]), ids)

    def test_pruned_law_is_gone_from_from_data_build(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "data"
            ids, pages, index = self._seed_ten(root)
            kept, doomed = ids[:9], ids[9]
            current = {law_id: index[law_id] for law_id in kept}
            data_sweep.run_sweep(current, {}, root, mode="weekly", parser_commit="p1", delay=0, fetch_fn=fake_fetch(pages))
            out = base / "site-data"
            argv = ["build_static_api.py", "--from-data", "--data-root", str(root), "--out", str(out), "--delay", "0"]

            def forbidden_fetch(url: str, timeout: int = 30):
                raise AssertionError(f"network fetch attempted in --from-data mode: {url}")

            with unittest.mock.patch.object(build_static_api, "fetch_text", forbidden_fetch), unittest.mock.patch.object(sys, "argv", argv):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    code = build_static_api.main()
            self.assertEqual(code, 0)
            health = json.loads((out / "api" / "health.json").read_text(encoding="utf-8"))
            self.assertEqual((health["law_count"], health["expected_count"]), (9, 9))
            self.assertTrue((out / "api" / "laws" / f"{kept[0]}.json").exists())
            self.assertFalse((out / "api" / "laws" / f"{doomed}.json").exists())
            index_doc = json.loads((out / "api" / "laws" / "index.json").read_text(encoding="utf-8"))
            listed = {entry["id"] for entry in index_doc["laws"]}
            self.assertNotIn(doomed, listed)


class SweepFailureTest(unittest.TestCase):
    def test_extraction_failure_in_coverage_and_nonzero_main_exit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            good_id, bad_id = "r122RG00000001", "r122RG00000002"
            pages = {
                good_id: make_page("Good", "good。"),
                bad_id: "<html><body><p>本文なし</p></body></html>",
            }
            index_path = Path(tmp) / "latest.json"
            index_path.write_text(
                json.dumps(
                    {
                        "menu_sha256": "menuhash",
                        "current_date": "令和8年6月26日",
                        "laws": [law_entry(good_id, "Good"), law_entry(bad_id, "Bad")],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            coverage = Path(tmp) / "coverage.json"
            argv = [
                "data_sweep.py",
                "--mode", "weekly",
                "--index", str(index_path),
                "--data-root", str(root),
                "--coverage-report", str(coverage),
                "--delay", "0",
                "--parser-commit", "p1",
            ]
            with unittest.mock.patch.object(data_sweep, "fetch_text", fake_fetch(pages)), unittest.mock.patch.object(
                sys, "argv", argv
            ):
                exit_code = data_sweep.main()
            self.assertEqual(exit_code, 1)
            report = json.loads(coverage.read_text(encoding="utf-8"))
            self.assertEqual(report["counts"]["failed"], 1)
            self.assertEqual(report["counts"]["stored"], 1)
            by_id = {entry["id"]: entry for entry in report["laws"]}
            self.assertEqual(by_id[good_id]["outcome"], "stored")
            self.assertEqual(by_id[bad_id]["outcome"], "failed")
            self.assertEqual(by_id[bad_id]["reason"], "primary_missing")
            self.assertEqual(data_layer.validate_data(root), [])
            self.assertTrue((root / "laws" / good_id / "law.json").exists())
            self.assertFalse((root / "laws" / bad_id).exists())

    def test_fetch_failure_is_collected_and_rest_stored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            ok_id, boom_id = "r122RG00000001", "r122RG00000002"
            pages = {ok_id: make_page("Ok", "ok。"), boom_id: make_page("Boom", "boom。")}
            index = {law_id: law_entry(law_id) for law_id in pages}
            report = data_sweep.run_sweep(
                index,
                {},
                root,
                mode="weekly",
                parser_commit="p1",
                delay=0,
                fetch_fn=fake_fetch(pages, fail_ids={boom_id}),
            )
            by_id = {entry["id"]: entry for entry in report["laws"]}
            self.assertEqual(by_id[ok_id]["outcome"], "stored")
            self.assertEqual(by_id[boom_id]["outcome"], "failed")
            self.assertIn("fetch boom", by_id[boom_id]["reason"])
            self.assertEqual(report["counts"]["failed"], 1)
            self.assertEqual(data_layer.validate_data(root), [])


class ParserCommitAndCliTest(unittest.TestCase):
    def test_git_head_commit_uses_rev_parse(self) -> None:
        completed = subprocess.CompletedProcess(args=["git"], returncode=0, stdout="ABCDEF1234567890\n", stderr="")
        with unittest.mock.patch.object(data_sweep.subprocess, "run", return_value=completed) as run:
            sha = data_sweep.git_head_commit(Path("/some/repo"))
        # Normalized only by strip: case is preserved verbatim from git.
        self.assertEqual(sha, "ABCDEF1234567890")
        self.assertEqual(run.call_args[0][0][:1], ["git"])
        self.assertIn("rev-parse", run.call_args[0][0])

    def test_git_head_commit_failure_is_named(self) -> None:
        with unittest.mock.patch.object(
            data_sweep.subprocess,
            "run",
            side_effect=subprocess.CalledProcessError(128, "git"),
        ):
            with self.assertRaises(RuntimeError):
                data_sweep.git_head_commit(Path("/some/repo"))

    def test_cli_defaults_match_full_build_delay_and_weekly_mode(self) -> None:
        args = data_sweep.build_parser().parse_args(["--coverage-report", "c.json"])
        self.assertEqual(args.delay, 0.35)
        self.assertEqual(args.mode, "weekly")
        self.assertEqual(args.index, "data/status/latest.json")

    def test_cli_weekly_success_writes_coverage_and_returns_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            pages = {"r122RG00000001": make_page("Solo", "solo。")}
            index_path = Path(tmp) / "latest.json"
            index_path.write_text(
                json.dumps({"laws": [law_entry("r122RG00000001", "Solo")]}, ensure_ascii=False),
                encoding="utf-8",
            )
            coverage = Path(tmp) / "coverage.json"
            argv = [
                "data_sweep.py",
                "--index", str(index_path),
                "--data-root", str(root),
                "--coverage-report", str(coverage),
                "--delay", "0",
                "--parser-commit", "deadbee",
            ]
            with unittest.mock.patch.object(data_sweep, "fetch_text", fake_fetch(pages)), unittest.mock.patch.object(
                sys, "argv", argv
            ):
                self.assertEqual(data_sweep.main(), 0)
            report = json.loads(coverage.read_text(encoding="utf-8"))
            self.assertEqual(report["parser_commit"], "deadbee")
            self.assertEqual(report["counts"]["stored"], 1)
            self.assertEqual(report["laws"][0]["id"], "r122RG00000001")
            manifest = data_layer.load_manifest(root)
            self.assertEqual(manifest["parser_commit"], "deadbee")
            entry = manifest["laws"]["r122RG00000001"]
            self.assertTrue(entry["fetched_at"])  # real per-law fetch time
            self.assertEqual(entry["wire_sha256"], hashlib.sha256(pages["r122RG00000001"].encode("utf-8")).hexdigest())

    def test_cli_empty_index_is_usage_error_before_fetch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            index_path = Path(tmp) / "latest.json"
            index_path.write_text(json.dumps({"laws": []}), encoding="utf-8")
            argv = [
                "data_sweep.py",
                "--index", str(index_path),
                "--data-root", str(Path(tmp) / "data"),
                "--coverage-report", str(Path(tmp) / "c.json"),
                "--delay", "0",
                "--parser-commit", "p1",
            ]

            def forbidden(url: str) -> tuple[str, str]:
                raise AssertionError("must not fetch")

            with unittest.mock.patch.object(data_sweep, "fetch_text", forbidden), unittest.mock.patch.object(sys, "argv", argv):
                self.assertEqual(data_sweep.main(), 2)


if __name__ == "__main__":
    unittest.main()
