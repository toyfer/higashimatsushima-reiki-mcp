import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from parse_honbun import (
    STYLE_SECTION_RE,
    BodyLayerExtractionError,
    _contains_post_secondary_landmark,
    appendix_table_key,
    build_resource_map,
    extract_body_layer,
    is_amendment_note,
    is_external_resource_only,
    parse_honbun,
)

FIXTURE = """
<html><head><title>東松島市テスト条例</title></head><body>
<div id="primary" class="joubun showhistory"><div id="primaryInner"><div id="primaryInner2">
<div><div class="eline"><div class="head"><p><span>○東松島市テスト条例</span></p></div></div></div>
<div><div class="eline"><div class="head"><p><span>令和7年4月1日</span></p></div></div></div>
<div><div class="eline"><div class="head"><p><span>条例第1号</span></p></div></div></div>
<div><div class="eline"><div class="article"><p class="title"><span>(趣旨)</span></p><p><span>第1条</span>　<span>この条例は、テストに関する事項を定めるものとする。</span></p></div></div></div>
<div><div class="eline"><div class="clause"><p><span>2</span>　<span>前項のテストは、次に掲げるものとする。</span></p></div></div></div>
<div><div class="eline"><div class="item"><p><span>(1)</span>　<span>第一のもの</span></p></div></div></div>
<div><div class="eline"><div class="item"><p><span>(2)</span>　<span>第二のもの</span></p></div></div></div>
<div><div class="eline"><p><span><span class="word-space">附</span>則</span></p></div></div>
<div><div class="eline"><div class="clause"><p><span>この条例は、令和7年4月1日から施行する。</span></p></div></div></div>
</div></div></div><!-- /本文 -->
<div id="secondary"><h2 class="heading-lv2A">東松島市テスト条例</h2>
<p class="datenumber-area mt04">令和7年4月1日　条例第1号</p>
<p class="datenumber-area mt04">(令和7年4月1日施行)</p>
<span class="taikei-item">第1編 <span class="tk-space">総</span>規/第1章 市制施行</span></div>
</div>
<table><tr><td>◆</td><td>令和7年4月1日</td><td>条例第1号</td></tr></table>
</body></html>
"""

UNNUMBERED = """
<html><head><title>東松島市役所の位置を定める条例</title></head><body>
<div id="primary" class="joubun showhistory"><div id="primaryInner"><div id="primaryInner2">
<div><div class="eline"><p><span>○東松島市役所の位置を定める条例</span></p></div></div>
<div><div class="eline"><p><span>平成17年4月1日</span></p></div></div>
<div><div class="eline"><p><span>条例第1号</span></p></div></div>
<div><div class="eline"><p><span>地方自治法(昭和22年法律第67号)第4条第1項に基づき、東松島市役所の位置を次のとおり定める。</span></p></div></div>
<div><div class="eline"><p><span>東松島市矢本字上河戸36番地1</span></p></div></div>
<div><div class="eline"><p><span>附則</span></p></div></div>
<div><div class="eline"><p><span>この条例は、平成17年4月1日から施行する。</span></p></div></div>
</div></div></div><!-- /本文 -->
<div id="secondary"><h2 class="heading-lv2A">東松島市役所の位置を定める条例</h2>
<p class="datenumber-area mt04">平成17年4月1日　条例第1号</p>
<span class="taikei-item">第1編 <span class="tk-space">総</span>規/第1章 市制施行</span></div>
</body></html>
"""

PAREN_ITEM = """
<html><head><title>東松島市の休日を定める条例</title></head><body>
<div id="primary" class="joubun showhistory"><div id="primaryInner"><div id="primaryInner2">
<div><div class="eline"><p><span>○東松島市の休日を定める条例</span></p></div></div>
<div><div class="eline"><p><span>平成17年4月1日</span></p></div></div>
<div><div class="eline"><p><span>条例第2号</span></p></div></div>
<div><div class="eline"><div class="article"><p class="title"><span>(市の休日)</span></p><p><span>第1条</span>　<span>次に掲げる日は、市の休日とする。</span></p></div></div></div>
<div><div class="eline"><div class="item"><p><span>(1)</span>　<span>日曜日及び土曜日</span></p></div></div></div>
<div><div class="eline"><div class="item"><p><span>(2)</span>　<span>国民の祝日に関する法律(昭和23年法律第178号)に規定する休日</span></p></div></div></div>
<div><div class="eline"><div class="item"><p><span>(3)</span>　<span>12月29日から翌年の1月3日までの日(前号に掲げる日を除く。)</span></p></div></div></div>
<div><div class="eline"><div class="clause"><p><span>2</span>　<span>前項の規定は、妨げるものではない。</span></p></div></div></div>
<div><div class="eline"><div class="article"><p class="title"><span>(期限の特例)</span></p><p><span>第2条</span>　<span>期限の特例を定める。</span></p></div></div></div>
<div><div class="eline"><p><span><span class="word-space">附</span>則</span></p></div></div>
<div><div class="eline"><div class="clause"><p><span>この条例は、平成17年4月1日から施行する。</span></p></div></div></div>
</div></div></div><!-- /本文 -->
<div id="secondary"><h2 class="heading-lv2A">東松島市の休日を定める条例</h2>
<p class="datenumber-area mt04">平成17年4月1日　条例第2号</p>
<span class="taikei-item">第1編 総規/第1章 市制施行</span></div>
</body></html>
"""

PAREN_ITEM_FULLWIDTH = (
    PAREN_ITEM.replace("(市の休日)", "（市の休日）")
    .replace("(3)", "（3）")
    .replace("(前号に掲げる日を除く。)", "（前号に掲げる日を除く。）")
    .replace("(期限の特例)", "（期限の特例）")
)

BRANCHED = """
<html><head><title>東松島市枝番検証条例</title></head><body>
<div id="primary" class="joubun showhistory"><div id="primaryInner"><div id="primaryInner2">
<div><div class="eline"><div class="head"><p><span>○東松島市枝番検証条例</span></p></div></div></div>
<div><div class="eline"><div class="head"><p><span>令和7年4月1日</span></p></div></div></div>
<div><div class="eline"><div class="head"><p><span>条例第99号</span></p></div></div></div>
<div><div class="eline"><div class="article"><p class="title"><span>（趣旨）</span></p><p><span>第1条</span>　<span>この条例は検証用である。</span></p></div></div></div>
<div><div class="eline"><div class="article"><p><span>第2条の2</span>　<span>枝番の本文である。</span></p></div></div></div>
<div><div class="eline"><div class="article"><p><span>第３条</span>　<span>全角条番号の本文である。</span></p></div></div></div>
<div><div class="eline"><div class="clause"><p><span>２</span>　<span>全角項番号の本文である。</span></p></div></div></div>
<div><div class="eline"><div class="item"><p><span>（１）</span>　<span>全角の号である。</span></p></div></div></div>
<div><div class="eline"><p><span>別表第1</span></p></div></div>
<div><div class="eline"><p><span>別表の内容である。</span></p></div></div>
<div><div class="eline"><p><span><span class="word-space">附</span>則</span></p></div></div>
<div><div class="eline"><div class="clause"><p><span>この条例は、令和7年4月1日から施行する。</span></p></div></div></div>
</div></div></div><!-- /本文 -->
<div id="secondary"><h2 class="heading-lv2A">東松島市枝番検証条例</h2>
<p class="datenumber-area mt04">令和7年4月1日　条例第99号</p>
<span class="taikei-item">第1編 総規/第1章 市制施行</span></div>
</div>
<div id="shoshi-inf" class="tab-body"><div class="shoshi">
<div><span class="enkaku-title">沿革情報</span></div>
<table><tr><td class="seitei-icon">◆</td><td>令和7年4月1日</td><td>条例第99号</td></tr></table>
</div></div><!-- /書誌情報 -->
</body></html>
"""

NEXT_HEADING = """
<html><head><title>東松島市休日検証条例</title></head><body>
<div id="primary" class="joubun showhistory"><div id="primaryInner"><div id="primaryInner2">
<div><div class="eline"><p><span>（市の休日）</span></p></div></div>
<div><div class="eline"><p><span>第1条</span>　<span>市の休日を定める。</span></p></div></div>
<div><div class="eline"><p><span>（期限の特例）</span></p></div></div>
<div><div class="eline"><p><span>第2条</span>　<span>期限の特例を定める。</span></p></div></div>
</div></div></div><!-- /本文 -->
<div id="shoshi-inf" class="tab-body"><div class="shoshi">
<div><span class="enkaku-title">沿革情報</span></div>
<table><tr><td class="seitei-icon">◆</td><td>平成17年4月1日</td><td>条例第2号</td></tr></table>
</div></div><!-- /書誌情報 -->
</body></html>
"""

RELATION_APPENDIX = """
<html><head><title>東松島市別表検証条例</title></head><body>
<div id="primary" class="joubun showhistory"><div id="primaryInner"><div id="primaryInner2">
<div><div class="eline"><p><span>（趣旨）</span></p></div></div>
<div><div class="eline"><p><span>第1条</span>　<span>手数料を徴収する。</span></p></div></div>
<div><div class="eline"><p><span><span class="word-space">附</span>則</span></p></div></div>
<div><div class="eline"><p><span>この条例は、公布の日から施行する。</span></p></div></div>
<div><div class="eline"><div class="num"><p><span>別表</span><span>(第2条関係)</span></p></div></div></div>
<div><div class="eline"><p><span>事務 名称 金額</span></p></div></div>
<div><div class="eline"><p><span>納税証明 手数料 300円</span></p></div></div>
</div></div></div><!-- /本文 -->
<div id="shoshi-inf" class="tab-body"><div class="shoshi">
<div><span class="enkaku-title">沿革情報</span></div>
<table>
<tr><td class="seitei-icon">◆</td><td>平成17年4月1日</td><td>条例第51号</td></tr>
<tr><td class="seitei-icon">◇</td><td>令和6年3月1日</td><td>条例第6号</td></tr>
</table>
</div></div><!-- /書誌情報 -->
</body></html>
"""

HISTORY_TABLE_WITH_APPENDIX_SHAPE = """
<html><head><title>東松島市沿革検証条例</title></head><body>
<div id="primary" class="joubun showhistory"><div id="primaryInner"><div id="primaryInner2">
<div><div class="eline"><p><span>第1条</span>　<span>本文である。</span></p></div></div>
<div><div class="eline"><p><span>別表第1</span></p></div></div>
<div><div class="eline"><p><span>1 手数料の名称</span></p></div></div>
</div></div></div><!-- /本文 -->
<div id="shoshi-inf" class="tab-body"><div class="shoshi">
<div><span class="enkaku-title">沿革情報</span></div>
<table><tr><td class="seitei-icon">◆</td><td>平成17年4月1日</td><td>条例第51号</td></tr></table>
<table><tr><td>1</td><td>手数料の名称</td></tr><tr><td>2</td><td>金額</td></tr></table>
</div></div><!-- /書誌情報 -->
</body></html>
"""

ITEM_MISMATCH = """
<html><head><title>東松島市号検証条例</title></head><body>
<div id="primary" class="joubun showhistory"><div id="primaryInner"><div id="primaryInner2">
<div><div class="eline"><div class="head"><p><span>○東松島市号検証条例</span></p></div></div></div>
<div><div class="eline"><div class="head"><p><span>令和7年4月1日</span></p></div></div></div>
<div><div class="eline"><div class="head"><p><span>条例第99号</span></p></div></div></div>
<div><div class="eline"><div class="article"><p><span>第1条</span></p><p><span>（１）　一つ目の号である。</span></p></div></div></div>
<div><div class="eline"><div class="item"><p><span>（２）</span>　<span>二つ目の号である。</span></p></div></div></div>
<div><div class="eline"><p><span><span class="word-space">附</span>則</span></p></div></div>
<div><div class="eline"><div class="clause"><p><span>この条例は、令和7年4月1日から施行する。</span></p></div></div></div>
</div></div></div><!-- /本文 -->
<div id="secondary"><h2 class="heading-lv2A">東松島市号検証条例</h2>
<p class="datenumber-area mt04">令和7年4月1日　条例第99号</p>
<span class="taikei-item">第1編 総規/第1章 市制施行</span></div>
</body></html>
"""

EMPTY_BODY = """
<html><head><title>東松島市空条例</title></head><body>
<div id="primary" class="joubun showhistory"><div id="primaryInner"><div id="primaryInner2">
</div></div></div><!-- /本文 -->
<div id="secondary"><h2 class="heading-lv2A">東松島市空条例</h2>
<p class="datenumber-area mt04">令和7年4月1日　条例第99号</p>
<span class="taikei-item">第1編 総規/第1章 市制施行</span></div>
</body></html>
"""

CHAPTER_LAW = """
<html><head><title>東松島市テスト要綱</title></head><body>
<div id="primary" class="joubun showhistory"><div id="primaryInner"><div id="primaryInner2">
<div><div class="eline"><div class="head"><p><span>○東松島市テスト要綱</span></p></div></div></div>
<div><div class="eline"><div class="head"><p><span>令和7年4月1日</span></p></div></div></div>
<div><div class="eline"><div class="head"><p><span>訓令甲第1号</span></p></div></div></div>
<div><div class="eline"><div class="chapter"><p class="num"><span>第1章</span>　<span>総則</span></p></div></div></div>
<div><div class="eline"><div class="article"><p class="title"><span>(趣旨)</span></p><p><span>第1条</span>　<span>この要綱は、テストに関する事項を定める。</span></p></div></div></div>
<div><div class="eline"><div class="chapter"><p class="num"><span>第2章</span>　<span>組織</span></p></div></div></div>
<div><div class="eline"><div class="article"><p class="title"><span>(組織)</span></p><p><span>第2条</span>　<span>組織は、次に掲げる職員をもって構成する。</span></p></div></div></div>
<div><div class="eline"><div class="clause"><p><span>2</span>　<span>前項の組織は、別に定める。</span></p></div></div></div>
</div></div></div><!-- /本文 -->
<div id="secondary"><h2 class="heading-lv2A">東松島市テスト要綱</h2>
<p class="datenumber-area mt04">令和7年4月1日　訓令甲第1号</p>
<span class="taikei-item">第1編 総規/第1章 市制施行</span></div>
</body></html>
"""

FORM_LAW = """
<html><head><title>東松島市テスト規則</title></head><body>
<div id="primary" class="joubun showhistory"><div id="primaryInner"><div id="primaryInner2">
<div><div class="eline"><div class="head"><p><span>○東松島市テスト規則</span></p></div></div></div>
<div><div class="eline"><div class="head"><p><span>令和7年4月1日</span></p></div></div></div>
<div><div class="eline"><div class="head"><p><span>規則第1号</span></p></div></div></div>
<div><div class="eline"><div class="article"><p class="title"><span>(趣旨)</span></p><p><span>第1条</span>　<span>この規則は、テストに関する事項を定める。</span></p></div></div></div>
<div><div class="eline"><div class="form_section"><p class="num"><a onClick="fileDownloadAction2('word/r122FG00000001.rtf');return false;" href="javascript:void(0);"><span>別表第1</span><span>(第1条関係)</span></a></p></div></div></div>
<div><div class="eline"><div id="e000000099" class="xref_frame cm"><p><img src="word/r122FG00000001s.png" alt="画像" class="xref_thumb"/></p></div></div></div>
</div></div></div><!-- /本文 -->
<div id="secondary"><h2 class="heading-lv2A">東松島市テスト規則</h2>
<p class="datenumber-area mt04">令和7年4月1日　規則第1号</p>
<span class="taikei-item">第1編 総規/第1章 市制施行</span></div>
</body></html>
"""


def primary_page(title: str, body: str) -> str:
    return (
        f"<!DOCTYPE html>\n<html><head><title>{title}</title></head>\n<body>\n"
        f'<div id="primary">\n{body}\n<!-- /本文 -->\n</div>\n</body></html>'
    )


def toc_row(cls: str, number: str, title: str, articles: str = "") -> str:
    range_span = f'<span class="p cm">{articles}</span>' if articles else ""
    return (
        f'<div><div class="eline"><div class="in-chapter"><p class="{cls}">'
        f'<span class="num cm">{number}</span>\u3000<span class="title cm">{title}</span>{range_span}'
        "</p></div></div></div>\n"
    )


def body_heading(kind: str, number: str, title: str) -> str:
    return (
        f'<div><div class="eline"><div class="{kind}"><p class="num">'
        f'<span class="num cm">{number}</span>\u3000<span class="title cm">{title}</span>'
        "</p></div></div></div>\n"
    )


def toc_article(label: str, heading: str, body: str) -> str:
    return (
        '<div><div class="eline"><div class="article">'
        f'<p class="title"><span class="cm">{heading}</span></p>'
        f'<p class="num"><span class="num cm">{label}</span>\u3000<span class="clause">'
        f'<span class="p cm">{body}</span></span></p>'
        "</div></div></div>\n"
    )


class ParseHonbunTest(unittest.TestCase):
    def test_numbered_ordinance(self) -> None:
        data = parse_honbun(FIXTURE, law_id="r122RG99999999", source_url="https://example.invalid/x.html")
        self.assertEqual(data["title"], "東松島市テスト条例")
        self.assertEqual(data["enacted_date"], "令和7年4月1日")
        self.assertEqual(data["ordinance_number"], "条例第1号")
        self.assertEqual(data["classification"], "第1編 総規/第1章 市制施行")
        self.assertEqual(data["article_count"], 1)
        article = data["articles"][0]
        self.assertEqual(article["label"], "第1条")
        self.assertEqual(article["heading"], "(趣旨)")
        self.assertEqual(len(article["paragraphs"][1]["items"]), 2)
        self.assertEqual(len(data["supplements"]), 1)

    def test_item_ending_with_parenthetical_is_not_heading(self) -> None:
        for variant, html, expected_suffix in (
            ("halfwidth", PAREN_ITEM, "(前号に掲げる日を除く。)"),
            ("fullwidth", PAREN_ITEM_FULLWIDTH, "（前号に掲げる日を除く。）"),
        ):
            with self.subTest(variant=variant):
                data = parse_honbun(html, law_id="r122RG00000002", source_url="https://example.invalid/2.html")
                article = data["articles"][0]
                items = article["paragraphs"][0]["items"]
                self.assertEqual([item["label"] for item in items], ["(1)", "(2)", "(3)"])
                self.assertTrue(items[2]["text"].endswith(expected_suffix))
                self.assertEqual(data["parse_warnings"], [])
        half = parse_honbun(PAREN_ITEM, law_id="r122RG00000002", source_url="https://example.invalid/2.html")
        self.assertIn("(3) 12月29日から翌年の1月3日までの日(前号に掲げる日を除く。)", half["articles"][0]["text"])
        self.assertEqual(half["articles"][1]["heading"], "(期限の特例)")

    def test_nested_and_mixed_parentheses_headings(self) -> None:
        for heading in ("(職員（非常勤）の勤務)", "（職員(非常勤)の勤務）"):
            with self.subTest(heading=heading):
                html = PAREN_ITEM.replace("(期限の特例)", heading)
                data = parse_honbun(html, law_id="r122RG00000002", source_url="https://example.invalid/2.html")
                self.assertEqual(data["articles"][1]["heading"], heading)
                self.assertEqual(data["parse_warnings"], [])

    def test_inline_mixed_parentheses_headings(self) -> None:
        cases = (
            ("（職員(非常勤)の勤務）", "職員の勤務条件は、別に定める。"),
            ("(職員（非常勤）の勤務)", "職員の勤務条件は、別に定める。"),
            ("(見出し）", "見出しに続く本文である。"),
            ("（見出し)", "見出しに続く本文である。"),
            ("（職員(非常勤）の勤務）", "職員の勤務条件は、別に定める。"),
        )
        for heading, body in cases:
            with self.subTest(heading=heading):
                html = PAREN_ITEM.replace(
                    "<p><span>第2条</span>　<span>期限の特例を定める。</span></p>",
                    f"<p><span>第2条</span>　<span>{heading}{body}</span></p>",
                )
                data = parse_honbun(html, law_id="r122RG00000002", source_url="https://example.invalid/2.html")
                article = data["articles"][1]
                self.assertEqual(article["heading"], heading)
                self.assertEqual(article["paragraphs"][0]["text"], body)
                self.assertEqual(data["parse_warnings"], [])

    def test_unnumbered_ordinance(self) -> None:
        data = parse_honbun(UNNUMBERED, law_id="r122RG00000001", source_url="https://example.invalid/1.html")
        self.assertEqual(data["article_count"], 0)
        self.assertIn("上河戸36番地1", data["body_text"])
        self.assertEqual(data["parse_warnings"], [])


class ParseWarningAndIntegrityTest(unittest.TestCase):
    def test_item_structure_mismatch_and_empty_body_warnings(self) -> None:
        mismatch = parse_honbun(ITEM_MISMATCH, law_id="r122RG00000002", source_url="https://example.invalid/mismatch.html")
        self.assertTrue(
            any(w.startswith("item_structure_mismatch:第1条:") for w in mismatch["parse_warnings"]),
            mismatch["parse_warnings"],
        )
        empty = parse_honbun(EMPTY_BODY, law_id="r122RG00000002", source_url="https://example.invalid/empty.html")
        self.assertEqual(empty["article_count"], 0)
        self.assertIn("no_articles_parsed", empty["parse_warnings"])

    def test_branch_fullwidth_appendix_and_history(self) -> None:
        data = parse_honbun(BRANCHED, law_id="r122RG00000002", source_url="https://example.invalid/branch.html")
        self.assertEqual([a["label"] for a in data["articles"]], ["第1条", "第2条の2", "第3条"])
        self.assertEqual(data["articles"][1]["number"], 2)
        self.assertEqual(data["articles"][1]["branch"], 2)
        third = data["articles"][2]
        self.assertEqual(third["paragraphs"][1]["number"], 2)
        self.assertEqual(third["paragraphs"][1]["items"], [{"label": "(1)", "text": "全角の号である。"}])
        self.assertEqual(len(data["appendix_tables"]), 1)
        self.assertIn("別表第1", data["appendix_tables"][0])
        self.assertEqual(data["history"], [{"date": "令和7年4月1日", "number": "条例第99号"}])
        self.assertEqual(data["parse_warnings"], [])

    def test_next_article_heading_is_not_appended_to_previous_text(self) -> None:
        data = parse_honbun(NEXT_HEADING, law_id="r122RG00000002", source_url="https://example.invalid/next.html")
        first, second = data["articles"][0], data["articles"][1]
        self.assertEqual(first["heading"], "（市の休日）")
        self.assertNotIn("期限の特例", first["text"])
        self.assertEqual(second["heading"], "（期限の特例）")
        self.assertIn("期限の特例を定める", second["text"])

    def test_relation_style_appendix_is_parsed_and_not_merged_into_supplement(self) -> None:
        data = parse_honbun(RELATION_APPENDIX, law_id="r122RG00000070", source_url="https://example.invalid/rel.html")
        self.assertEqual(len(data["appendix_tables"]), 1)
        self.assertTrue(data["appendix_tables"][0].startswith("別表(第2条関係)"))
        self.assertIn("納税証明", data["appendix_tables"][0])
        self.assertEqual(len(data["supplements"]), 1)
        self.assertNotIn("納税証明", data["supplements"][0])
        self.assertNotIn("別表", data["supplements"][0])
        self.assertEqual(data["parse_warnings"], [])

    def test_history_ignores_appendix_shaped_rows_and_handles_missing_history(self) -> None:
        data = parse_honbun(HISTORY_TABLE_WITH_APPENDIX_SHAPE, law_id="r122RG00000070", source_url="https://example.invalid/hist.html")
        self.assertEqual(data["history"], [{"date": "平成17年4月1日", "number": "条例第51号"}])
        nohist = """
<html><head><title>東松島市沿革なし条例</title></head><body>
<div id="primary" class="joubun"><div><p><span>第1条</span>　<span>本文である。</span></p></div></div><!-- /本文 -->
<table><tr><td>1</td><td>別表の行</td></tr></table>
</body></html>
"""
        empty_hist = parse_honbun(nohist, law_id="r122RG00000070", source_url="https://example.invalid/nohist.html")
        self.assertEqual(empty_hist["history"], [])
        self.assertEqual(empty_hist["appendix_tables"], [])


class ChapterAndResourceTest(unittest.TestCase):
    def test_chapters_are_not_mixed_into_article_paragraphs(self) -> None:
        data = parse_honbun(CHAPTER_LAW, law_id="r122RG00001013", source_url="https://example.invalid/1013.html")
        self.assertEqual([c["text"] for c in data.get("chapters") or []], ["第1章 総則", "第2章 組織"])
        first, second = data["articles"]
        self.assertEqual((first["chapter"], first["chapter_title"]), ("第1章", "総則"))
        self.assertEqual(second["chapter"], "第2章")
        for article in data["articles"]:
            self.assertNotIn("第1章", article["text"])
            for paragraph in article["paragraphs"]:
                self.assertNotIn("第1章", paragraph["text"])
                self.assertNotIn("第2章", paragraph["text"])
        self.assertEqual([w for w in data["parse_warnings"] if w.startswith("chapter_heading")], [])

    def test_form_resources_and_mapping(self) -> None:
        data = parse_honbun(FORM_LAW, law_id="r122RG00000308", source_url="https://example.invalid/308.html")
        resources = data.get("resources") or []
        self.assertEqual(len(resources), 1)
        self.assertEqual(resources[0]["href"], "word/r122FG00000001.rtf")
        self.assertEqual(resources[0]["image_url"], "word/r122FG00000001s.png")
        self.assertTrue(any(w.startswith("external_resource_only:") for w in data["parse_warnings"]))
        self.assertTrue(any("別表第1" in table for table in data["appendix_tables"]))

        self.assertEqual(appendix_table_key("別表第1(第2条関係)"), (1, 0))
        self.assertEqual(appendix_table_key("別表第1―1"), (1, 1))
        self.assertEqual(appendix_table_key("別表第1の2"), (1, 2))
        self.assertIsNone(appendix_table_key("別表(第2条関係)"))

        self.assertEqual(
            build_resource_map(
                ["別表第1(第2条関係)", "別表第1―1", "別表第1―2"],
                [
                    {"label": "様式第1号(第3条関係)", "kind": "form"},
                    {"label": "別表第1―2", "kind": "appendix"},
                    {"label": "別表第1", "kind": "appendix"},
                ],
            ),
            [2, None, 1],
        )
        self.assertEqual(
            build_resource_map(
                ["別表(第2条関係)"],
                [{"label": "様式第1号(第3条関係)", "kind": "form"}, {"label": "別表", "kind": "appendix"}],
            ),
            [1],
        )


class AmendmentAndStyleTest(unittest.TestCase):
    HTML_AMENDMENT = primary_page(
        "東松島市災害対策本部運営要綱",
        '<div class="chapter"><p class="num"><span>第2章</span> <span>本部</span></p></div>\n'
        "<p>第10条 本章は、災害対策本部の設置について定める。</p>\n"
        "<p>第11条 本部長は、本部の事務を総括する。</p>\n"
        "<p>(令8訓令甲23・一部改正)</p>\n"
        '<div class="chapter"><p class="num"><span>第3章</span> <span>非常配備態勢</span></p></div>\n'
        "<p>第12条 副本部長は、本部長を補佐する。</p>",
    )

    HTML_MIXED = primary_page(
        "東松島市災害対策本部運営要綱",
        "<p>第3条 別表に掲げる基準による。</p>\n"
        "<p>別表第1(第3条関係) 被害認定基準</p>\n"
        "<p>1 全壊 50パーセント以上</p>\n"
        '<div class="form_section"><p class="num"><a href="#" onClick="fileDownloadAction2(\'honbun_1.rtf\')">'
        "<span>様式第1号</span><span>(第14条関係)</span></a></p></div>\n"
        '<div class="form_section"><p class="num"><a href="#" onClick="fileDownloadAction2(\'honbun_2.rtf\')">'
        "<span>別表第2</span><span>(第5条関係)</span></a></p></div>\n"
        '<div id="e1" class="xref_frame cm"><p><img src="/reiki/honbun_1.png"></p></div>\n'
        '<div id="e2" class="xref_frame cm"><p><img src="/reiki/honbun_2.png"></p></div>',
    )

    def test_amendment_note_detection_across_eras(self) -> None:
        for note in (
            "(明42訓令甲3・一部改正)",
            "(大11訓令甲1・一部改正)",
            "(令8訓令甲23・一部改正)",
            "（平成30条例第12号）",
            "(令5訓令甲3・全部改正)",
        ):
            self.assertTrue(is_amendment_note(note), note)
        for non_note in ("(目的)", "(貸付条件)", "第12条の2))"):
            self.assertFalse(is_amendment_note(non_note), non_note)

    def test_amendment_note_stays_in_article_and_keeps_chapter(self) -> None:
        law = parse_honbun(self.HTML_AMENDMENT, law_id="r122RG00001013", source_url="https://example.test/1013.html")
        by_label = {a["label"]: a for a in law["articles"]}
        self.assertEqual(list(by_label), ["第10条", "第11条", "第12条"])
        self.assertEqual((by_label["第10条"]["heading"], by_label["第12条"]["heading"]), ("", ""))
        self.assertIn("一部改正", by_label["第11条"]["text"])
        self.assertNotIn("一部改正", by_label["第12条"]["text"])
        self.assertEqual(by_label["第10条"]["chapter"], "第2章")
        self.assertEqual((by_label["第12条"]["chapter"], by_label["第12条"]["chapter_title"]), ("第3章", "非常配備態勢"))

        plain = parse_honbun(
            primary_page("要綱", "<p>(目的)</p>\n<p>第1条 この要綱は、本部の運営について定める。</p>"),
            law_id="r122RG00001013",
            source_url="https://example.test/1013.html",
        )
        self.assertEqual(plain["articles"][0]["heading"], "(目的)")

    def test_style_sections_and_appendix_resource_index(self) -> None:
        law = parse_honbun(self.HTML_MIXED, law_id="r122RG00001013", source_url="https://example.test/1013.html")
        self.assertEqual(len(law["appendix_tables"]), 2)
        self.assertTrue(law["appendix_tables"][0].startswith("別表第1"))
        self.assertTrue(law["appendix_tables"][1].startswith("別表第2"))
        self.assertNotIn("様式第1号", law["appendix_tables"][0])
        self.assertTrue(law["appendix_styles"][0].startswith("様式第1号"))
        self.assertEqual(len(law["resources"]), 2)
        form, table = law["resources"]
        self.assertEqual((form["kind"], form["table_number"], form["seq"]), ("form", None, 1))
        self.assertEqual((table["kind"], table["table_number"], table["image_url"]), ("appendix", 2, "/reiki/honbun_2.png"))
        self.assertEqual(law["appendix_table_resource_index"], [None, 1])

    def test_style_section_boundary(self) -> None:
        for heading in ("様式第1号(第14条関係)", "様式第1号の2（第3条関係）", "様式第1号"):
            self.assertIsNotNone(STYLE_SECTION_RE.match(heading), heading)
        for prose in ("様式第1号により定める。", "様式は別に定める。"):
            self.assertIsNone(STYLE_SECTION_RE.match(prose), prose)


class TocAlignmentTest(unittest.TestCase):
    HTML = primary_page(
        "東松島市立学校の管理に関する規則",
        '<div><div class="eline"><div class="toc"><p class="title"><span class="cm">目次</span></p></div></div></div>\n'
        + toc_row("toc_item-chapter", "第1章", "総則", "(第1条)")
        + toc_row("toc_item-chapter", "第2章", "小学校及び中学校")
        + toc_row("toc_item-section", "第1節", "学年、学期及び休業日", "(第2条―第5条)")
        + toc_row("toc_item-section", "第4節", "学校の組織編成", "(第6条)")
        + '<div><div class="eline"><div class="in-chapter"><p class="toc_item-supplement"><span class="p cm">附則</span></p></div></div></div>\n'
        + body_heading("chapter", "第1章", "総則")
        + toc_article("第1条", "(目的)", "この規則は、小学校及び中学校の管理運営について定める。")
        + body_heading("chapter", "第2章", "小学校及び中学校")
        + body_heading("section", "第1節", "学年、学期及び休業日")
        + toc_article("第2条", "(学年及び学期)", "学年は、4月1日に始まり、翌年3月31日に終わる。")
        + toc_article("第3条", "(休業日)", "休業日は、次に掲げるとおりとする。")
        + body_heading("section", "第4節", "学校の組織編制")
        + toc_article("第6条", "(組織)", "学校に、校長、教頭及び教諭を置く。")
        + '<div><div class="eline"><p class="p">附則</p></div></div>\n'
        + '<div><div class="eline"><p class="p">この規則は、公布の日から施行する。</p></div></div>',
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.law = parse_honbun(cls.HTML, law_id="r122RG00000093", source_url="https://example.test/reiki_honbun/r122RG00000093.html")
        cls.by_label = {a["label"]: a for a in cls.law["articles"]}

    def test_toc_does_not_corrupt_chapters_sections_supplements_or_articles(self) -> None:
        first = self.by_label["第1条"]
        self.assertEqual((first["chapter"], first["chapter_title"], first["section"]), ("第1章", "総則", ""))
        second = self.by_label["第2条"]
        self.assertEqual((second["chapter"], second["chapter_title"], second["section"], second["section_title"]), ("第2章", "小学校及び中学校", "第1節", "学年、学期及び休業日"))
        sixth = self.by_label["第6条"]
        self.assertEqual((sixth["chapter"], sixth["section"], sixth["section_title"]), ("第2章", "第4節", "学校の組織編制"))
        self.assertEqual(len(self.law["supplements"]), 1)
        self.assertTrue(self.law["supplements"][0].startswith("附則"))
        self.assertEqual([w for w in self.law["parse_warnings"] if w.startswith("chapter_heading_unstructured")], [])
        titles = [c["title"] for c in self.law["chapters"]]
        self.assertIn("学校の組織編制", titles)
        self.assertNotIn("学校の組織編成", titles)
        for article in self.law["articles"]:
            text = article.get("text") or ""
            self.assertNotIn("目次", text)
            self.assertNotIn("第2章", text)



class ArticleBranchChainAndSupplementTest(unittest.TestCase):
    """Issues #95 and #97: keep multi-level branches and keep supplement articles out of body."""

    FIXTURE_95_97 = primary_page(
        "東松島市テスト規則",
        '<div><div class="eline"><div class="head"><p><span>○東松島市テスト規則</span></p></div></div></div>\n'
        '<div><div class="eline"><div class="head"><p><span>令和7年4月1日</span></p></div></div></div>\n'
        '<div><div class="eline"><div class="head"><p><span>規則第1号</span></p></div></div></div>\n'
        '<div><div class="eline"><div class="article"><p class="title"><span>(基本給)</span></p><p><span>第9条の2</span>　<span>基本給は、この規則の定めるところによる。</span></p></div></div></div>\n'
        '<div><div class="eline"><div class="article"><p class="title"><span>(級別定数)</span></p><p><span>第9条の2の2</span>　<span>級別定数は、別表第2に定めるところによる。</span></p></div></div></div>\n'
        '<div><div class="eline"><div class="article"><p class="title"><span>(削除)</span></p><p><span>第9条の2の3</span>　<span>削除</span></p></div></div></div>\n'
        '<div><div class="eline"><p><span><span class="word-space">附</span>則</span></p></div></div>\n'
        '<div><div class="eline"><div class="head"><p><span>(施行期日)</span></p></div></div></div>\n'
        '<div><div class="eline"><p><span><span>第1条</span>　<span>この規則は、令和7年4月1日から施行する。</span></p></div></div></div>\n'
        '<div><div class="eline"><p><span><span>第2条</span>　<span>この規則の施行に関し必要な経過措置は、市長が定める。</span></p></div></div></div>',
    )

    def test_two_level_branch_labels_and_supplement_isolation(self) -> None:
        law = parse_honbun(self.FIXTURE_95_97, law_id="r122RG00000999", source_url="https://example.test/999")
        labels = [article["label"] for article in law["articles"]]
        self.assertEqual(labels, ["第9条の2", "第9条の2の2", "第9条の2の3"])
        self.assertEqual(len(labels), len(set(labels)))
        for article in law["articles"]:
            first = article["paragraphs"][0]["text"] if article["paragraphs"] else ""
            self.assertFalse(first.startswith("の"), article)
        self.assertIsNotNone(STYLE_SECTION_RE.match("様式第5号の1の2"))
        self.assertIsNotNone(STYLE_SECTION_RE.match("様式第5号の1"))
        supplements = law["supplements"]
        self.assertEqual(len(supplements), 1)
        self.assertIn("第1条", supplements[0])
        self.assertIn("令和7年4月1日から施行する", supplements[0])
        self.assertIn("第2条", supplements[0])


class SupplementOnlyOrdinanceTest(unittest.TestCase):
    """A 抄 amendment ordinance carries its whole body inside 附則 (issue #95 follow-up)."""

    FIXTURE = primary_page(
        "刑法等の一部を改正する法律の施行に伴う関係条例の整理に関する条例　抄",
        '<div><div class="eline"><p><span>○刑法等の一部を改正する法律の施行に伴う関係条例の整理に関する条例　抄</span></p></div></div>\n'
        '<div><div class="eline"><div class="head"><p><span>令和7年4月1日</span></p></div></div></div>\n'
        '<div><div class="eline"><div class="head"><p><span>条例第1号</span></p></div></div></div>\n'
        '<div><div class="eline"><p><span><span class="word-space">附</span>則</span></p></div></div>\n'
        '<div><div class="eline"><div class="head"><p><span>(施行期日)</span></p></div></div></div>\n'
        '<div><div class="eline"><p><span><span>第1条</span>　<span>この条例は、刑法等の一部を改正する法律の施行の日から施行する。</span></p></div></div></div>\n'
        '<div><div class="eline"><p><span><span>第2条</span>　<span>この条例の施行に関し必要な経過措置は、市長が定める。</span></p></div></div></div>',
    )

    def test_supplement_only_law_is_not_flag_for_no_articles(self) -> None:
        law = parse_honbun(self.FIXTURE, law_id="r122RG00001925", source_url="https://example.test/1925")
        self.assertEqual(law["article_count"], 0)
        self.assertEqual(len(law["supplements"]), 1)
        self.assertIn("第1条", law["supplements"][0])
        self.assertIn("刑法等の一部を改正する法律", law["supplements"][0])
        self.assertNotIn("no_articles_parsed", law["parse_warnings"])

    def test_law_without_any_structured_content_is_still_flagged(self) -> None:
        law = parse_honbun(EMPTY_BODY, law_id="r122RG00000002", source_url="https://example.test/empty")
        self.assertIn("no_articles_parsed", law["parse_warnings"])


if __name__ == "__main__":
    unittest.main()


class StructureBoundaryAndTableContextTest(unittest.TestCase):
    """Issue #110: prevent prose references and table cells from splitting body structure."""

    REALISTIC_BODY_AND_TABLES = primary_page(
        "東松島市交付要綱",
        '<div><div class="eline"><div class="head"><p><span>○東松島市交付要綱</span></p></div></div></div>\n'
        '<div><div class="eline"><div class="head"><p><span>令和7年4月1日</span></p></div></div></div>\n'
        '<div><div class="eline"><div class="head"><p><span>訓令甲第1号</span></p></div></div></div>\n'
        '<div><div class="eline"><div class="article"><p class="title"><span class="cm">(交付金の額)</span></p>'
        '<p class="num"><span class="num cm">第7条</span>　<span class="clause"><span class="p cm">次の各号による。</span></span></p></div></div></div>\n'
        '<div><div class="eline"><div class="item"><p class="num"><span class="num cm">(1)</span>　<span class="p cm">ア 交付額</span></p></div></div></div>\n'
        '<div><div class="eline"><p class="p"><span class="p cm"><a href="#e1" class="inline quote">別表第1</a>に定める10アール当たり交付単価に面積を乗じて得た額。</span></p></div></div>\n'
        '<div><div class="eline"><div class="article"><p class="title"><span class="cm">(申請手続)</span></p>'
        '<p class="num"><span class="num cm">第8条</span>　<span class="clause"><span class="p cm">市長に申請する。</span></span></p></div></div></div>\n'
        '<div><div class="eline"><div class="article"><p class="num"><span class="num cm">第9条から第11条まで</span>　<span class="clause"><span class="p cm">削除</span></span></p></div></div></div>\n'
        '<div><div class="eline"><div class="article"><p class="title"><span class="cm">(読替え)</span></p>'
        '<p class="num"><span class="num cm">第12条</span>　<span class="clause"><span class="p cm">次の表のとおり読み替える。</span></span></p></div></div></div>\n'
        '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table>'
        '<tr><td><p class="p"><a class="inline quote">第12条第1項</a></p></td><td><p class="p">旧文言</p></td><td><p class="p">新文言</p></td></tr>'
        '<tr><td><p class="p"><a class="inline quote">第2条</a><span>(見出しを含む。)</span></p></td><td><p class="p">A</p></td><td><p class="p">B</p></td></tr>'
        '<tr><td><p class="p">第8条、第9条</p></td><td><p class="p">C</p></td><td><p class="p">D</p></td></tr>'
        '</table></div></div></div></div>\n'
        '<div><div class="eline"><p class="s-head"><span class="title cm"><span class="word-space">附</span>則</span></p></div></div>\n'
        '<div><div class="eline"><div class="clause"><p class="p">施行する。</p></div></div></div>\n'
        '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table>'
        '<tr><td><p class="p">附則第12条第1項</p></td><td><p class="p">特例</p></td></tr>'
        '</table></div></div></div></div>\n'
        '<div><div class="eline"><p class="s-head"><span class="title cm"><span class="word-space">附</span>則</span><span class="date cm">(平成18年3月20日</span><span class="number cm">条例第10号)</span></p></div></div>\n'
        '<div><div class="eline"><div class="table_section"><p class="num"><span class="num cm">附則別表第1</span><span class="table-title cm">(附則第2条関係)</span></p></div></div></div>\n'
        '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table><tr><td><p class="p">切替内容</p></td></tr></table></div></div></div></div>\n'
        '<div><div class="eline"><div class="table_section"><p class="num"><span class="num cm">別表第1</span><span class="table-title cm">(第7条関係)</span></p></div></div></div>\n'
        '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table><tr><td><p class="p">10a当たり 3,000円</p></td></tr></table></div></div></div></div>\n'
        '<div><div class="eline"><div class="table_section"><p class="num"><span class="num cm">別表第2</span><span class="table-title cm">(第7条関係)</span></p></div></div></div>\n'
        '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table>'
        '<tr><td><p class="p">別表第1に規定する地域</p></td><td><p class="p">別表第1に準ずる。</p></td></tr>'
        '</table></div></div></div></div>',
    )

    def test_realistic_html_preserves_articles_deleted_range_supplements_and_tables(self) -> None:
        law = parse_honbun(
            self.REALISTIC_BODY_AND_TABLES,
            law_id="r122RG00001796",
            source_url="https://example.test/reiki_honbun/r122RG00001796.html",
        )
        labels = [article["label"] for article in law["articles"]]
        self.assertEqual(labels, ["第7条", "第8条", "第9条", "第12条"])
        self.assertEqual(len(labels), len(set(labels)))
        by_label = {article["label"]: article for article in law["articles"]}
        self.assertIn("別表第1に定める10アール当たり交付単価", by_label["第7条"]["text"])
        self.assertEqual(by_label["第9条"]["text"], "第9条から第11条まで 削除")
        self.assertIn("第12条第1項", by_label["第12条"]["text"])
        self.assertIn("第2条(見出しを含む。)", by_label["第12条"]["text"])
        self.assertEqual(by_label["第12条"]["heading"], "(読替え)")

        self.assertEqual(len(law["supplements"]), 2)
        self.assertIn("附則第12条第1項", law["supplements"][0])
        self.assertTrue(law["supplements"][1].startswith("附則(平成18年3月20日"))

        self.assertEqual(len(law["appendix_tables"]), 3)
        self.assertTrue(law["appendix_tables"][0].startswith("附則別表第1(附則第2条関係)"))
        self.assertTrue(law["appendix_tables"][1].startswith("別表第1(第7条関係)"))
        self.assertTrue(law["appendix_tables"][2].startswith("別表第2(第7条関係)"))
        self.assertIn("別表第1に規定する地域", law["appendix_tables"][2])
        self.assertIn("別表第1に準ずる。", law["appendix_tables"][2])
        self.assertEqual(law["parse_warnings"], [])

        # Rows are recovered per appendix entry from its own <table> only:
        # the tables inside 第12条 and the first 附則 keep their text in those
        # blocks and never leak into appendix_table_rows.
        self.assertEqual(
            law["appendix_table_rows"],
            [
                [["切替内容"]],
                [["10a当たり 3,000円"]],
                [["別表第1に規定する地域", "別表第1に準ずる。"]],
            ],
        )
        # Flattening the rows reproduces the appendix text lines after the
        # label line, so rows and text can never disagree.
        for text, rows in zip(law["appendix_tables"], law["appendix_table_rows"]):
            flat = [line for row in rows for cell in row for line in cell.split("\n")]
            self.assertEqual(flat, text.split("\n")[1:])

    def test_appendix_rows_skip_colspec_keep_paragraphs_and_raw_rowspan(self) -> None:
        html = primary_page(
            "東松島市手数料テスト条例",
            '<div><div class="eline"><div class="article"><p class="num"><span class="num cm">第1条</span>　<span class="clause"><span class="p cm">手数料を徴収する。</span></span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_section"><p class="num"><span class="num cm">別表</span><span class="table-title cm">(第1条関係)</span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table class="b-on">'
            '<thead><tr class="fixed-colspec"><td style="width:6%"></td><td style="width:94%"></td></tr></thead>'
            '<tr><td><p class="p">号</p></td><td><p class="p">金額</p></td></tr>'
            '<tr><td rowspan="2"><p class="p">1</p></td><td><p class="p">第一行</p><p class="p">第二行</p></td></tr>'
            '<tr><td><p class="p">追加行</p></td></tr>'
            '</table></div></div></div></div>',
        )
        law = parse_honbun(html, law_id="r122RG00000070", source_url="https://example.test/70.html")
        self.assertEqual(len(law["appendix_tables"]), 1)
        # The all-empty colspec row is dropped, a multi-paragraph cell keeps
        # its paragraphs joined by "\n", and the rowspan cell appears once,
        # in its source row (spans are not expanded).
        self.assertEqual(
            law["appendix_table_rows"],
            [[["号", "金額"], ["1", "第一行\n第二行"], ["追加行"]]],
        )
        flat = [line for row in law["appendix_table_rows"][0] for cell in row for line in cell.split("\n")]
        self.assertEqual(flat, law["appendix_tables"][0].split("\n")[1:])

    def test_fallback_regex_guards_for_plain_html_without_semantic_classes(self) -> None:
        html = primary_page(
            "簡易HTMLテスト条例",
            "<p>(趣旨)</p>\n"
            "<p>第1条 この条例は、別表第1に定める事項について規定する。</p>\n"
            "<p>別表第1に定める額を基礎とする。</p>\n"
            "<p>第2条 次の表により読み替える。</p>\n"
            "<table><tr><td><p>第2条(見出しを含む。)</p></td><td><p>第1条第1項</p></td></tr></table>\n"
            "<p>附則</p>\n"
            "<p>この条例は公布の日から施行する。</p>\n"
            "<table><tr><td><p>附則第3条第1項</p></td></tr></table>\n"
            "<p>別表第1(第1条関係)</p>\n"
            "<p>1 基本単価 1,000円</p>",
        )
        law = parse_honbun(html, law_id="r122RG00009998", source_url="https://example.test/9998.html")
        self.assertEqual([a["label"] for a in law["articles"]], ["第1条", "第2条"])
        self.assertIn("別表第1に定める額を基礎とする。", law["articles"][0]["text"])
        self.assertIn("第2条(見出しを含む。)", law["articles"][1]["text"])
        self.assertEqual(len(law["supplements"]), 1)
        self.assertIn("附則第3条第1項", law["supplements"][0])
        self.assertEqual(len(law["appendix_tables"]), 1)
        self.assertTrue(law["appendix_tables"][0].startswith("別表第1(第1条関係)"))
        self.assertEqual(law["parse_warnings"], [])
        # A text-only appendix (no <table> in the source) carries no rows.
        self.assertEqual(law["appendix_table_rows"], [None])

    def test_annex_appendix_does_not_steal_unnumbered_main_appendix_resource(self) -> None:
        html = primary_page(
            "東松島市テスト条例",
            '<div><div class="eline"><div class="article"><p class="num"><span class="num cm">第1条</span>　<span class="clause">本文。</span></p></div></div></div>\n'
            '<div><div class="eline"><p class="s-head"><span class="title cm"><span class="word-space">附</span>則</span></p></div></div>\n'
            '<div><div class="eline"><div class="table_section"><p class="num"><span class="num cm">附則別表</span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_frame"><table><tr><td><p class="p">内容</p></td></tr></table></div></div></div>\n'
            '<div><div class="eline"><div class="form_section"><p class="num"><a href="#" onClick="fileDownloadAction2(\'main.rtf\')"><span>別表</span><span>(第1条関係)</span></a></p></div></div></div>',
        )
        law = parse_honbun(html, law_id="r122RG00009997", source_url="https://example.test/9997.html")
        self.assertEqual(len(law["appendix_tables"]), 2)
        self.assertEqual(law["appendix_table_resource_index"], [None, 0])


class FigureAppendixTest(unittest.TestCase):
    """Issue #129: a figure_frame-only appendix gets an image resource."""

    SOURCE_URL = "https://example.invalid/reiki_honbun/r122RG00000769.html"
    FIGURE_LINE = (
        '<div><div class="eline"><div id="e000002185" class="figure_frame cm">'
        '<p><img src="word/r122IG00000126.jpg" alt="画像"/></p></div></div></div>'
    )

    def load_fixture(self, name: str) -> str:
        return (Path(__file__).resolve().parent / "fixtures" / name).read_text(encoding="utf-8")

    def parse_fixture(self, name: str) -> dict:
        return parse_honbun(self.load_fixture(name), law_id="r122RG00000769", source_url=self.SOURCE_URL)

    def parse_variant(self, old: str, new: str) -> dict:
        html = self.load_fixture("figure_appendix_law.html")
        variant = html.replace(old, new)
        self.assertNotEqual(variant, html, "fixture replacement did not apply")
        return parse_honbun(variant, law_id="r122RG00000769", source_url=self.SOURCE_URL)

    def test_figure_only_appendix_gets_image_resource_and_external_warning(self) -> None:
        law = self.parse_fixture("figure_appendix_law.html")
        self.assertEqual(law["appendix_tables"][1], "別表第2(第20条関係)\n保存文書背表紙(例示)")
        self.assertTrue(law["appendix_tables"][0].startswith("別表第1(第7条関係)"))
        self.assertIn("永年保存", law["appendix_tables"][0])
        self.assertEqual(len(law["resources"]), 1)
        resource = law["resources"][0]
        self.assertEqual(resource["label"], "別表第2(第20条関係)")
        self.assertEqual(resource["kind"], "appendix")
        self.assertEqual(resource["table_number"], 2)
        self.assertEqual(resource["table_branch"], 0)
        self.assertEqual(resource["href"], "")
        self.assertEqual(resource["image_url"], "word/r122IG00000126.jpg")
        self.assertEqual(resource["source_url"], self.SOURCE_URL)
        self.assertEqual(law["appendix_table_resource_index"], [None, 0])
        self.assertTrue(any(w.startswith("external_resource_only:別表第2") for w in law["parse_warnings"]))
        self.assertFalse(any(w.startswith("figure_") for w in law["parse_warnings"]))

    def test_article_body_figure_is_not_attached_to_any_appendix(self) -> None:
        law = self.parse_fixture("figure_article_body_law.html")
        self.assertEqual(law["resources"], [])
        self.assertEqual(law["appendix_table_resource_index"], [None])
        self.assertEqual(law["parse_warnings"], [])
        self.assertIn("甲区域", law["appendix_tables"][0])
        article = {a["label"]: a for a in law["articles"]}["第2条"]
        self.assertIn("対象区域は、次の図のとおりとする。", article["text"])
        self.assertIn("前項の図は、市役所に備え置く。", article["text"])

    def test_multiple_figures_in_one_appendix_all_become_resources(self) -> None:
        second = (
            '<div><div class="eline"><div class="figure_frame cm">'
            '<p><img src="word/r122IG00000999.jpg" alt="画像2"/></p></div></div></div>'
        )
        law = self.parse_variant(self.FIGURE_LINE, self.FIGURE_LINE + "\n" + second)
        self.assertEqual(len(law["resources"]), 2)
        self.assertEqual(
            [r["image_url"] for r in law["resources"]],
            ["word/r122IG00000126.jpg", "word/r122IG00000999.jpg"],
        )
        self.assertEqual([r["label"] for r in law["resources"]], ["別表第2(第20条関係)"] * 2)
        self.assertLess(law["resources"][0]["seq"], law["resources"][1]["seq"])
        # The map contract is unchanged: it points at the first panel.
        self.assertEqual(law["appendix_table_resource_index"], [None, 0])
        self.assertFalse(any(w.startswith("figure_image_unattached:") for w in law["parse_warnings"]))
        self.assertFalse(any(w.startswith("figure_") for w in law["parse_warnings"]))

    def test_multi_panel_appendices_like_r122rg00000289(self) -> None:
        law = parse_honbun(
            self.load_fixture("figure_multi_appendix_law.html"),
            law_id="r122RG00000289",
            source_url=self.SOURCE_URL,
        )
        self.assertEqual(len(law["appendix_tables"]), 2)
        self.assertTrue(law["appendix_tables"][0].startswith("別表第2(第11条関係)(投票所の配置図)"))
        self.assertTrue(law["appendix_tables"][1].startswith("別表第3(第37条関係)(選挙会場の配置)"))
        self.assertEqual(len(law["resources"]), 6)
        self.assertEqual(
            [r["image_url"] for r in law["resources"]],
            [
                "word/r122IG00000069.jpg",
                "word/r122IG00000070.jpg",
                "word/r122IG00000071.jpg",
                "word/r122IG00000072.jpg",
                "word/r122IG00000073.jpg",
                "word/r122IG00000074.jpg",
            ],
        )
        self.assertEqual([r["table_number"] for r in law["resources"]], [2, 2, 2, 3, 3, 3])
        self.assertEqual(law["appendix_table_resource_index"], [0, 3])
        self.assertFalse(any(w.startswith("figure_") for w in law["parse_warnings"]))
        self.assertTrue(any(w.startswith("external_resource_only:別表第2") for w in law["parse_warnings"]))
        self.assertTrue(any(w.startswith("external_resource_only:別表第3") for w in law["parse_warnings"]))

    def test_extra_caption_beyond_figure_count_stays_unverified(self) -> None:
        # Two figures but three caption lines, all before the figures: the
        # extra line cannot be a per-figure caption, and no body text follows
        # the figures, so the unverified warning must still fire.
        second = (
            '<div><div class="eline"><div class="figure_frame cm">'
            '<p><img src="word/r122IG00000999.jpg" alt="画像2"/></p></div></div></div>'
        )
        extra = '<div><div class="eline"><p><span>補足説明の行である。</span></p></div></div>'
        law = self.parse_variant(
            self.FIGURE_LINE,
            extra + "\n" + extra.replace("補足説明の行である。", "もう1行の補足である。") + "\n" + self.FIGURE_LINE + "\n" + second,
        )
        self.assertEqual(len(law["resources"]), 2)
        self.assertIn("figure_caption_lines_unverified:別表第2(第20条関係)", law["parse_warnings"])

    def test_figure_inside_prose_appendix_is_complete_without_warning(self) -> None:
        # r122RG00000758 別紙 shape: substantive prose lines follow the figure,
        # which verifies the appendix is not a caption-only figure table.
        extra = '<div><div class="eline"><p><span>本文の続きの行である。</span></p></div></div>'
        law = self.parse_variant(self.FIGURE_LINE, self.FIGURE_LINE + "\n" + extra + "\n" + extra)
        self.assertEqual(law["appendix_table_resource_index"], [None, 0])
        self.assertFalse(any(w.startswith("figure_") for w in law["parse_warnings"]))
        self.assertFalse(any(w.startswith("external_resource_only") for w in law["parse_warnings"]))

    def test_unresolved_figure_src_warns_and_creates_no_resource(self) -> None:
        for src, expected in (
            ("data:image/jpeg;base64,AAAA", "figure_image_unresolved:data:image/jpeg;base64,AAAA"),
            ("https://example.invalid/x.jpg", "figure_image_unresolved:https://example.invalid/x.jpg"),
        ):
            with self.subTest(src=src):
                law = self.parse_variant("word/r122IG00000126.jpg", src)
                self.assertEqual(law["resources"], [])
                self.assertEqual(law["appendix_table_resource_index"], [None, None])
                self.assertIn(expected, law["parse_warnings"])
        with self.subTest(src="(empty)"):
            law = self.parse_variant(' src="word/r122IG00000126.jpg"', "")
            self.assertEqual(law["resources"], [])
            self.assertIn("figure_image_unresolved:(empty)", law["parse_warnings"])

    def test_two_caption_lines_stay_complete_with_unverified_warning(self) -> None:
        caption_line = '<div><div class="eline"><p><span id="e000002183" class="p cm">保存文書背表紙(例示)</span></p></div></div>'
        extra = '<div><div class="eline"><p><span>補足説明の行である。</span></p></div></div>'
        law = self.parse_variant(caption_line, caption_line + "\n" + extra)
        self.assertEqual(law["appendix_table_resource_index"], [None, 0])
        self.assertEqual(law["resources"][0]["image_url"], "word/r122IG00000126.jpg")
        self.assertFalse(any(w.startswith("external_resource_only") for w in law["parse_warnings"]))
        self.assertIn("figure_caption_lines_unverified:別表第2(第20条関係)", law["parse_warnings"])

    def test_image_plus_real_table_stays_complete_but_keeps_resource(self) -> None:
        table_line = '<div><div class="eline"><table><tr><th>区分</th></tr><tr><td>実表の値</td></tr></table></div></div>'
        law = self.parse_variant("</div></div></div><!-- /本文 -->", table_line + "\n</div></div></div><!-- /本文 -->")
        self.assertEqual(law["appendix_table_resource_index"], [None, 0])
        self.assertEqual(law["resources"][0]["image_url"], "word/r122IG00000126.jpg")
        self.assertIn("実表の値", law["appendix_tables"][1])
        self.assertFalse(any(w.startswith("external_resource_only") for w in law["parse_warnings"]))

    def test_unified_predicate_boundaries(self) -> None:
        image = {"href": "", "image_url": "word/x.jpg"}
        href_only = {"href": "word/x.rtf", "image_url": ""}
        self.assertFalse(is_external_resource_only("別表第1\n本文", None, True))
        self.assertTrue(is_external_resource_only("別表第1", href_only, False))
        self.assertTrue(is_external_resource_only("別表第1", href_only, True))
        self.assertFalse(is_external_resource_only("別表第1\nキャプション", href_only, True))
        self.assertTrue(is_external_resource_only("別表第1\nキャプション", image, True))
        self.assertFalse(is_external_resource_only("別表第1\nキャプション", image, False))
        self.assertFalse(is_external_resource_only("別表第1\nキャプション\nもう1行", image, True))
        self.assertTrue(is_external_resource_only("別表第1\n\n", image, True))
        # Multi-figure: one caption line per panel is the allowance.
        self.assertTrue(is_external_resource_only("別表第1\nその1\nその2\nその3", image, True, 3))
        self.assertTrue(is_external_resource_only("別表第1\nその1\nその2", image, True, 3))
        self.assertFalse(is_external_resource_only("別表第1\nその1\nその2\nその3", image, True, 2))
        self.assertFalse(is_external_resource_only("別表第1\nその1\nその2\nその3", image, True))
        self.assertFalse(is_external_resource_only("別表第1\nその1\nその2\nその3", image, False, 3))


# Synthetic page shaped like the real anatomy in DESIGN-d1-amendment.md:
# head/title + chrome, primary (head/article lines + table_section +
# form_section), secondary (h2 + datenumber), tab-area TOC, shoshi block
# (taikei span + history table), duplicate main_rules rendering. The
# *-marker strings occur only in regions excluded from the body layer.
REAL_PRIMARY = (
    '<div id="primary" class="joubun showhistory"><div id="primaryInner">'
    "<p>○東松島市テスト条例</p><p>令和7年4月1日</p><p>条例第1号</p>"
    '<div class="article"><p class="title"><span>(趣旨)</span></p><p><span>第1条</span>　本文。</p></div>'
    '<div class="table_section"><p><span>別表第1</span></p><table><tr><td>項目</td></tr></table></div>'
    '<div class="form_section"><p class="num"><span>様式第1号</span></p></div>'
    "</div></div><!-- /本文 -->"
)
REAL_SECONDARY = (
    '<div class="secondary"><div class="heading-area">'
    '<h2 class="heading-lv2A">東松島市テスト条例</h2>'
    '<p class="datenumber-area mt04">令和7年4月1日　条例第1号</p>'
    "</div></div>"
)
REAL_PAGE = (
    "<html><head><title>head-marker-title</title></head><body><p>chrome-marker</p>"
    + REAL_PRIMARY
    + REAL_SECONDARY
    + '<div class="tab-area"><p class="toc_item-chapter">toc-marker</p></div>'
    + '<div id="shoshi-inf" class="tab-body"><div class="shoshi"><div>'
    + '<span class="taikei-item">第1編 総規</span></div>'
    + "<table><tr><td>◆</td><td>令和7年4月1日</td><td>条例第1号</td></tr></table>"
    + "</div></div><!-- /書誌情報 -->"
    + '<div class="main_rules"><p>duplicate-marker</p></div>'
    + "</body></html>"
)


class BodyLayerExtractionTest(unittest.TestCase):
    def test_returns_primary_plus_secondary_verbatim_and_excludes_the_rest(self) -> None:
        layer = extract_body_layer(REAL_PAGE)
        self.assertEqual(layer, REAL_PRIMARY + REAL_SECONDARY)
        for marker in ("head-marker-title", "chrome-marker", "toc-marker", "duplicate-marker", "taikei-item", "shoshi-inf", "main_rules"):
            self.assertNotIn(marker, layer)

    def test_accepts_id_secondary_variant_used_by_repo_fixtures(self) -> None:
        page = REAL_PAGE.replace('<div class="secondary">', '<div id="secondary">')
        expected = REAL_PRIMARY + REAL_SECONDARY.replace('<div class="secondary">', '<div id="secondary">')
        self.assertEqual(extract_body_layer(page), expected)

    def test_fails_when_primary_is_missing(self) -> None:
        pages = (
            "<html><body><p>primary なし</p></body></html>",
            REAL_PAGE.replace("<!-- /本文 -->", ""),
        )
        for page in pages:
            with self.subTest(page=page[:30]):
                with self.assertRaises(BodyLayerExtractionError) as caught:
                    extract_body_layer(page)
                self.assertEqual(caught.exception.reason, "primary_missing")

    def test_fails_when_secondary_is_missing(self) -> None:
        page = "<html><body>" + REAL_PRIMARY + '<div class="tab-area">toc</div></body></html>'
        with self.assertRaises(BodyLayerExtractionError) as caught:
            extract_body_layer(page)
        self.assertEqual(caught.exception.reason, "secondary_missing")

    def test_succeeds_without_tab_area_landmark_after_secondary(self) -> None:
        # Small-secondary shape: no boundary inside the extent, so the
        # whole extent is stored; a tab-area after it is not required.
        page = REAL_PAGE.replace('<div class="tab-area">', '<div class="not-tab-area">')
        self.assertEqual(extract_body_layer(page), REAL_PRIMARY + REAL_SECONDARY)

    def test_tab_area_before_datenumber_inside_secondary_fails_named(self) -> None:
        # Corrected anatomy (2026-12-23): tab-area is a head-slice
        # boundary, so a tab-area cutting before the datenumber-area
        # must fail by name -- never store a silently truncated head
        # (the pre-correction H1 shape stored it verbatim instead).
        nested_secondary = REAL_SECONDARY.replace(
            '<p class="datenumber-area',
            '<div class="tab-area"><p>inner-tab-marker</p></div><p class="datenumber-area',
        )
        page = REAL_PAGE.replace(REAL_SECONDARY, nested_secondary)
        with self.assertRaises(BodyLayerExtractionError) as caught:
            extract_body_layer(page)
        self.assertEqual(caught.exception.reason, "secondary_boundary_before_datenumber")

    def test_landmark_before_datenumber_inside_secondary_fails_named(self) -> None:
        nested_secondary = REAL_SECONDARY.replace(
            '<p class="datenumber-area',
            '<div id="joubun-toc"><p>toc-panel-marker</p></div><p class="datenumber-area',
        )
        page = REAL_PAGE.replace(REAL_SECONDARY, nested_secondary)
        with self.assertRaises(BodyLayerExtractionError) as caught:
            extract_body_layer(page)
        self.assertEqual(caught.exception.reason, "secondary_boundary_before_datenumber")

    def test_boundary_before_title_heading_without_datenumber_is_unrecognized(self) -> None:
        # No datenumber-area anywhere in the extent: the boundary cuts
        # before the h2, so the head slice does not validate and the
        # candidate is skipped (secondary_unrecognized when alone).
        headless_slice_secondary = (
            '<div class="secondary"><div class="tab-area"><p>inner-tab-marker</p></div>'
            '<h2 class="heading-lv2A">東松島市テスト条例</h2></div>'
        )
        page = REAL_PAGE.replace(REAL_SECONDARY, headless_slice_secondary)
        with self.assertRaises(BodyLayerExtractionError) as caught:
            extract_body_layer(page)
        self.assertEqual(caught.exception.reason, "secondary_unrecognized")

    def test_spurious_earlier_secondary_without_heading_is_skipped(self) -> None:
        page = REAL_PAGE.replace(
            REAL_SECONDARY,
            '<div class="secondary">site-nav-marker</div>' + REAL_SECONDARY,
        )
        layer = extract_body_layer(page)
        self.assertEqual(layer, REAL_PRIMARY + REAL_SECONDARY)
        self.assertNotIn("site-nav-marker", layer)

    def test_toc_after_spurious_secondary_is_not_pulled_into_layer(self) -> None:
        page = REAL_PAGE.replace(
            REAL_SECONDARY,
            '<div class="secondary">banner-nav-marker</div>'
            '<div class="toc"><p>toc-after-spurious-marker</p></div>' + REAL_SECONDARY,
        )
        layer = extract_body_layer(page)
        self.assertEqual(layer, REAL_PRIMARY + REAL_SECONDARY)
        self.assertNotIn("banner-nav-marker", layer)
        self.assertNotIn("toc-after-spurious-marker", layer)

    def test_data_class_attribute_does_not_match_secondary(self) -> None:
        only_data_class = REAL_PAGE.replace('<div class="secondary">', '<div data-class="secondary">')
        with self.assertRaises(BodyLayerExtractionError) as caught:
            extract_body_layer(only_data_class)
        self.assertEqual(caught.exception.reason, "secondary_missing")

        spurious_data_class = REAL_PAGE.replace(
            REAL_SECONDARY,
            '<div data-class="secondary">dc-nav-marker</div>' + REAL_SECONDARY,
        )
        layer = extract_body_layer(spurious_data_class)
        self.assertEqual(layer, REAL_PRIMARY + REAL_SECONDARY)
        self.assertNotIn("dc-nav-marker", layer)

    def test_two_validating_secondaries_fail_as_ambiguous(self) -> None:
        page = REAL_PAGE.replace(REAL_SECONDARY, REAL_SECONDARY + REAL_SECONDARY)
        with self.assertRaises(BodyLayerExtractionError) as caught:
            extract_body_layer(page)
        self.assertEqual(caught.exception.reason, "secondary_ambiguous")

    def test_unbalanced_secondary_fails_closed(self) -> None:
        page = REAL_PAGE.replace(
            REAL_SECONDARY,
            '<div class="secondary"><div class="heading-area">'
            '<h2 class="heading-lv2A">東松島市テスト条例</h2></div>',
        )
        with self.assertRaises(BodyLayerExtractionError) as caught:
            extract_body_layer(page)
        self.assertEqual(caught.exception.reason, "secondary_unbalanced")

    def test_secondary_without_title_heading_is_unrecognized(self) -> None:
        page = REAL_PAGE.replace(REAL_SECONDARY, '<div class="secondary">site-nav-marker</div>')
        with self.assertRaises(BodyLayerExtractionError) as caught:
            extract_body_layer(page)
        self.assertEqual(caught.exception.reason, "secondary_unrecognized")

    def test_unclosed_secondary_with_later_wrapper_close_extracts_head_slice(self) -> None:
        # Review probe shape (F1), re-judged under the corrected
        # anatomy: the secondary's final </div> is missing, so the
        # depth scan balances at the layout wrapper's close. That is
        # indistinguishable by div-depth alone from the real
        # container secondary (whose landmarks live inside it and
        # whose close comes after them), but the stored content is
        # still exact: the head slice ends at the first tab-area/
        # landmark boundary, before any swallowed region, and
        # contains the h2 + datenumber. The truly-no-close shape
        # (depth scan never balances) still fails secondary_unbalanced
        # in test_unbalanced_secondary_fails_closed above.
        unclosed_secondary = REAL_SECONDARY[: -len("</div>")]
        page = (
            REAL_PAGE.replace("<body>", '<body><div id="layout-wrapper">', 1)
            .replace(REAL_SECONDARY, unclosed_secondary)
            .replace("</body></html>", "</div></body></html>")
        )
        layer = extract_body_layer(page)
        self.assertEqual(layer, REAL_PRIMARY + unclosed_secondary)
        self.assertFalse(_contains_post_secondary_landmark(layer))
        for marker in ("toc-marker", "taikei-item", "shoshi-inf", "main_rules", "duplicate-marker"):
            self.assertNotIn(marker, layer)

    def test_landmark_strings_as_text_inside_balanced_secondary_do_not_trip_guard(self) -> None:
        # Landmark tokens as plain text content (not id/class attributes)
        # inside a balanced secondary must not trip the guard.
        texty_secondary = REAL_SECONDARY.replace(
            "</div></div>",
            "<p>言及 shoshi-inf joubun-toc main_rules は本文中の文字列</p></div></div>",
        )
        page = REAL_PAGE.replace(REAL_SECONDARY, texty_secondary)
        self.assertEqual(extract_body_layer(page), REAL_PRIMARY + texty_secondary)

    def test_container_secondary_with_tab_area_after_datenumber_extracts_head_slice(self) -> None:
        # Container shape (corrected anatomy): a tab-area inside the
        # secondary AFTER the datenumber-area is the head-slice
        # boundary; the slice keeps h2 + datenumber and excludes the
        # tab panel, exactly as on real pages.
        nested_secondary = REAL_SECONDARY.replace(
            "</p></div></div>",
            '</p><div class="tab-area"><p>inner-tab-marker</p></div></div></div>',
        )
        page = REAL_PAGE.replace(REAL_SECONDARY, nested_secondary)
        layer = extract_body_layer(page)
        head_slice = nested_secondary.split('<div class="tab-area">', 1)[0]
        self.assertEqual(layer, REAL_PRIMARY + head_slice)
        self.assertIn("heading-lv2A", layer)
        self.assertIn("datenumber-area", layer)
        self.assertFalse(_contains_post_secondary_landmark(layer))
        for marker in ("inner-tab-marker", "toc-marker", "taikei-item", "shoshi-inf", "main_rules", "duplicate-marker"):
            self.assertNotIn(marker, layer)


class RealPageBodyLayerTest(unittest.TestCase):
    """Body-layer extraction on trimmed real pages (fetched 2026-12-23).

    Fixtures tests/fixtures/real_d1_<law_id>.html are trimmed from the
    live pages r122RG00000635 / r122RG00000001 / r122RG00000100: the
    primary body is shortened to its head lines (title/date/number)
    plus the first article eline, the TOC panel is reduced to one
    entry and the history table to its first row; every region
    marker and the h2/datenumber/tab anatomy are kept verbatim
    (see the provenance comment at the top of each fixture).
    """

    # law_id -> (title, enacted_date, ordinance_number) on the fixture.
    EXPECTED = {
        "r122RG00000635": ("東松島市キャラクター等の使用に関する要綱", "平成18年2月20日", "訓令甲第6号"),
        "r122RG00000001": ("東松島市役所の位置を定める条例", "平成17年4月1日", "条例第1号"),
        "r122RG00000100": ("東松島市学校給食センター運営規則", "平成17年4月1日", "教育委員会規則第18号"),
    }

    def _fixture_html(self, law_id: str) -> str:
        path = Path(__file__).resolve().parent / "fixtures" / f"real_d1_{law_id}.html"
        return path.read_text(encoding="utf-8")

    def test_extraction_succeeds_on_all_real_shapes(self) -> None:
        for law_id in self.EXPECTED:
            with self.subTest(law_id=law_id):
                layer = extract_body_layer(self._fixture_html(law_id))
                self.assertIn('class="heading-lv2A"', layer)
                self.assertIn("datenumber-area", layer)

    def test_stored_layer_excludes_landmark_panel_content(self) -> None:
        for law_id in self.EXPECTED:
            with self.subTest(law_id=law_id):
                html = self._fixture_html(law_id)
                # The fixture itself carries every excluded marker.
                for marker in ('<div id="joubun-toc"', '<div id="shoshi-inf"', 'class="cm main_rules"', "taikei-item"):
                    self.assertIn(marker, html)
                layer = extract_body_layer(html)
                # Anchored-token check: the head slice (which keeps the
                # tab-nav list verbatim, with its joubun-toc-nav /
                # joubun-toc-span ids and selectTab onclick strings)
                # carries no landmark *token* and none of the panel
                # content. Bare substrings are not asserted absent:
                # they legitimately remain inside tab-nav ids.
                self.assertFalse(_contains_post_secondary_landmark(layer))
                for marker in (
                    '<div id="joubun-toc"',
                    '<div id="shoshi-inf"',
                    'class="cm main_rules"',
                    "taikei-item",
                    "tab-area",
                ):
                    self.assertNotIn(marker, layer)

    def test_reparse_of_layer_matches_full_page_except_fetch_recorded(self) -> None:
        for law_id, (title, enacted_date, ordinance_number) in self.EXPECTED.items():
            with self.subTest(law_id=law_id):
                html = self._fixture_html(law_id)
                layer = extract_body_layer(html)
                full = parse_honbun(html, law_id=law_id, source_url="")
                reparsed = parse_honbun(layer, law_id=law_id, source_url="")
                self.assertEqual(full["title"], title)
                self.assertEqual(full["enacted_date"], enacted_date)
                self.assertEqual(full["ordinance_number"], ordinance_number)
                for field in ("title", "enacted_date", "ordinance_number", "effective_note", "plain_text", "text_sha256"):
                    self.assertEqual(reparsed[field], full[field], field)
                # classification/history are fetch-recorded (amendment
                # A1): present on the full-page parse, absent from the
                # stored layer, and the only differing fields.
                self.assertNotEqual(full["classification"], "")
                self.assertNotEqual(full["history"], [])
                self.assertEqual(reparsed["classification"], "")
                self.assertEqual(reparsed["history"], [])
                differing = {key for key in full if full.get(key) != reparsed.get(key)}
                self.assertEqual(differing, {"classification", "history"})
