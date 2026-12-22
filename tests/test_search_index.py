import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import search_index
from search_index import SearchIndexBuilder, build_search_index, chunk_law, text_bigrams


RESOURCE = {"label": "様式第1号", "href": "https://example.test/sample.rtf", "image_url": "https://example.test/sample.png"}
FORM_RESOURCE = {"label": "様式第1号(第14条関係)", "href": "https://example.test/form1.rtf"}
SECOND_FORM_RESOURCE = {"label": "様式第2号(第15条関係)", "href": "https://example.test/form2.rtf"}
TABLE_RESOURCE = {"label": "別表第3(第9条関係)", "href": "https://example.test/table3.rtf"}


def law(**kw):
    base = {
        "id": "r122RG00000001",
        "title": "テスト条例",
        "source_url": "https://example.invalid/1.html",
        "articles": [],
        "appendix_tables": [],
        "supplements": [],
        "preamble": [],
        "body_text": "",
    }
    base.update(kw)
    return base


def build_decision_law(resources=None):
    return law(
        id="r122RG00000070",
        title="東松島市事務決裁規程",
        source_url="https://example.test/r122RG00000070",
        articles=[
            {
                "label": "第1条",
                "heading": "(趣旨)",
                "text": "この規程は、事務の決裁に関し必要な事項を定めるものとする。",
            }
        ],
        appendix_tables=[
            "別表第1 決裁区分\n課長 100万円以下\n部長 500万円以下",
            "(様式第1号) 別に定める",
        ],
        resources=resources or [],
        supplements=["この規程は、公布の日から施行する。"],
    )


class ChunkLawTest(unittest.TestCase):
    def test_body_only_law_becomes_a_preamble_chunk(self):
        chunks = chunk_law(law(body_text="建設工事の契約の取扱いを定める。"))
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]["label"], "前文")
        self.assertEqual(chunks[0]["kind"], "preamble")
        self.assertIn("契約", chunks[0]["search_text"])

    def test_long_body_text_is_split_into_sentence_packed_chunks(self):
        paragraph = "工事請負契約における随意契約の取扱いを定める。"
        body = paragraph * 120
        chunks = chunk_law(law(body_text=body))
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[0]["label"], "前文")
        self.assertEqual(chunks[1]["label"], "前文（2）")
        self.assertTrue(all(chunk["kind"] == "preamble" for chunk in chunks))
        self.assertTrue(all(len(chunk["text"]) <= search_index.LONG_ARTICLE_CHARS for chunk in chunks))
        self.assertEqual("".join(chunk["text"] for chunk in chunks), body)
        for chunk in chunks:
            self.assertTrue(chunk["text"].endswith("。"))

    def test_body_text_at_the_limit_stays_a_single_chunk(self):
        body = "あ" * search_index.LONG_ARTICLE_CHARS
        chunks = chunk_law(law(body_text=body))
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]["label"], "前文")

    def test_split_long_text_keeps_oversized_sentence_readable(self):
        segments = search_index.split_long_text("あ" * 2500)
        self.assertEqual([len(segment) for segment in segments], [1200, 1200, 100])

    def test_preamble_list_is_used_when_body_text_is_empty(self):
        chunks = chunk_law(law(preamble=["この訓令は契約の方法を定める。"]))
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]["label"], "前文")

    def test_preamble_and_articles_coexist(self):
        chunks = chunk_law(
            law(
                preamble=["この条例は、契約事務の適正化を目的として必要な事項を定める前文である。"],
                articles=[{"label": "第1条", "heading": "(趣旨)", "text": "第1条 本文。", "paragraphs": []}],
            )
        )
        labels = [c["label"] for c in chunks]
        self.assertIn("前文", labels)
        self.assertIn("第1条", labels)

    def test_long_article_is_split_by_paragraph(self):
        long_a = "予定価格の決定に関する説明。" * 60
        long_b = "契約締結の手続に関する説明。" * 60
        chunks = chunk_law(
            law(
                articles=[
                    {
                        "label": "第2条",
                        "heading": "(契約)",
                        "text": "",
                        "paragraphs": [{"number": 1, "text": long_a, "items": []}, {"number": 2, "text": long_b, "items": []}],
                    }
                ]
            )
        )
        self.assertEqual(len(chunks), 2)
        self.assertEqual([c["label"] for c in chunks], ["第2条 第1項", "第2条 第2項"])
        self.assertTrue(all(c["kind"] == "article_paragraph" for c in chunks))

    def test_appendix_label_uses_first_raw_line(self):
        chunks = chunk_law(law(appendix_tables=["別表第1（第3条関係）\n業種区分 金額\n測量業務 100万円\n土木業務 200万円"]))
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]["label"], "別表第1（第3条関係）")
        self.assertNotIn("業種区分", chunks[0]["label"])
        self.assertIn("測量業務", chunks[0]["search_text"])

    def test_supplements_are_chunks(self):
        chunks = chunk_law(law(supplements=["附則\nこの条例は公布の日から施行する。"]))
        self.assertEqual(chunks[0]["label"], "附則")
        self.assertEqual(chunks[0]["kind"], "supplement")

    def test_chunk_carries_source_url(self):
        chunks = chunk_law(law(body_text="本文。"))
        self.assertEqual(chunks[0]["source_url"], "https://example.invalid/1.html")


class PostingBuildTest(unittest.TestCase):
    def test_many_articles_in_one_law_do_not_fill_a_posting(self):
        laws = [
            law(
                id=f"r122RG000001{n:02d}",
                title="多数条条例",
                articles=[{"label": f"第{i}条", "heading": "", "text": f"第{i}条 監査について定める。", "paragraphs": []} for i in range(1, 8)],
            )
            for n in range(12)
        ]
        laws.extend(
            law(id=f"r122RG000002{n:02d}", title="無関係条例", articles=[{"label": "第1条", "heading": "", "text": "第1条 手数料の額を定める。", "paragraphs": []}])
            for n in range(30)
        )
        laws.append(law(id="r122RG00000999", title="関連条例", articles=[{"label": "第1条", "heading": "", "text": "第1条 監査について定める。", "paragraphs": []}]))
        built = build_search_index(laws).build(data_version="v1", generated_at_utc="t")
        hits = next((f["terms"]["監査"] for f in built["postings"].values() if "監査" in f["terms"]), [])
        self.assertTrue(hits)
        chunk_by_index = {row["i"]: row for cf in built["chunks"].values() for row in cf["chunks"]}
        law_ids = [chunk_by_index[i]["law_id"] for i, _ in hits]
        self.assertIn("r122RG00000999", law_ids)
        self.assertLessEqual(max(Counter(law_ids).values()), 3)

    def test_short_rule_beats_repetitive_table_for_amount_query(self):
        table_body = " ".join(f"{n * 100}円" for n in range(1, 400))
        laws = [
            law(id="r122RG00000011", title="給料表条例", appendix_tables=[f"別表第1\n{table_body}"]),
            law(id="r122RG00000012", title="決裁規程", articles=[{"label": "別表第1", "heading": "", "text": "契約金額が600万円以下の場合は部長が決裁する。", "paragraphs": []}]),
        ]
        built = build_search_index(laws).build(data_version="v1", generated_at_utc="t")
        chunk_by_index = {row["i"]: row for cf in built["chunks"].values() for row in cf["chunks"]}
        grams = set(text_bigrams("契約 600万円 決裁"))
        scores = {}
        seen_indexes = set()
        for f in built["postings"].values():
            for gram in grams:
                for index, score in f["terms"].get(gram) or []:
                    scores[index] = scores.get(index, 0) + score
                    seen_indexes.add(index)
        ranked = sorted(scores, key=lambda i: (-scores[i], i))
        self.assertTrue(ranked)
        self.assertEqual(chunk_by_index[ranked[0]]["law_id"], "r122RG00000012")
        table_indexes = [i for i, row in chunk_by_index.items() if row["law_id"] == "r122RG00000011"]
        self.assertTrue(any(i in seen_indexes for i in table_indexes))

    def test_chunk_rows_carry_full_text_for_request_time_verification(self):
        body = "随意契約は600万円以下の額で締結できる。" * 20
        built = build_search_index(
            [law(id="r122RG00000032", title="委託規程", articles=[{"label": "第3条", "heading": "", "text": body, "paragraphs": []}])]
        ).build(data_version="v1", generated_at_utc="t")
        rows = [row for cf in built["chunks"].values() for row in cf["chunks"]]
        self.assertTrue(rows)
        self.assertIn("text", rows[0])
        self.assertEqual(rows[0]["text"], body.strip())
        self.assertLessEqual(len(rows[0]["snippet"]), search_index.SNIPPET_CHARS)

    def test_manifest_and_write_emit_expected_files(self):
        built = build_search_index([law(body_text="本文検索の対象。")]).build(data_version="v1", generated_at_utc="t")
        manifest = built["manifest"]
        self.assertEqual(manifest["kind"], "bigram-tfidf")
        self.assertEqual(manifest["chunk_shard_size"], 500)
        self.assertEqual(manifest["length_norm_alpha"], search_index.LENGTH_NORM_ALPHA)
        self.assertEqual(manifest["appendix_boost"], search_index.APPENDIX_BOOST)
        self.assertGreater(manifest["posting_terms"], 0)
        self.assertGreaterEqual(manifest["posting_entries"], manifest["posting_terms"])
        for cf in built["chunks"].values():
            for row in cf["chunks"]:
                self.assertNotIn("v", row)
                self.assertIn("source_url", row)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "search"
            written_manifest = build_search_index([law(body_text="本文検索の対象。")]).write(root, data_version="v9", generated_at_utc="t")
            self.assertEqual(written_manifest["data_version"], "v9")
            written = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(written["chunk_count"], written_manifest["chunk_count"])
            for name in written_manifest["files"]["chunks"] + written_manifest["files"]["postings"]:
                self.assertTrue((root / name).exists(), name)

    def test_bigrams_normalize_fullwidth_digits(self):
        self.assertIn("60", text_bigrams("６００万円"))

    def test_unicode_bigram_fixture_matches_shared_worker_fixture(self):
        # Identical fixture copy lives in worker/test/fixtures/; the Worker
        # test asserts the same expected_bigrams from the JS side (#126).
        fixture_path = Path(__file__).resolve().parent / "fixtures" / "unicode-bigrams.json"
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        self.assertTrue(fixture["cases"])
        for case in fixture["cases"]:
            with self.subTest(input=case["input"]):
                self.assertEqual(text_bigrams(case["input"]), case["expected_bigrams"])

    def test_chunks_split_across_shards_when_exceeding_shard_size(self):
        total = search_index.CHUNK_SHARD_SIZE + 5
        laws = [
            law(
                id=f"r122RG{n:08d}",
                title=f"シャード確認条例{n}",
                articles=[{"label": "第1条", "heading": "", "text": f"第1条 第{n}号の事務を定める。", "paragraphs": []}],
            )
            for n in range(total)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "search"
            manifest = build_search_index(laws).write(root, data_version="shard-v1", generated_at_utc="t")
            self.assertEqual(manifest["chunk_count"], total)
            self.assertEqual(manifest["files"]["chunks"], ["chunks-000.json", "chunks-001.json"])
            shard0 = json.loads((root / "chunks-000.json").read_text(encoding="utf-8"))["chunks"]
            shard1 = json.loads((root / "chunks-001.json").read_text(encoding="utf-8"))["chunks"]
            self.assertEqual(len(shard0), search_index.CHUNK_SHARD_SIZE)
            self.assertEqual(len(shard1), 5)
            self.assertEqual([c["i"] for c in shard0] + [c["i"] for c in shard1], list(range(total)))


class ContentStatusTest(unittest.TestCase):
    def test_chunks_default_to_complete_without_resources(self):
        chunks = chunk_law(build_decision_law())
        self.assertTrue(chunks)
        self.assertTrue(all(chunk["content_status"] == "complete" for chunk in chunks))
        self.assertTrue(all("resource" not in chunk for chunk in chunks))

    def test_external_resource_only_is_decided_per_table_and_reflected_in_shards(self):
        builder = SearchIndexBuilder()
        builder.add_law(build_decision_law([None, RESOURCE]))
        built = builder.build(data_version="test-version", generated_at_utc="2026-11-13T00:00:00Z")
        rows = [row for shard in built["chunks"].values() for row in shard["chunks"]]
        self.assertTrue(all("content_status" in row for row in rows))
        flagged = [row for row in rows if row["content_status"] == "external_resource_only"]
        self.assertEqual(len(flagged), 1)
        self.assertEqual(flagged[0]["label"], "(様式第1号) 別に定める")
        self.assertEqual(flagged[0]["resource"]["href"], RESOURCE["href"])
        self.assertEqual(flagged[0]["resource"]["image_url"], RESOURCE["image_url"])
        self.assertEqual(built["manifest"]["external_resource_chunks"], 1)
        text_tables = [row for row in rows if row["kind"] == "appendix_table" and row["content_status"] == "complete"]
        self.assertTrue(text_tables)
        self.assertIn("課長 100万円以下", text_tables[0]["snippet"])

    def test_resource_index_and_explicit_mapping_rules(self):
        swapped = build_decision_law([RESOURCE, None])
        swapped["appendix_tables"] = ["(様式第2号) 別に定める", "別表第1\n課長 100万円以下"]
        flagged = [c for c in chunk_law(swapped) if c["content_status"] == "external_resource_only"]
        self.assertEqual(len(flagged), 1)
        self.assertEqual(flagged[0]["label"], "(様式第2号) 別に定める")

        explicit = build_decision_law([FORM_RESOURCE, SECOND_FORM_RESOURCE, TABLE_RESOURCE])
        explicit["appendix_tables"] = ["別表第1 決裁区分\n課長 100万円以下", "別表第2(第5条関係)", "別表第3(第9条関係)"]
        explicit["appendix_table_resource_index"] = [None, None, 2]
        explicit_flagged = [c for c in chunk_law(explicit) if c["content_status"] == "external_resource_only"]
        self.assertEqual(len(explicit_flagged), 1)
        self.assertEqual(explicit_flagged[0]["label"], "別表第3(第9条関係)")
        self.assertEqual(explicit_flagged[0]["resource"]["href"], TABLE_RESOURCE["href"])

        legacy = build_decision_law([FORM_RESOURCE])
        legacy["appendix_tables"] = ["別表第1 決裁区分\n課長 100万円以下", "様式第1号"]
        legacy_flagged = [c for c in chunk_law(legacy) if c["content_status"] == "external_resource_only"]
        self.assertEqual(len(legacy_flagged), 1)
        self.assertEqual(legacy_flagged[0]["resource"]["label"], FORM_RESOURCE["label"])

        none_mapped = build_decision_law([SECOND_FORM_RESOURCE])
        none_mapped["appendix_tables"] = ["別表第2(第5条関係)"]
        none_mapped["appendix_table_resource_index"] = [None]
        none_chunks = chunk_law(none_mapped)
        self.assertTrue(all(c["content_status"] == "complete" and "resource" not in c for c in none_chunks))

    def test_image_only_appendix_with_caption_is_external_resource_only(self):
        # Issue #129: heading + one caption line + an image resource.
        figure_law = law(
            id="r122RG00000769",
            title="東松島市文書管理規則",
            appendix_tables=[
                "別表第1(第7条関係)\n区分 保存期間",
                "別表第2(第20条関係)\n保存文書背表紙(例示)",
            ],
            resources=[
                {
                    "label": "別表第2(第20条関係)",
                    "kind": "appendix",
                    "href": "",
                    "image_url": "word/r122IG00000126.jpg",
                }
            ],
            appendix_table_resource_index=[None, 0],
        )
        chunks = {c["label"]: c for c in chunk_law(figure_law) if c["kind"] == "appendix_table"}
        flagged = chunks["別表第2(第20条関係)"]
        self.assertEqual(flagged["content_status"], "external_resource_only")
        self.assertEqual(flagged["resource"]["image_url"], "word/r122IG00000126.jpg")
        self.assertEqual(flagged["resource"]["href"], "")
        self.assertEqual(chunks["別表第1(第7条関係)"]["content_status"], "complete")
        self.assertNotIn("resource", chunks["別表第1(第7条関係)"])

        # Two caption lines stay complete even with an image resource, and a
        # caption line with an href-only (no image) resource stays complete.
        figure_law["appendix_tables"] = [
            "別表第1(第7条関係)\n区分 保存期間",
            "別表第2(第20条関係)\n保存文書背表紙(例示)\n補足説明",
        ]
        chunks = {c["label"]: c for c in chunk_law(figure_law) if c["kind"] == "appendix_table"}
        self.assertEqual(chunks["別表第2(第20条関係)"]["content_status"], "complete")
        self.assertNotIn("resource", chunks["別表第2(第20条関係)"])

        figure_law["appendix_tables"][1] = "別表第2(第20条関係)\n保存文書背表紙(例示)"
        figure_law["resources"] = [{"label": "別表第2(第20条関係)", "href": "word/x.rtf", "image_url": ""}]
        chunks = {c["label"]: c for c in chunk_law(figure_law) if c["kind"] == "appendix_table"}
        self.assertEqual(chunks["別表第2(第20条関係)"]["content_status"], "complete")

    def test_multi_figure_appendix_with_one_caption_per_panel_is_external(self):
        # Three figure entries share the appendix label (r122RG00000289 shape);
        # the chunk stays singular (first panel) but is external_resource_only.
        figure_law = law(
            id="r122RG00000289",
            appendix_tables=[
                "別表第2(第11条関係)(投票所の配置図)\nその1 選挙が1つの場合\n"
                "その2 選挙が2つで投票箱を1つ設けた場合\nその3 選挙が2つで投票箱を2つ設けた場合"
            ],
            resources=[
                {"label": "別表第2(第11条関係)(投票所の配置図)", "kind": "appendix", "href": "", "image_url": "word/r122IG00000069.jpg"},
                {"label": "別表第2(第11条関係)(投票所の配置図)", "kind": "appendix", "href": "", "image_url": "word/r122IG00000070.jpg"},
                {"label": "別表第2(第11条関係)(投票所の配置図)", "kind": "appendix", "href": "", "image_url": "word/r122IG00000071.jpg"},
            ],
            appendix_table_resource_index=[0],
        )
        chunks = {c["label"]: c for c in chunk_law(figure_law) if c["kind"] == "appendix_table"}
        flagged = chunks["別表第2(第11条関係)(投票所の配置図)"]
        self.assertEqual(flagged["content_status"], "external_resource_only")
        self.assertEqual(flagged["resource"]["image_url"], "word/r122IG00000069.jpg")

        # A fourth caption line exceeds three panels: back to complete.
        figure_law["appendix_tables"] = [figure_law["appendix_tables"][0] + "\n補足の行"]
        chunks = {c["label"]: c for c in chunk_law(figure_law) if c["kind"] == "appendix_table"}
        self.assertEqual(chunks["別表第2(第11条関係)(投票所の配置図)"]["content_status"], "complete")


if __name__ == "__main__":
    unittest.main()


class AppendixUnitIndexAndOverflowHeadingTest(unittest.TestCase):
    def test_appendix_and_supplement_emit_1_based_unit_index(self):
        built = build_search_index(
            [
                law(
                    id="r122RG00000308",
                    title="単位確認条例",
                    articles=[{"label": "第1条", "heading": "", "text": "第1条 本文。", "paragraphs": []}],
                    appendix_tables=["別表第1(第1条関係)\n項目 金額", "別表第2(第1条関係)\n項目2 200円"],
                    supplements=["附則\n施行する。", "附則(令和2年)\n一部改正。"],
                )
            ]
        ).build(data_version="v1", generated_at_utc="t")
        rows = [row for cf in built["chunks"].values() for row in cf["chunks"]]
        by_label = {row["label"]: row for row in rows}
        self.assertNotIn("unit_index", by_label["第1条"])
        self.assertEqual(by_label["別表第1(第1条関係)"]["unit_index"], 1)
        self.assertEqual(by_label["別表第2(第1条関係)"]["unit_index"], 2)
        self.assertEqual(by_label["附則1"]["unit_index"], 1)
        self.assertEqual(by_label["附則2"]["unit_index"], 2)

    def test_long_appendix_first_line_overflow_remains_searchable(self):
        long_heading = (
            "別表第1 市内における特定地域活性化推進事業の特別交付基準に関する詳細区分表"
            "（第7条及び第8条関係）"
        )
        self.assertGreater(len(long_heading), 40)
        built = build_search_index(
            [
                law(
                    id="r122RG00000910",
                    title="詳細区分条例",
                    appendix_tables=[f"{long_heading}\n区分 金額\n特別枠 100万円"],
                )
            ]
        ).build(data_version="v1", generated_at_utc="t")
        rows = [row for cf in built["chunks"].values() for row in cf["chunks"]]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["label"], long_heading[:40])
        self.assertIn("詳細区分表", rows[0]["text"])
        self.assertTrue(any("詳細" in f["terms"] for f in built["postings"].values()))
