import copy
import hashlib
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import build_static_api
import data_layer


def make_page(title: str, sentence: str) -> str:
    # Synthetic page shaped like the real anatomy recorded in
    # DESIGN-d1-amendment.md: head/title + chrome, primary body,
    # secondary (h2 + datenumber), tab-area TOC, shoshi block
    # (taikei span + history table), duplicate main_rules rendering.
    # The *-marker strings live only in regions that must be excluded
    # from the stored body layer.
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


def fetch_for(law_id: str, text: str, *, wire_sha256: str | None = None, title: str = "条例", fetched_at: str = "2026-12-01T00:00:00+00:00") -> dict:
    return {
        "id": law_id,
        "text": text,
        "wire_sha256": wire_sha256 or hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "source_url": f"https://example.invalid/reiki_honbun/{law_id}.html",
        "index_title": title,
        "fetched_at": fetched_at,
    }


class StoreTest(unittest.TestCase):
    def test_store_writes_source_canonical_json_and_manifest_tuple(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            text_a = make_page("条例A", "本文Aである。")
            text_b = make_page("条例B", "本文Bである。")
            report = data_layer.store_laws(
                root,
                [
                    fetch_for("r122RG00000001", text_a, wire_sha256="wire-a", title="条例A", fetched_at="2026-12-01T01:00:00+00:00"),
                    fetch_for("r122RG00000002", text_b, wire_sha256="wire-b", title="条例B", fetched_at="2026-12-02T01:00:00+00:00"),
                ],
                parser_commit="abc1234",
                menu_sha256="menuhash",
                content_current_date="令和8年6月26日",
            )
            self.assertEqual(report, {"stored": ["r122RG00000001", "r122RG00000002"], "failed": []})
            manifest = data_layer.load_manifest(root)
            self.assertEqual(manifest["schema_version"], 1)
            self.assertEqual(manifest["parser_commit"], "abc1234")
            self.assertEqual(manifest["generated_from"]["menu_sha256"], "menuhash")
            self.assertEqual(manifest["generated_from"]["content_current_date"], "令和8年6月26日")
            self.assertEqual(manifest["generated_from"]["law_count"], 2)
            self.assertEqual(manifest["fetched_at_range"]["earliest"], "2026-12-01T01:00:00+00:00")
            self.assertEqual(manifest["fetched_at_range"]["latest"], "2026-12-02T01:00:00+00:00")

            entry = manifest["laws"]["r122RG00000001"]
            layer_a = data_layer.extract_body_layer(text_a)
            self.assertEqual(entry["source_sha256"], hashlib.sha256(layer_a.encode("utf-8")).hexdigest())
            self.assertNotEqual(entry["source_sha256"], hashlib.sha256(text_a.encode("utf-8")).hexdigest())
            self.assertEqual(entry["wire_sha256"], "wire-a")
            self.assertEqual(entry["fetched_at"], "2026-12-01T01:00:00+00:00")
            self.assertEqual(entry["index_title"], "条例A")
            self.assertTrue(entry["source_url"].endswith("/r122RG00000001.html"))
            self.assertEqual(manifest["attribution"]["source_name"], "東松島市例規集")
            self.assertEqual(manifest["attribution"]["content_current_date"], "令和8年6月26日")
            # M2: the stored entry records the extraction outcome.
            self.assertEqual(entry["extraction"], {"status": "stored", "scope": "body_layer", "reason": ""})

            stored_text = (root / "laws" / "r122RG00000001" / "source.html").read_text(encoding="utf-8")
            self.assertEqual(stored_text, layer_a)
            for excluded in ("head-title-marker", "chrome-marker", "toc-marker", "duplicate-marker", "taikei-item", "shoshi-inf"):
                self.assertNotIn(excluded, stored_text)
            law = json.loads((root / "laws" / "r122RG00000001" / "law.json").read_text(encoding="utf-8"))
            self.assertEqual(law["text_sha256"], entry["text_sha256"])
            self.assertEqual(law["title"], "条例A")
            # law.json is still parsed from the full page: dates, number,
            # classification and history all come through at store time.
            self.assertEqual(law["enacted_date"], "令和7年4月1日")
            self.assertEqual(law["ordinance_number"], "条例第1号")
            self.assertEqual(law["classification"], "第1編 総規")
            self.assertEqual(law["history"], [{"date": "令和7年4月1日", "number": "条例第1号"}])
            for field in data_layer.VOLATILE_FIELDS:
                self.assertNotIn(field, law)
            self.assertIn("plain_text", law)

    def test_store_merges_then_replace_prunes_deletions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            data_layer.store_laws(root, [fetch_for("r122RG00000001", make_page("A", "a。")), fetch_for("r122RG00000002", make_page("B", "b。"))], parser_commit="p1")
            data_layer.store_law(root, fetch_for("r122RG00000001", make_page("A", "a改。")), parser_commit="p1")
            manifest = data_layer.load_manifest(root)
            self.assertEqual(sorted(manifest["laws"]), ["r122RG00000001", "r122RG00000002"])

            report = data_layer.store_laws(root, [fetch_for("r122RG00000001", make_page("A", "a改。"))], parser_commit="p1", replace=True)
            self.assertEqual(report, {"stored": ["r122RG00000001"], "failed": []})
            manifest = data_layer.load_manifest(root)
            self.assertEqual(sorted(manifest["laws"]), ["r122RG00000001"])
            self.assertFalse((root / "laws" / "r122RG00000002").exists())

    def test_remove_law_and_invalid_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            data_layer.store_laws(root, [fetch_for("r122RG00000001", make_page("A", "a。"))])
            self.assertTrue(data_layer.remove_law(root, "r122RG00000001"))
            self.assertFalse(data_layer.remove_law(root, "r122RG00000001"))
            self.assertEqual(data_layer.load_manifest(root)["laws"], {})
            # Single-law store still raises; the batch path records the
            # invalid id as a per-law failure instead of aborting (M3).
            with self.assertRaises(ValueError):
                data_layer.store_law(root, fetch_for("BAD", make_page("A", "a。")))
            report = data_layer.store_laws(root, [fetch_for("BAD", make_page("A", "a。"))], parser_commit="p1")
            self.assertEqual(report["stored"], [])
            self.assertEqual(report["failed"][0]["id"], "BAD")
            self.assertIn("invalid law id", report["failed"][0]["reason"])
            self.assertEqual(data_layer.validate_data(root), [])

    def test_extraction_failure_writes_nothing_for_the_law(self) -> None:
        cases = (
            ("primary_missing", "<html><body><p>本文なし</p></body></html>"),
            (
                "secondary_missing",
                '<html><body><div id="primary"><p>第1条　本文。</p></div><!-- /本文 -->'
                '<div class="tab-area">目次</div></body></html>',
            ),
            (
                "secondary_unbalanced",
                '<html><body><div id="primary"><p>第1条　本文。</p></div><!-- /本文 -->'
                '<div class="secondary"><h2 class="heading-lv2A">題</h2></body></html>',
            ),
        )
        for reason, page in cases:
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "data"
                with self.assertRaises(data_layer.BodyLayerExtractionError) as caught:
                    data_layer.store_law(root, fetch_for("r122RG00000001", page))
                self.assertEqual(str(caught.exception), f"body_layer_extraction_failed:r122RG00000001:{reason}")
                self.assertEqual(caught.exception.reason, reason)
                self.assertIn(reason, data_layer.BODY_LAYER_EXTRACTION_REASONS)
                self.assertFalse((root / "laws" / "r122RG00000001").exists())
                self.assertFalse((root / "manifest.json").exists())

    def test_unclosed_secondary_with_wrapper_close_stores_head_slice(self) -> None:
        # F1 review probe shape at the store layer, re-judged under the
        # corrected anatomy (2026-12-23): the secondary's final </div>
        # is removed and a layout wrapper close balances the depth
        # scan. By div-depth alone that is indistinguishable from the
        # real container secondary, but the head-slice rule stores
        # only primary + [candidate.start, first tab-area/landmark),
        # which is exactly the correct h2+datenumber head, so the law
        # stores and no swallowed region enters source.html. The
        # truly-no-close shape still stores nothing (see
        # test_extraction_failure_writes_nothing_for_the_law).
        page = make_page("A", "a。")
        page = page.replace("<body>", '<body><div id="layout-wrapper">', 1)
        page = page.replace('</p></div></div><div class="tab-area">', '</p></div><div class="tab-area">', 1)
        page = page.replace("</body></html>", "</div></body></html>", 1)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            data_layer.store_law(root, fetch_for("r122RG00000001", page), parser_commit="p1")
            stored = (root / "laws" / "r122RG00000001" / "source.html").read_text(encoding="utf-8")
            self.assertEqual(stored, data_layer.extract_body_layer(page))
            for excluded in ("toc-marker", "duplicate-marker", "taikei-item", "shoshi-inf", "main_rules"):
                self.assertNotIn(excluded, stored)
            self.assertIn("heading-lv2A", stored)
            self.assertIn("datenumber-area", stored)
            # law.json still comes from the full page at store time.
            law = json.loads((root / "laws" / "r122RG00000001" / "law.json").read_text(encoding="utf-8"))
            self.assertEqual(law["classification"], "第1編 総規")
            self.assertEqual(law["history"], [{"date": "令和7年4月1日", "number": "条例第1号"}])
            self.assertEqual(data_layer.validate_data(root), [])

    def test_batch_probe_i_fresh_root_ok_then_bad_stays_consistent(self) -> None:
        # Review probe I shape: fresh root, [ok, bad].
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            good = make_page("A", "a。")
            bad = "<html><body><p>本文なし</p></body></html>"
            report = data_layer.store_laws(
                root,
                [fetch_for("r122RG00000001", good), fetch_for("r122RG00000002", bad)],
                parser_commit="p1",
            )
            self.assertEqual(report["stored"], ["r122RG00000001"])
            self.assertEqual(report["failed"], [{"id": "r122RG00000002", "reason": "primary_missing"}])
            self.assertIn(report["failed"][0]["reason"], data_layer.BODY_LAYER_EXTRACTION_REASONS)
            self.assertEqual(data_layer.validate_data(root), [])
            self.assertEqual(sorted(data_layer.load_manifest(root)["laws"]), ["r122RG00000001"])
            self.assertTrue((root / "laws" / "r122RG00000001" / "law.json").exists())
            self.assertFalse((root / "laws" / "r122RG00000002").exists())

    def test_batch_probe_j_existing_data_changed_ok_then_bad_stays_consistent(self) -> None:
        # Review probe J shape: existing data, [changed-ok, bad].
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            data_layer.store_laws(root, [fetch_for("r122RG00000001", make_page("A", "a。"))], parser_commit="p1")
            changed = make_page("A", "a改。")
            bad = "<html><body><p>本文なし</p></body></html>"
            report = data_layer.store_laws(
                root,
                [fetch_for("r122RG00000001", changed), fetch_for("r122RG00000002", bad)],
                parser_commit="p1",
            )
            self.assertEqual(report["stored"], ["r122RG00000001"])
            self.assertEqual(report["failed"], [{"id": "r122RG00000002", "reason": "primary_missing"}])
            self.assertEqual(data_layer.validate_data(root), [])
            # No manifest<->file mismatch: entry hashes match the new files.
            entry = data_layer.load_manifest(root)["laws"]["r122RG00000001"]
            directory = root / "laws" / "r122RG00000001"
            self.assertEqual(entry["source_sha256"], hashlib.sha256((directory / "source.html").read_bytes()).hexdigest())
            law = json.loads((directory / "law.json").read_text(encoding="utf-8"))
            self.assertEqual(entry["text_sha256"], law["text_sha256"])
            self.assertIn("a改。", law["plain_text"])
            self.assertFalse((root / "laws" / "r122RG00000002").exists())

    def test_batch_replace_with_failure_prunes_stale_laws_and_stays_consistent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            data_layer.store_laws(
                root,
                [fetch_for("r122RG00000001", make_page("A", "a。")), fetch_for("r122RG00000002", make_page("B", "b。"))],
                parser_commit="p1",
            )
            bad = "<html><body><p>本文なし</p></body></html>"
            report = data_layer.store_laws(
                root,
                [fetch_for("r122RG00000001", make_page("A", "a改。")), fetch_for("r122RG00000003", bad)],
                parser_commit="p1",
                replace=True,
            )
            self.assertEqual(report["stored"], ["r122RG00000001"])
            self.assertEqual(report["failed"], [{"id": "r122RG00000003", "reason": "primary_missing"}])
            self.assertEqual(data_layer.validate_data(root), [])
            self.assertEqual(sorted(data_layer.load_manifest(root)["laws"]), ["r122RG00000001"])
            self.assertFalse((root / "laws" / "r122RG00000002").exists())
            self.assertFalse((root / "laws" / "r122RG00000003").exists())


class SweepStoreTest(unittest.TestCase):
    def test_unchanged_law_is_untouched_byte_for_byte_including_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            page = make_page("A", "a。")
            first = fetch_for("r122RG00000001", page, wire_sha256="wire-1", title="A", fetched_at="2026-12-01T01:00:00+00:00")
            report = data_layer.store_sweep_laws(root, [first], parser_commit="p1")
            self.assertEqual(report["stored"], ["r122RG00000001"])
            self.assertEqual(report["unchanged"], [])
            self.assertEqual(report["counts"], {"stored": 1, "unchanged": 0, "pruned": 0, "failed": 0})
            law_dir = root / "laws" / "r122RG00000001"
            before = {
                "manifest": (root / "manifest.json").read_bytes(),
                "source": (law_dir / "source.html").read_bytes(),
                "law": (law_dir / "law.json").read_bytes(),
            }
            # Identical content, later real fetch time, even a new parser
            # commit: nothing may churn (no fetched_at update, no save).
            again = fetch_for("r122RG00000001", page, wire_sha256="wire-1", title="A", fetched_at="2026-12-08T01:00:00+00:00")
            report = data_layer.store_sweep_laws(root, [again], parser_commit="p2-newer")
            self.assertEqual(report["stored"], [])
            self.assertEqual(report["unchanged"], ["r122RG00000001"])
            self.assertEqual(report["failed"], [])
            self.assertEqual((root / "manifest.json").read_bytes(), before["manifest"])
            self.assertEqual((law_dir / "source.html").read_bytes(), before["source"])
            self.assertEqual((law_dir / "law.json").read_bytes(), before["law"])
            entry = data_layer.load_manifest(root)["laws"]["r122RG00000001"]
            self.assertEqual(entry["fetched_at"], "2026-12-01T01:00:00+00:00")
            self.assertEqual(data_layer.load_manifest(root)["parser_commit"], "p1")

    def test_mixed_batch_stores_only_the_changed_law(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            data_layer.store_sweep_laws(
                root,
                [fetch_for("r122RG00000001", make_page("A", "a。"), wire_sha256="w1", fetched_at="2026-12-01T00:00:00+00:00")],
                parser_commit="p1",
            )
            report = data_layer.store_sweep_laws(
                root,
                [
                    fetch_for("r122RG00000001", make_page("A", "a。"), wire_sha256="w1", fetched_at="2026-12-08T00:00:00+00:00"),
                    fetch_for("r122RG00000002", make_page("B", "b。"), wire_sha256="w2", fetched_at="2026-12-08T00:00:00+00:00"),
                ],
                parser_commit="p1",
            )
            self.assertEqual(report["stored"], ["r122RG00000002"])
            self.assertEqual(report["unchanged"], ["r122RG00000001"])
            self.assertEqual(report["failed"], [])
            manifest = data_layer.load_manifest(root)
            self.assertEqual(manifest["laws"]["r122RG00000001"]["fetched_at"], "2026-12-01T00:00:00+00:00")
            self.assertEqual(sorted(manifest["laws"]), ["r122RG00000001", "r122RG00000002"])
            self.assertEqual(data_layer.validate_data(root), [])

    def test_source_only_churn_stores(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            page = make_page("A", "a。")
            data_layer.store_sweep_laws(root, [fetch_for("r122RG00000001", page, wire_sha256="w1")], parser_commit="p1")
            old_entry = dict(data_layer.load_manifest(root)["laws"]["r122RG00000001"])
            # Layer-internal markup change that cannot change parsed text:
            # source_sha256 moves, text_sha256 does not -- cosmetic churn.
            churned = page.replace("<p>(趣旨)</p>", '<p class="note">(趣旨)</p>')
            self.assertNotEqual(churned, page)
            report = data_layer.store_sweep_laws(
                root,
                [fetch_for("r122RG00000001", churned, wire_sha256="w2", fetched_at="2026-12-08T00:00:00+00:00")],
                parser_commit="p1",
            )
            self.assertEqual(report["stored"], ["r122RG00000001"])
            self.assertEqual(report["unchanged"], [])
            new_entry = data_layer.load_manifest(root)["laws"]["r122RG00000001"]
            self.assertNotEqual(new_entry["source_sha256"], old_entry["source_sha256"])
            self.assertEqual(new_entry["text_sha256"], old_entry["text_sha256"])
            self.assertEqual(new_entry["wire_sha256"], "w2")
            self.assertEqual(data_layer.validate_data(root), [])

    def test_text_revision_stores(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            data_layer.store_sweep_laws(root, [fetch_for("r122RG00000001", make_page("A", "a。"), wire_sha256="w1")], parser_commit="p1")
            old_entry = dict(data_layer.load_manifest(root)["laws"]["r122RG00000001"])
            report = data_layer.store_sweep_laws(
                root,
                [fetch_for("r122RG00000001", make_page("A", "a改。"), wire_sha256="w2")],
                parser_commit="p1",
            )
            self.assertEqual(report["stored"], ["r122RG00000001"])
            new_entry = data_layer.load_manifest(root)["laws"]["r122RG00000001"]
            self.assertNotEqual(new_entry["text_sha256"], old_entry["text_sha256"])
            self.assertNotEqual(new_entry["source_sha256"], old_entry["source_sha256"])
            self.assertEqual(data_layer.validate_data(root), [])

    def test_wire_only_change_records_new_wire_and_counts_as_stored(self) -> None:
        # D4 hash-pair decision (documented on store_sweep_laws): a
        # wire-only change is recorded -- new wire_sha256 + real
        # fetched_at land in the manifest entry and the law reports as
        # stored -- because wire_sha256 is a fetch-time record and a
        # stale value would keep the sweep filter permanently dirty.
        # In this chrome-only case source/text identity is unchanged
        # and nothing parsed changes, so the rewritten law files are
        # byte-identical and the commit diff is manifest-only (the
        # apparatus case below is the exception F1 records).
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            page = make_page("A", "a。")
            data_layer.store_sweep_laws(
                root,
                [fetch_for("r122RG00000001", page, wire_sha256="w1", fetched_at="2026-12-01T00:00:00+00:00")],
                parser_commit="p1",
            )
            old_entry = dict(data_layer.load_manifest(root)["laws"]["r122RG00000001"])
            law_dir = root / "laws" / "r122RG00000001"
            before_source = (law_dir / "source.html").read_bytes()
            before_law = (law_dir / "law.json").read_bytes()
            # Chrome outside the stored body layer: excluded from the
            # layer and from the parsed text, so only the wire differs.
            wire_page = page.replace("chrome-marker", "chrome-marker-v2")
            report = data_layer.store_sweep_laws(
                root,
                [fetch_for("r122RG00000001", wire_page, wire_sha256="w2", fetched_at="2026-12-08T00:00:00+00:00")],
                parser_commit="p1",
            )
            self.assertEqual(report["stored"], ["r122RG00000001"])
            self.assertEqual(report["unchanged"], [])
            new_entry = data_layer.load_manifest(root)["laws"]["r122RG00000001"]
            self.assertEqual(new_entry["wire_sha256"], "w2")
            self.assertEqual(new_entry["source_sha256"], old_entry["source_sha256"])
            self.assertEqual(new_entry["text_sha256"], old_entry["text_sha256"])
            self.assertEqual(new_entry["fetched_at"], "2026-12-08T00:00:00+00:00")
            self.assertEqual((law_dir / "source.html").read_bytes(), before_source)
            self.assertEqual((law_dir / "law.json").read_bytes(), before_law)
            self.assertEqual(data_layer.validate_data(root), [])
            # And the recorded wire makes the next identical sweep clean.
            report = data_layer.store_sweep_laws(
                root,
                [fetch_for("r122RG00000001", wire_page, wire_sha256="w2", fetched_at="2026-12-15T00:00:00+00:00")],
                parser_commit="p1",
            )
            self.assertEqual(report["unchanged"], ["r122RG00000001"])
            # Apparatus case (F1): a wire change inside the taikei span
            # of the unstored 書誌情報 block is still wire-only for the
            # layer/text identity, but the full-page parse picks it up
            # as the fetch-recorded classification, so law.json changes
            # while source.html stays byte-identical.
            apparatus_page = wire_page.replace(
                '<span class="taikei-item">第1編 総規</span>',
                '<span class="taikei-item">第2編 消防</span>',
            )
            self.assertNotEqual(apparatus_page, wire_page)
            before_classification = json.loads((law_dir / "law.json").read_text(encoding="utf-8"))["classification"]
            self.assertEqual(before_classification, "第1編 総規")
            report = data_layer.store_sweep_laws(
                root,
                [fetch_for("r122RG00000001", apparatus_page, wire_sha256="w3", fetched_at="2026-12-22T00:00:00+00:00")],
                parser_commit="p1",
            )
            self.assertEqual(report["stored"], ["r122RG00000001"])
            self.assertEqual(report["unchanged"], [])
            self.assertEqual(report["failed"], [])
            apparatus_entry = data_layer.load_manifest(root)["laws"]["r122RG00000001"]
            self.assertEqual(apparatus_entry["wire_sha256"], "w3")
            self.assertEqual(apparatus_entry["source_sha256"], old_entry["source_sha256"])
            self.assertEqual(apparatus_entry["text_sha256"], old_entry["text_sha256"])
            self.assertEqual((law_dir / "source.html").read_bytes(), before_source)
            self.assertNotEqual((law_dir / "law.json").read_bytes(), before_law)
            self.assertEqual(
                json.loads((law_dir / "law.json").read_text(encoding="utf-8"))["classification"],
                "第2編 消防",
            )
            self.assertEqual(data_layer.validate_data(root), [])
            # And the recorded apparatus wire makes the next identical
            # sweep clean too.
            report = data_layer.store_sweep_laws(
                root,
                [fetch_for("r122RG00000001", apparatus_page, wire_sha256="w3", fetched_at="2026-12-29T00:00:00+00:00")],
                parser_commit="p1",
            )
            self.assertEqual(report["stored"], [])
            self.assertEqual(report["unchanged"], ["r122RG00000001"])

    def test_extraction_failure_keeps_previous_version_and_batch_continues(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            good = make_page("A", "a。")
            data_layer.store_sweep_laws(root, [fetch_for("r122RG00000001", good, wire_sha256="w1")], parser_commit="p1")
            old_entry = dict(data_layer.load_manifest(root)["laws"]["r122RG00000001"])
            bad = "<html><body><p>本文なし</p></body></html>"
            report = data_layer.store_sweep_laws(
                root,
                [
                    fetch_for("r122RG00000001", bad, wire_sha256="wbad"),
                    fetch_for("r122RG00000002", make_page("B", "b。"), wire_sha256="w2"),
                ],
                parser_commit="p1",
            )
            self.assertEqual(report["failed"], [{"id": "r122RG00000001", "reason": "primary_missing"}])
            self.assertEqual(report["stored"], ["r122RG00000002"])
            self.assertEqual(data_layer.load_manifest(root)["laws"]["r122RG00000001"], old_entry)
            self.assertEqual(data_layer.validate_data(root), [])

    def test_missing_stored_files_are_healed_not_reported_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            page = make_page("A", "a。")
            fetch = fetch_for("r122RG00000001", page, wire_sha256="w1")
            data_layer.store_sweep_laws(root, [fetch], parser_commit="p1")
            (root / "laws" / "r122RG00000001" / "source.html").unlink()
            report = data_layer.store_sweep_laws(root, [dict(fetch)], parser_commit="p1")
            self.assertEqual(report["stored"], ["r122RG00000001"])
            self.assertEqual(report["unchanged"], [])
            self.assertEqual(data_layer.validate_data(root), [])
            # Same healing when only law.json is gone (manifest entry
            # and source.html intact).
            (root / "laws" / "r122RG00000001" / "law.json").unlink()
            self.assertTrue((root / "laws" / "r122RG00000001" / "source.html").exists())
            self.assertIn("r122RG00000001", data_layer.load_manifest(root)["laws"])
            report = data_layer.store_sweep_laws(root, [dict(fetch)], parser_commit="p1")
            self.assertEqual(report["stored"], ["r122RG00000001"])
            self.assertEqual(report["unchanged"], [])
            self.assertEqual(report["failed"], [])
            self.assertTrue((root / "laws" / "r122RG00000001" / "law.json").exists())
            self.assertEqual(data_layer.validate_data(root), [])


    def _seed_ten_laws(self, root: Path) -> list[str]:
        ids = [f"r122RG{10000000 + i:08d}" for i in range(1, 11)]
        data_layer.store_sweep_laws(
            root,
            [fetch_for(law_id, make_page(f"T{i}", f"sentence {i}。"), title=f"T{i}") for i, law_id in enumerate(ids, start=1)],
            parser_commit="p1",
        )
        return ids

    def test_weekly_prune_removes_absent_files_and_entry_and_validates(self) -> None:
        # PR-B: prune_index_ids is the freshly collected full index;
        # the one absent law (id 10 of 10, exactly the 90% guard
        # boundary) leaves files + entry, the rest stay untouched, and
        # validation -- including the previous-manifest count-drop
        # guard -- is clean (drop is 10%, not over the limit).
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            ids = self._seed_ten_laws(root)
            previous = data_layer.load_manifest(root)
            kept = ids[:9]
            doomed = ids[9]
            report = data_layer.store_sweep_laws(
                root,
                [],
                parser_commit="p1",
                prune_index_ids=kept,
            )
            self.assertEqual(report["pruned"], [doomed])
            self.assertEqual(report["counts"], {"stored": 0, "unchanged": 0, "pruned": 1, "failed": 0})
            self.assertFalse((root / "laws" / doomed).exists())
            self.assertEqual(sorted(data_layer.load_manifest(root)["laws"]), kept)
            for law_id in kept:
                self.assertTrue((root / "laws" / law_id / "law.json").exists())
            self.assertEqual(data_layer.validate_data(root), [])
            self.assertEqual(data_layer.validate_data(root, previous_manifest=previous), [])

    def test_prune_only_week_keeps_provenance_header(self) -> None:
        # L1: a prune-only week (stored=0) must not rewrite the
        # provenance header -- parser_commit and the generated_from
        # menu/date stay byte-identical even under a newer parser /
        # newer menu, exactly like the all-unchanged case. Only the
        # derived law_count (which validate checks against the
        # entries) moves, the pruned entry/dir are gone, and the
        # post-prune tree validates clean.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            ids = [f"r122RG{10000000 + i:08d}" for i in range(1, 11)]
            data_layer.store_sweep_laws(
                root,
                [fetch_for(law_id, make_page(f"T{i}", f"sentence {i}。"), title=f"T{i}") for i, law_id in enumerate(ids, start=1)],
                parser_commit="p1",
                menu_sha256="m1",
                content_current_date="2026-12-01",
            )
            before = data_layer.load_manifest(root)
            self.assertEqual(before["parser_commit"], "p1")
            self.assertEqual(before["generated_from"]["menu_sha256"], "m1")
            self.assertEqual(before["generated_from"]["content_current_date"], "2026-12-01")
            kept = ids[:9]
            doomed = ids[9]
            report = data_layer.store_sweep_laws(
                root,
                [],
                parser_commit="p2-newer",
                prune_index_ids=kept,
                menu_sha256="m2",
                content_current_date="2026-12-02",
            )
            self.assertEqual(report["counts"], {"stored": 0, "unchanged": 0, "pruned": 1, "failed": 0})
            self.assertEqual(report["pruned"], [doomed])
            self.assertFalse((root / "laws" / doomed).exists())
            after = data_layer.load_manifest(root)
            self.assertEqual(sorted(after["laws"]), kept)
            # Provenance header unchanged...
            self.assertEqual(after["parser_commit"], "p1")
            self.assertEqual(after["generated_from"]["menu_sha256"], "m1")
            self.assertEqual(after["generated_from"]["content_current_date"], "2026-12-01")
            self.assertEqual(after["attribution"]["content_current_date"], "2026-12-01")
            # ...while the derived count tracks the remaining entries.
            self.assertEqual(after["generated_from"]["law_count"], 9)
            self.assertEqual(after["fetched_at_range"], before["fetched_at_range"])
            self.assertEqual(data_layer.validate_data(root), [])
            self.assertEqual(data_layer.validate_data(root, previous_manifest=before), [])

    def test_without_prune_index_ids_nothing_is_pruned(self) -> None:
        # Default (daily-diff / merge-only) behaviour is unchanged: an
        # absent-from-batch law is kept.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            ids = self._seed_ten_laws(root)
            report = data_layer.store_sweep_laws(root, [], parser_commit="p1")
            self.assertEqual(report["pruned"], [])
            self.assertEqual(report["counts"]["pruned"], 0)
            self.assertEqual(sorted(data_layer.load_manifest(root)["laws"]), ids)

    def test_shrink_guard_refuses_before_any_write(self) -> None:
        # An index at 50% of the corpus is a truncated crawl: the
        # store raises before writing anything -- no prune, and not
        # even a genuinely changed present law is stored.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            ids = self._seed_ten_laws(root)
            before = (root / "manifest.json").read_bytes()
            changed = fetch_for(ids[0], make_page("T1", "changed sentence。"), title="T1")
            with self.assertRaises(data_layer.SweepShrinkGuardError) as ctx:
                data_layer.store_sweep_laws(
                    root,
                    [changed],
                    parser_commit="p2",
                    prune_index_ids=ids[:5],
                )
            self.assertEqual((ctx.exception.index_total, ctx.exception.manifest_count), (5, 10))
            self.assertEqual((root / "manifest.json").read_bytes(), before)
            self.assertEqual(sorted(data_layer.load_manifest(root)["laws"]), ids)
            for law_id in ids:
                self.assertTrue((root / "laws" / law_id / "law.json").exists())
            self.assertEqual(data_layer.validate_data(root), [])

    def test_shrink_guard_threshold_is_complementary_to_drop_limit(self) -> None:
        # PR-B reconciliation: PRUNE_SHRINK_THRESHOLD == 1 - drop limit,
        # so guard-passing attested prunes cannot trip validate's
        # count-drop guard (unattested drops still do).
        self.assertAlmostEqual(data_layer.PRUNE_SHRINK_THRESHOLD, 1.0 - data_layer.COVERAGE_DROP_LIMIT)
        self.assertTrue(data_layer.prune_shrink_guard_tripped(89, 100))
        self.assertFalse(data_layer.prune_shrink_guard_tripped(90, 100))
        self.assertFalse(data_layer.prune_shrink_guard_tripped(0, 0))


class DiffTest(unittest.TestCase):
    def entry(self, **kw: str) -> dict:
        base = {"source_sha256": "s", "wire_sha256": "w", "text_sha256": "t", "index_title": "旧題", "source_url": "https://example.invalid/1.html", "fetched_at": "2026-12-01T00:00:00+00:00"}
        base.update(kw)
        return base

    def test_all_six_classifications(self) -> None:
        old = {"parser_commit": "p1", "schema_version": 1, "laws": {
            "r122RG00000001": self.entry(),
            "r122RG00000002": self.entry(),
            "r122RG00000003": self.entry(),
            "r122RG00000004": self.entry(),
            "r122RG00000005": self.entry(),
        }}
        new = {"parser_commit": "p2", "schema_version": 1, "laws": {
            "r122RG00000001": self.entry(),
            "r122RG00000002": self.entry(source_sha256="s2", wire_sha256="w2"),
            "r122RG00000003": self.entry(source_sha256="s3", wire_sha256="w3", text_sha256="t3"),
            "r122RG00000004": self.entry(index_title="新題"),
            "r122RG00000006": self.entry(),
        }}
        report = data_layer.diff_manifests(old, new)
        self.assertEqual(report["counts"], {"unchanged": 1, "source_only_churn": 1, "text_revision": 1, "added": 1, "deleted": 1, "retitled": 1})
        self.assertEqual(report["laws"]["r122RG00000002"]["classification"], "source_only_churn")
        self.assertTrue(report["laws"]["r122RG00000002"]["source_changed"])
        self.assertFalse(report["laws"]["r122RG00000002"]["text_changed"])
        self.assertTrue(report["laws"]["r122RG00000004"]["retitled"])
        self.assertEqual(report["laws"]["r122RG00000004"]["new_index_title"], "新題")
        self.assertTrue(report["parser_commit_changed"])

    def test_parser_induced_text_change_is_text_revision(self) -> None:
        old = {"laws": {"r122RG00000001": self.entry()}}
        new = {"laws": {"r122RG00000001": self.entry(text_sha256="t-new")}}
        report = data_layer.diff_manifests(old, new)
        self.assertEqual(report["laws"]["r122RG00000001"]["classification"], "text_revision")

    def test_stored_hash_pair_churn_and_revision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_text = make_page("条例A", "本文である。")
            churn_text = base_text.replace("<p>(趣旨)</p>", "<p>(趣旨)</p><!-- cosmetic -->")
            revised_text = make_page("条例A", "改めた本文である。")
            for label, text, expected in (("churn", churn_text, "source_only_churn"), ("rev", revised_text, "text_revision")):
                with self.subTest(label=label):
                    root_old = Path(tmp) / label / "old"
                    root_new = Path(tmp) / label / "new"
                    data_layer.store_laws(root_old, [fetch_for("r122RG00000001", base_text, title="条例A")])
                    data_layer.store_laws(root_new, [fetch_for("r122RG00000001", text, title="条例A")])
                    report = data_layer.diff_manifests(data_layer.load_manifest(root_old), data_layer.load_manifest(root_new))
                    self.assertEqual(report["laws"]["r122RG00000001"]["classification"], expected)


class ValidateTest(unittest.TestCase):
    def populated(self, root: Path) -> Path:
        data_layer.store_laws(root, [fetch_for("r122RG00000001", make_page("A", "a。")), fetch_for("r122RG00000002", make_page("B", "b。"))], parser_commit="p1")
        return root

    def test_clean_tree_validates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.populated(Path(tmp) / "data")
            self.assertEqual(data_layer.validate_data(root), [])

    def test_tampering_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.populated(Path(tmp) / "data")
            (root / "laws" / "r122RG00000001" / "source.html").write_text("tampered", encoding="utf-8")
            law_path = root / "laws" / "r122RG00000002" / "law.json"
            law = json.loads(law_path.read_text(encoding="utf-8"))
            law["data_version"] = "volatile"
            law_path.write_text(json.dumps(law, ensure_ascii=False), encoding="utf-8")
            (root / "laws" / "r122RG00000999").mkdir(parents=True)
            problems = data_layer.validate_data(root)
            self.assertIn("source_sha256_mismatch:r122RG00000001", problems)
            self.assertIn("volatile_field_in_canonical:r122RG00000002:data_version", problems)
            self.assertIn("orphan_law_dir:r122RG00000999", problems)

    def test_schema_version_and_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.populated(Path(tmp) / "data")
            manifest = data_layer.load_manifest(root)
            manifest["schema_version"] = 99
            data_layer.save_manifest(root, manifest)
            (root / "laws" / "r122RG00000001" / "law.json").unlink()
            problems = data_layer.validate_data(root)
            self.assertIn("unsupported_schema_version:99", problems)
            self.assertIn("missing_law_json:r122RG00000001", problems)

    def test_empty_or_missing_parser_commit_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.populated(Path(tmp) / "data")
            manifest = data_layer.load_manifest(root)
            manifest["parser_commit"] = ""
            data_layer.save_manifest(root, manifest)
            self.assertIn("empty_parser_commit", data_layer.validate_data(root))

            manifest = data_layer.load_manifest(root)
            del manifest["parser_commit"]
            data_layer.save_manifest(root, manifest)
            self.assertIn("missing_parser_commit", data_layer.validate_data(root))

    def test_empty_wire_sha256_and_fetched_at_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.populated(Path(tmp) / "data")
            manifest = data_layer.load_manifest(root)
            manifest["laws"]["r122RG00000001"]["wire_sha256"] = ""
            manifest["laws"]["r122RG00000002"]["fetched_at"] = ""
            data_layer.save_manifest(root, manifest)
            problems = data_layer.validate_data(root)
            self.assertIn("empty_wire_sha256:r122RG00000001", problems)
            self.assertIn("empty_fetched_at:r122RG00000002", problems)

    def test_stored_tuple_missing_wire_fetched_and_parser_commit_fails_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            fetch = fetch_for("r122RG00000001", make_page("A", "a。"))
            fetch["wire_sha256"] = ""
            fetch["fetched_at"] = ""
            data_layer.store_laws(root, [fetch])
            problems = data_layer.validate_data(root)
            self.assertIn("empty_parser_commit", problems)
            self.assertIn("empty_wire_sha256:r122RG00000001", problems)
            self.assertIn("empty_fetched_at:r122RG00000001", problems)

    def test_count_drop_guard_refuses_over_ten_percent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.populated(Path(tmp) / "data")
            previous = {"laws": {f"r122RG000000{i:02d}": {} for i in range(10)}}
            problems = data_layer.validate_data(root, previous_manifest=previous)
            self.assertTrue(any(p.startswith("count_drop_too_large:10->2") for p in problems), problems)
            same = data_layer.validate_data(root, previous_count=2)
            self.assertFalse(any(p.startswith("count_drop") for p in same), same)

    def test_fetch_recorded_fields_presence_and_shape_are_checked(self) -> None:
        variants = (
            ("missing_classification", lambda law: law.pop("classification"), "fetch_recorded_field_missing:r122RG00000001:classification"),
            ("bad_classification_type", lambda law: law.update(classification=123), "bad_classification_type:r122RG00000001"),
            ("missing_history", lambda law: law.pop("history"), "fetch_recorded_field_missing:r122RG00000001:history"),
            ("bad_history_type", lambda law: law.update(history="notalist"), "bad_history_type:r122RG00000001"),
            ("bad_history_entry", lambda law: law.update(history=["notadict"]), "bad_history_entry:r122RG00000001"),
            (
                "bad_history_row",
                lambda law: law.update(history=[{"date": "bad-date", "number": "bad-number"}]),
                "bad_history_row:r122RG00000001:bad-date:bad-number",
            ),
        )
        for label, mutate, expected in variants:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as tmp:
                root = self.populated(Path(tmp) / "data")
                law_path = root / "laws" / "r122RG00000001" / "law.json"
                law = json.loads(law_path.read_text(encoding="utf-8"))
                mutate(law)
                law_path.write_text(json.dumps(law, ensure_ascii=False), encoding="utf-8")
                self.assertIn(expected, data_layer.validate_data(root))

    def test_missing_attribution_is_flagged_on_new_manifests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.populated(Path(tmp) / "data")
            manifest = data_layer.load_manifest(root)
            del manifest["attribution"]
            # Write the manifest file directly: save_manifest would restore it.
            (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            self.assertIn("missing_attribution", data_layer.validate_data(root))

    def test_attribution_keys_required_and_string_typed(self) -> None:
        required = ("source_name", "source_url", "copyright_note", "authoritative_text_note", "processing_note")
        for key in required:
            with self.subTest(missing=key), tempfile.TemporaryDirectory() as tmp:
                root = self.populated(Path(tmp) / "data")
                manifest = data_layer.load_manifest(root)
                del manifest["attribution"][key]
                (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
                self.assertIn(f"missing_attribution_field:{key}", data_layer.validate_data(root))
            with self.subTest(bad_type=key), tempfile.TemporaryDirectory() as tmp:
                root = self.populated(Path(tmp) / "data")
                manifest = data_layer.load_manifest(root)
                manifest["attribution"][key] = 123
                (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
                self.assertIn(f"bad_attribution_field_type:{key}", data_layer.validate_data(root))
        # content_current_date: optional (string-typed when present) only
        # while the header date is unknown; required once the header date
        # is known (F2). populated() stores without a header date, so
        # absence is clean here and a mistyped value is still flagged.
        with tempfile.TemporaryDirectory() as tmp:
            root = self.populated(Path(tmp) / "data")
            manifest = data_layer.load_manifest(root)
            self.assertNotIn("content_current_date", manifest["attribution"])
            self.assertEqual(manifest["generated_from"]["content_current_date"], "")
            self.assertEqual(data_layer.validate_data(root), [])
            manifest["attribution"]["content_current_date"] = 123
            (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            self.assertIn("bad_attribution_field_type:content_current_date", data_layer.validate_data(root))
        # Same absence with a known header date is now flagged; supplying
        # the string restores a clean validation.
        with tempfile.TemporaryDirectory() as tmp:
            root = self.populated(Path(tmp) / "data")
            manifest = data_layer.load_manifest(root)
            manifest["generated_from"]["content_current_date"] = "令和8年6月26日"
            self.assertNotIn("content_current_date", manifest["attribution"])
            (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            self.assertIn("missing_attribution_field:content_current_date", data_layer.validate_data(root))
            manifest["attribution"]["content_current_date"] = "令和8年6月26日"
            (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(data_layer.validate_data(root), [])

    def test_empty_attribution_notes_are_flagged(self) -> None:
        # F2: the three note fields must be non-empty strings, like
        # source_name/source_url already were.
        for key in ("copyright_note", "authoritative_text_note", "processing_note"):
            with self.subTest(empty=key), tempfile.TemporaryDirectory() as tmp:
                root = self.populated(Path(tmp) / "data")
                manifest = data_layer.load_manifest(root)
                manifest["attribution"][key] = ""
                (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
                self.assertIn(f"bad_attribution_{key}", data_layer.validate_data(root))

    def test_deleting_content_current_date_with_known_header_date_is_flagged(self) -> None:
        # F2: store with a known header date (attribution carries the
        # date), then delete the attribution key only -> flagged. The
        # same deletion with an unknown header date validates clean
        # (covered in test_attribution_keys_required_and_string_typed).
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            data_layer.store_laws(
                root,
                [fetch_for("r122RG00000001", make_page("A", "a。"))],
                parser_commit="p1",
                content_current_date="令和8年6月26日",
            )
            manifest = data_layer.load_manifest(root)
            self.assertEqual(manifest["generated_from"]["content_current_date"], "令和8年6月26日")
            self.assertEqual(manifest["attribution"]["content_current_date"], "令和8年6月26日")
            self.assertEqual(data_layer.validate_data(root), [])
            del manifest["attribution"]["content_current_date"]
            (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            self.assertIn("missing_attribution_field:content_current_date", data_layer.validate_data(root))


class ReparseTest(unittest.TestCase):
    def populated(self, root: Path) -> Path:
        data_layer.store_laws(root, [fetch_for("r122RG00000001", make_page("A", "a。"))], parser_commit="p1")
        return root

    def test_reparse_unchanged_is_clean_and_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.populated(Path(tmp) / "data")
            report = data_layer.reparse_data(root)
            self.assertEqual(report["summary"]["changed"], 0)
            self.assertEqual(report["summary"]["errors"], 0)
            self.assertFalse(report["applied"])

    def test_reparse_parser_exception_is_per_law_error_not_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            data_layer.store_laws(
                root,
                [
                    fetch_for("r122RG00000001", make_page("A", "a。")),
                    fetch_for("r122RG00000002", make_page("B", "b。")),
                ],
                parser_commit="p1",
            )
            original = data_layer.parse_honbun

            def flaky(html, **kwargs):
                if kwargs.get("law_id") == "r122RG00000001":
                    raise RuntimeError("boom-parse")
                return original(html, **kwargs)

            with unittest.mock.patch.object(data_layer, "parse_honbun", flaky):
                report = data_layer.reparse_data(root)
                self.assertEqual(report["summary"]["total"], 2)
                self.assertEqual(report["summary"]["errors"], 1)
                self.assertEqual(report["summary"]["unchanged"], 1)
                self.assertIn("parse_error", report["laws"]["r122RG00000001"]["error"])
                self.assertIn("boom-parse", report["laws"]["r122RG00000001"]["error"])
                self.assertFalse(report["laws"]["r122RG00000002"]["changed"])

                applied = data_layer.reparse_data(root, parser_commit="p2", apply=True)
                self.assertTrue(applied["refused"])
                self.assertFalse(applied["applied"])
                self.assertEqual(applied["refuse_reason"], "reparse_errors")

            self.assertEqual(data_layer.load_manifest(root)["parser_commit"], "p1")

    def test_reparse_apply_restores_tampered_json_and_updates_parser_commit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.populated(Path(tmp) / "data")
            law_path = root / "laws" / "r122RG00000001" / "law.json"
            law = json.loads(law_path.read_text(encoding="utf-8"))
            law["title"] = "書き換えた題名"
            law_path.write_text(json.dumps(law, ensure_ascii=False), encoding="utf-8")

            report = data_layer.reparse_data(root)
            self.assertEqual(report["summary"]["changed"], 1)
            self.assertEqual(json.loads(law_path.read_text(encoding="utf-8"))["title"], "書き換えた題名")

            report = data_layer.reparse_data(root, parser_commit="p2", apply=True)
            self.assertTrue(report["applied"])
            self.assertEqual(json.loads(law_path.read_text(encoding="utf-8"))["title"], "A")
            self.assertEqual(data_layer.load_manifest(root)["parser_commit"], "p2")

    def test_reparse_of_stored_layer_carries_over_fetch_recorded_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.populated(Path(tmp) / "data")
            law_path = root / "laws" / "r122RG00000001" / "law.json"
            stored = json.loads(law_path.read_text(encoding="utf-8"))
            self.assertEqual(stored["classification"], "第1編 総規")
            self.assertEqual(stored["history"], [{"date": "令和7年4月1日", "number": "条例第1号"}])
            # The stored layer re-parses to the same body-derived fields;
            # classification/history ("" / [] from the layer) are excluded
            # from comparison, so the clean corpus reports no change.
            report = data_layer.reparse_data(root)
            self.assertEqual(report["summary"]["changed"], 0)
            self.assertEqual(report["summary"]["errors"], 0)
            report = data_layer.reparse_data(root, parser_commit="p2", apply=True)
            self.assertTrue(report["applied"])
            after = json.loads(law_path.read_text(encoding="utf-8"))
            self.assertEqual(after["classification"], "第1編 総規")
            self.assertEqual(after["history"], [{"date": "令和7年4月1日", "number": "条例第1号"}])

    def test_apparatus_dependent_history_warning_survives_reparse_and_apply(self) -> None:
        # M1: history_table_empty_or_unrecognized comes from the unstored
        # shoshi region, so layer re-parse can never reproduce it. The
        # stored law must re-parse unchanged and --apply must never drop
        # the recorded warning; a real body edit still reports changed.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            page = make_page("A", "a。").replace(
                "<td>令和7年4月1日</td><td>条例第1号</td>", "<td>不明</td><td>不明</td>"
            )
            data_layer.store_laws(root, [fetch_for("r122RG00000001", page)], parser_commit="p1")
            law_path = root / "laws" / "r122RG00000001" / "law.json"
            stored = json.loads(law_path.read_text(encoding="utf-8"))
            self.assertIn("history_table_empty_or_unrecognized", stored["parse_warnings"])
            self.assertIn(
                "history_table_empty_or_unrecognized",
                data_layer.APPARATUS_DEPENDENT_WARNINGS,
            )

            report = data_layer.reparse_data(root)
            self.assertEqual(report["summary"]["changed"], 0)
            self.assertEqual(report["summary"]["informational_removed"], 0)
            self.assertEqual(report["laws"]["r122RG00000001"]["removed_warnings"], [])
            self.assertEqual(report["laws"]["r122RG00000001"]["added_warnings"], [])
            self.assertEqual(data_layer.validate_data(root), [])

            report = data_layer.reparse_data(root, parser_commit="p2", apply=True)
            self.assertTrue(report["applied"])
            law = json.loads(law_path.read_text(encoding="utf-8"))
            self.assertIn("history_table_empty_or_unrecognized", law["parse_warnings"])
            entry = data_layer.load_manifest(root)["laws"]["r122RG00000001"]
            self.assertIn("history_table_empty_or_unrecognized", entry["parse_warnings"])

            # A body edit inside the layer still reports changed, and the
            # apparatus warning is carried over on apply.
            source_path = root / "laws" / "r122RG00000001" / "source.html"
            layer = source_path.read_text(encoding="utf-8")
            source_path.write_text(layer.replace("第1条　a。", "第1条　改めた本文。"), encoding="utf-8")
            report = data_layer.reparse_data(root)
            self.assertEqual(report["summary"]["changed"], 1)
            report = data_layer.reparse_data(root, parser_commit="p3", apply=True)
            self.assertTrue(report["applied"])
            law = json.loads(law_path.read_text(encoding="utf-8"))
            self.assertIn("改めた本文。", law["plain_text"])
            self.assertIn("history_table_empty_or_unrecognized", law["parse_warnings"])
            entry = data_layer.load_manifest(root)["laws"]["r122RG00000001"]
            self.assertIn("history_table_empty_or_unrecognized", entry["parse_warnings"])

    def test_reparse_detects_body_text_edit_inside_layer_and_keeps_recorded_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.populated(Path(tmp) / "data")
            source_path = root / "laws" / "r122RG00000001" / "source.html"
            layer = source_path.read_text(encoding="utf-8")
            self.assertIn("a。", layer)
            source_path.write_text(layer.replace("第1条　a。", "第1条　改めた本文。"), encoding="utf-8")

            report = data_layer.reparse_data(root)
            self.assertEqual(report["summary"]["changed"], 1)

            report = data_layer.reparse_data(root, parser_commit="p2", apply=True)
            self.assertTrue(report["applied"])
            law = json.loads((root / "laws" / "r122RG00000001" / "law.json").read_text(encoding="utf-8"))
            self.assertIn("改めた本文。", law["plain_text"])
            # Even with a real body change applied, fetch-recorded fields
            # are carried over, never wiped by the layer re-parse.
            self.assertEqual(law["classification"], "第1編 総規")
            self.assertEqual(law["history"], [{"date": "令和7年4月1日", "number": "条例第1号"}])

    def _reparse_with_injected_warning(self, root: Path, warning: str, **kw) -> dict:
        original = data_layer.parse_honbun

        def wrapped(html, **kwargs):
            data = original(html, **kwargs)
            data["parse_warnings"] = list(data.get("parse_warnings") or []) + [warning]
            return data

        with unittest.mock.patch.object(data_layer, "parse_honbun", wrapped):
            return data_layer.reparse_data(root, **kw)

    def test_informational_warning_delta_applies_and_is_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.populated(Path(tmp) / "data")
            report = self._reparse_with_injected_warning(root, "figure_caption_lines_unverified:別表", parser_commit="p2", apply=True)
            self.assertEqual(report["summary"]["informational_added"], 1)
            self.assertTrue(report["applied"])
            entry = data_layer.load_manifest(root)["laws"]["r122RG00000001"]
            self.assertIn("figure_caption_lines_unverified:別表", entry["parse_warnings"])

    def test_blocking_and_unclassified_deltas_refuse_apply(self) -> None:
        for warning, key in (("figure_image_unresolved:x", "blocking_added"), ("brand_new_warning:x", "unclassified_added")):
            with self.subTest(warning=warning), tempfile.TemporaryDirectory() as tmp:
                root = self.populated(Path(tmp) / "data")
                before = (root / "laws" / "r122RG00000001" / "law.json").read_text(encoding="utf-8")
                report = self._reparse_with_injected_warning(root, warning, parser_commit="p2", apply=True)
                self.assertEqual(report["summary"][key], 1)
                self.assertTrue(report["refused"])
                self.assertFalse(report["applied"])
                self.assertEqual((root / "laws" / "r122RG00000001" / "law.json").read_text(encoding="utf-8"), before)


class CliTest(unittest.TestCase):
    def test_store_validate_diff_reparse_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "data"
            fetches = [
                fetch_for("r122RG00000001", make_page("A", "a。"), title="A"),
                fetch_for("r122RG00000002", make_page("B", "b。"), title="B"),
            ]
            input_path = base / "fetches.json"
            input_path.write_text(json.dumps(fetches, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(data_layer.main(["store", "--data-root", str(root), "--input", str(input_path), "--parser-commit", "p1"]), 0)
            self.assertEqual(data_layer.main(["validate", "--data-root", str(root)]), 0)
            self.assertEqual(data_layer.main(["reparse", "--data-root", str(root), "--fail-on-blocking"]), 0)

            old_manifest = base / "old.json"
            old_manifest.write_text((root / "manifest.json").read_text(encoding="utf-8"), encoding="utf-8")
            data_layer.remove_law(root, "r122RG00000002")
            self.assertEqual(data_layer.main(["diff", "--old-manifest", str(old_manifest), "--new-manifest", str(root / "manifest.json")]), 0)

    def test_store_cli_surfaces_batch_report_and_fails_on_partial_failure(self) -> None:
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "data"
            fetches = [
                fetch_for("r122RG00000001", make_page("A", "a。"), title="A"),
                fetch_for("r122RG00000002", "<html><body><p>本文なし</p></body></html>", title="B"),
            ]
            input_path = base / "fetches.json"
            input_path.write_text(json.dumps(fetches, ensure_ascii=False), encoding="utf-8")
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                code = data_layer.main(["store", "--data-root", str(root), "--input", str(input_path), "--parser-commit", "p1"])
            self.assertNotEqual(code, 0)
            report = json.loads(stdout.getvalue())
            self.assertEqual(report["stored"], ["r122RG00000001"])
            self.assertEqual(report["failed"], [{"id": "r122RG00000002", "reason": "primary_missing"}])
            # The good law is stored and the tree still validates.
            self.assertEqual(data_layer.validate_data(root), [])


VOLATILE_NORMALIZED = {"fetched_at_utc", "generated_at_utc", "data_version", "menu_sha256", "content_current_date", "commit_sha"}


def normalize_for_compare(value):
    if isinstance(value, dict):
        return {k: normalize_for_compare(v) for k, v in value.items() if k not in VOLATILE_NORMALIZED}
    if isinstance(value, list):
        return [normalize_for_compare(v) for v in value]
    return value


def snapshot_api(site_root: Path) -> dict:
    snapshot: dict[str, object] = {}
    for path in sorted(site_root.rglob("*")):
        if path.is_file():
            rel = str(path.relative_to(site_root))
            if path.suffix == ".json":
                snapshot[rel] = normalize_for_compare(json.loads(path.read_text(encoding="utf-8")))
            else:
                snapshot[rel] = path.read_text(encoding="utf-8")
    return snapshot


class FromDataBuilderTest(unittest.TestCase):
    def fixture_corpus(self, base: Path):
        specs = [
            ("r122RG00000001", "条例A", "本文Aである。"),
            ("r122RG00000002", "条例B", "本文Bである。"),
        ]
        pages = {law_id: make_page(title, sentence) for law_id, title, sentence in specs}
        status_laws = [
            {"id": law_id, "url": f"https://example.invalid/reiki_honbun/{law_id}.html", "title": title}
            for law_id, title, _sentence in specs
        ]
        fetches = [fetch_for(law_id, pages[law_id], title=title, fetched_at="2026-12-01T00:00:00+00:00") for law_id, title, _s in specs]
        return pages, status_laws, fetches

    def run_fetch_build(self, base: Path, pages: dict, status_laws: list) -> Path:
        status_path = base / "status.json"
        status_path.write_text(json.dumps({"laws": status_laws, "menu_sha256": "menuhash", "current_date": "令和8年6月26日"}, ensure_ascii=False), encoding="utf-8")

        def fake_fetch(url: str, timeout: int = 30):
            if "reiki_menu" in url or url == build_static_api.MENU_URL:
                return "<html>内容現在 令和8年6月26日</html>", "menuhash"
            for law_id, html in pages.items():
                if url.endswith(f"{law_id}.html"):
                    return html, hashlib.sha256(html.encode("utf-8")).hexdigest()
            raise AssertionError(url)

        out = base / "site-fetch"
        argv = ["build_static_api.py", "--status", str(status_path), "--out", str(out), "--delay", "0"]
        with unittest.mock.patch.object(build_static_api, "fetch_text", fake_fetch), unittest.mock.patch.object(sys, "argv", argv):
            with _silent():
                code = build_static_api.main()
        self.assertEqual(code, 0)
        return out

    def run_from_data_build(self, base: Path, data_root: Path, out_name: str = "site-data", extra: list | None = None) -> tuple[int, Path]:
        out = base / out_name
        argv = ["build_static_api.py", "--from-data", "--data-root", str(data_root), "--out", str(out), "--delay", "0"] + list(extra or [])

        def forbidden_fetch(url: str, timeout: int = 30):
            raise AssertionError(f"network fetch attempted in --from-data mode: {url}")

        with unittest.mock.patch.object(build_static_api, "fetch_text", forbidden_fetch), unittest.mock.patch.object(sys, "argv", argv):
            with _silent():
                code = build_static_api.main()
        return code, out

    def test_from_data_builds_offline_with_volatile_fields_added(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _pages, _status_laws, fetches = self.fixture_corpus(base)
            data_root = base / "data"
            data_layer.store_laws(data_root, fetches, parser_commit="p1", menu_sha256="menuhash", content_current_date="令和8年6月26日")
            code, out = self.run_from_data_build(base, data_root)
            self.assertEqual(code, 0)
            api = out / "api"
            health = json.loads((api / "health.json").read_text(encoding="utf-8"))
            self.assertTrue(health["ok"])
            self.assertEqual((health["law_count"], health["expected_count"]), (2, 2))
            law = json.loads((api / "laws" / "r122RG00000001.json").read_text(encoding="utf-8"))
            self.assertEqual(law["menu_sha256"], "menuhash")
            self.assertEqual(law["content_current_date"], "令和8年6月26日")
            self.assertEqual(law["data_version"], health["data_version"])
            self.assertIn("fetched_at_utc", law)
            self.assertNotIn("plain_text", law)

    def test_from_data_and_fetch_builds_are_equivalent_except_volatile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            pages, status_laws, fetches = self.fixture_corpus(base)
            fetch_out = self.run_fetch_build(base, pages, status_laws)
            data_root = base / "data"
            data_layer.store_laws(data_root, fetches, parser_commit="p1", menu_sha256="menuhash", content_current_date="令和8年6月26日")
            code, data_out = self.run_from_data_build(base, data_root)
            self.assertEqual(code, 0)
            self.assertEqual(snapshot_api(fetch_out), snapshot_api(data_out))

    def test_meta_attribution_present_in_both_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            pages, status_laws, fetches = self.fixture_corpus(base)
            fetch_out = self.run_fetch_build(base, pages, status_laws)
            data_root = base / "data"
            data_layer.store_laws(data_root, fetches, parser_commit="p1", menu_sha256="menuhash", content_current_date="令和8年6月26日")
            code, data_out = self.run_from_data_build(base, data_root)
            self.assertEqual(code, 0)
            fetch_meta = json.loads((fetch_out / "api" / "meta.json").read_text(encoding="utf-8"))
            data_meta = json.loads((data_out / "api" / "meta.json").read_text(encoding="utf-8"))
            for meta in (fetch_meta, data_meta):
                attribution = meta["attribution"]
                self.assertEqual(attribution["source_name"], "東松島市例規集")
                self.assertEqual(attribution["source_url"], "https://www.city.higashimatsushima.miyagi.jp/reiki/reiki_menu.html")
                self.assertIn("著作権法第13条", attribution["copyright_note"])
                self.assertIn("加工して作成", attribution["processing_note"])
            self.assertEqual(fetch_meta["attribution"], data_meta["attribution"])

    def test_from_data_refuses_inconsistent_stored_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _pages, _status_laws, fetches = self.fixture_corpus(base)
            data_root = base / "data"
            data_layer.store_laws(data_root, fetches, parser_commit="p1")
            (data_root / "laws" / "r122RG00000001" / "source.html").write_text("tampered", encoding="utf-8")
            code, out = self.run_from_data_build(base, data_root)
            self.assertEqual(code, 5)
            self.assertFalse((out / "api" / "health.json").exists())

    def test_from_data_only_id_keeps_full_expected_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _pages, _status_laws, fetches = self.fixture_corpus(base)
            data_root = base / "data"
            data_layer.store_laws(data_root, fetches, parser_commit="p1")
            code, out = self.run_from_data_build(base, data_root, extra=["--only-id", "r122RG00000002"])
            self.assertEqual(code, 0)
            health = json.loads((out / "api" / "health.json").read_text(encoding="utf-8"))
            self.assertFalse(health["ok"])
            self.assertEqual((health["expected_count"], health["selected_count"], health["law_count"]), (2, 1, 1))


class _silent:
    def __enter__(self):
        import contextlib
        import io

        self._stdout = contextlib.redirect_stdout(io.StringIO())
        self._stderr = contextlib.redirect_stderr(io.StringIO())
        self._stdout.__enter__()
        self._stderr.__enter__()
        return self

    def __exit__(self, *exc):
        self._stderr.__exit__(*exc)
        return self._stdout.__exit__(*exc)


if __name__ == "__main__":
    unittest.main()
