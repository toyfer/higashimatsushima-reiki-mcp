import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from parse_honbun import (
    STYLE_SECTION_RE,
    appendix_table_key,
    build_resource_map,
    is_amendment_note,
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

    @staticmethod
    def _covered_parents(rows, spans):
        covered = {}
        for r, spans_row in enumerate(spans):
            for j, entry in enumerate(spans_row):
                for rr in range(r, r + entry["rowspan"]):
                    for cc in range(entry["col"], entry["col"] + entry["colspan"]):
                        covered[(rr, cc)] = rows[r][j]
        return covered

    def test_appendix_table_spans_rowspan_fixture_restores_parent_rows(self) -> None:
        # Port of fixtures/fixture-rowspan.html (Issue #127): the 号30 cells
        # carry rowspan=4, so the following three rows hold only their own
        # two detail cells in rows, with spans placing them at col 2 and 3.
        html = primary_page(
            "東松島市手数料徴収条例",
            '<div><div class="eline"><div class="article"><p class="num"><span class="num cm">第2条</span>　<span class="clause"><span class="p cm">手数料の額は、別表のとおりとする。</span></span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_section"><p class="num"><span class="num cm">別表</span><span class="table-title cm">(第2条関係)</span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table class="b-on">'
            '<thead><tr class="fixed-colspec"><td style="width:6%"></td><td style="width:40%"></td><td style="width:27%"></td><td style="width:27%"></td></tr></thead>'
            '<tr><td><p class="p">号</p></td><td><p class="p">事務</p></td><td><p class="p">区分</p></td><td><p class="p">手数料の額</p></td></tr>'
            '<tr><td rowspan="4"><p class="p">30</p></td><td rowspan="4"><p class="p">屋外広告物法(昭和24年法律第189号)第4条の規定に基づく屋外広告物の許可</p></td><td><p class="p">簡易広告物に関する許可手数料</p></td><td><p class="p">はり紙については、50枚以下のもの240円</p></td></tr>'
            '<tr><td><p class="p">固定広告物及び移動広告物に関する許可手数料</p></td><td><p class="p">建植看板、広告板</p></td></tr>'
            '<tr><td><p class="p">特殊装置広告物に関する許可手数料</p></td><td><p class="p">照明広告物については</p></td></tr>'
            '<tr><td><p class="p">その他の広告物に関する許可手数料</p></td><td><p class="p">市長が定める額</p></td></tr>'
            '<tr><td><p class="p">31</p></td><td><p class="p">行政不服審査法に基づく審査請求</p></td><td><p class="p">審査請求に関する手数料</p></td><td><p class="p">市長が定める額</p></td></tr>'
            '</table></div></div></div></div>',
        )
        law = parse_honbun(html, law_id="r122RG00000070", source_url="https://example.test/70.html")
        # rows is byte-for-byte the pre-span loss form verified before the
        # change (evidence/fixture-check-before.txt in the job dir).
        self.assertEqual(
            law["appendix_table_rows"],
            [
                [
                    ["号", "事務", "区分", "手数料の額"],
                    ["30", "屋外広告物法(昭和24年法律第189号)第4条の規定に基づく屋外広告物の許可", "簡易広告物に関する許可手数料", "はり紙については、50枚以下のもの240円"],
                    ["固定広告物及び移動広告物に関する許可手数料", "建植看板、広告板"],
                    ["特殊装置広告物に関する許可手数料", "照明広告物については"],
                    ["その他の広告物に関する許可手数料", "市長が定める額"],
                    ["31", "行政不服審査法に基づく審査請求", "審査請求に関する手数料", "市長が定める額"],
                ]
            ],
        )
        one = lambda col: {"col": col, "rowspan": 1, "colspan": 1}  # noqa: E731
        self.assertEqual(
            law["appendix_table_spans"],
            [
                [
                    [one(0), one(1), one(2), one(3)],
                    [
                        {"col": 0, "rowspan": 4, "colspan": 1},
                        {"col": 1, "rowspan": 4, "colspan": 1},
                        one(2),
                        one(3),
                    ],
                    [one(2), one(3)],
                    [one(2), one(3)],
                    [one(2), one(3)],
                    [one(0), one(1), one(2), one(3)],
                ]
            ],
        )
        covered = self._covered_parents(law["appendix_table_rows"][0], law["appendix_table_spans"][0])
        for row_index in (2, 3, 4):
            self.assertEqual(covered[(row_index, 0)], "30")
            self.assertEqual(
                covered[(row_index, 1)],
                "屋外広告物法(昭和24年法律第189号)第4条の規定に基づく屋外広告物の許可",
            )
        flat = [line for row in law["appendix_table_rows"][0] for cell in row for line in cell.split("\n")]
        self.assertEqual(flat, law["appendix_tables"][0].split("\n")[1:])

    def test_appendix_table_spans_colspan_fixture_aligns_amount_column(self) -> None:
        # Port of fixtures/fixture-colspan.html (Issue #127): the heading
        # cell spans two columns, so 金額 / 100円 / 200円 all sit at col 2.
        html = primary_page(
            "東松島市手数料テスト条例",
            '<div><div class="eline"><div class="article"><p class="num"><span class="num cm">第1条</span>　<span class="clause"><span class="p cm">手数料を徴収する。</span></span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_section"><p class="num"><span class="num cm">別表</span><span class="table-title cm">(第1条関係)</span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table class="b-on">'
            '<thead><tr class="fixed-colspec"><td style="width:6%"></td><td style="width:47%"></td><td style="width:47%"></td></tr></thead>'
            '<tr><td colspan="2"><p class="p">見出し結合</p></td><td><p class="p">金額</p></td></tr>'
            '<tr><td rowspan="2"><p class="p">1</p></td><td><p class="p">A</p></td><td><p class="p">100円</p></td></tr>'
            '<tr><td><p class="p">B</p></td><td><p class="p">200円</p></td></tr>'
            '</table></div></div></div></div>',
        )
        law = parse_honbun(html, law_id="r122RG00000001", source_url="https://example.test/1.html")
        self.assertEqual(
            law["appendix_table_rows"],
            [[["見出し結合", "金額"], ["1", "A", "100円"], ["B", "200円"]]],
        )
        self.assertEqual(
            law["appendix_table_spans"],
            [
                [
                    [{"col": 0, "rowspan": 1, "colspan": 2}, {"col": 2, "rowspan": 1, "colspan": 1}],
                    [
                        {"col": 0, "rowspan": 2, "colspan": 1},
                        {"col": 1, "rowspan": 1, "colspan": 1},
                        {"col": 2, "rowspan": 1, "colspan": 1},
                    ],
                    [{"col": 1, "rowspan": 1, "colspan": 1}, {"col": 2, "rowspan": 1, "colspan": 1}],
                ]
            ],
        )
        spans = law["appendix_table_spans"][0]
        self.assertEqual(spans[0][0]["colspan"], 2)
        self.assertEqual([spans[0][1]["col"], spans[1][2]["col"], spans[2][1]["col"]], [2, 2, 2])

    def test_appendix_table_spans_colspec_row_does_not_shift_row_numbers(self) -> None:
        html = primary_page(
            "東松島市手数料テスト条例",
            '<div><div class="eline"><div class="article"><p class="num"><span class="num cm">第1条</span>　<span class="clause"><span class="p cm">手数料を徴収する。</span></span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_section"><p class="num"><span class="num cm">別表</span><span class="table-title cm">(第1条関係)</span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table class="b-on">'
            '<thead><tr class="fixed-colspec"><td style="width:6%"></td><td style="width:94%"></td></tr></thead>'
            '<tr><td><p class="p">号</p></td><td><p class="p">金額</p></td></tr>'
            '<tr><td rowspan="2"><p class="p">1</p></td><td><p class="p">第一行</p></td></tr>'
            '<tr><td><p class="p">追加行</p></td></tr>'
            '</table></div></div></div></div>',
        )
        law = parse_honbun(html, law_id="r122RG00000070", source_url="https://example.test/70.html")
        spans = law["appendix_table_spans"][0]
        self.assertEqual(len(spans), len(law["appendix_table_rows"][0]))
        # spans[0] is the heading row, not the dropped all-empty colspec row.
        self.assertEqual([entry["col"] for entry in spans[0]], [0, 1])
        self.assertEqual(spans[1][0], {"col": 0, "rowspan": 2, "colspan": 1})
        self.assertEqual(spans[2], [{"col": 1, "rowspan": 1, "colspan": 1}])

    def test_appendix_table_spans_clamp_rowspan_past_table_end(self) -> None:
        def build(last_cell_rowspan: str, following_rows: int) -> str:
            following = "".join(
                f'<tr><td><p class="p">後続{i}</p></td></tr>' for i in range(following_rows)
            )
            return primary_page(
                "東松島市手数料テスト条例",
                '<div><div class="eline"><div class="article"><p class="num"><span class="num cm">第1条</span>　<span class="clause"><span class="p cm">手数料を徴収する。</span></span></p></div></div></div>\n'
                '<div><div class="eline"><div class="table_section"><p class="num"><span class="num cm">別表</span><span class="table-title cm">(第1条関係)</span></p></div></div></div>\n'
                '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table class="b-on">'
                '<tr><td><p class="p">号</p></td><td><p class="p">金額</p></td></tr>'
                f'<tr><td rowspan="{last_cell_rowspan}"><p class="p">1</p></td><td><p class="p">A</p></td></tr>'
                f'{following}'
                '</table></div></div></div></div>',
            )

        law = parse_honbun(
            build("99", 2), law_id="r122RG00000070", source_url="https://example.test/70.html"
        )
        spans = law["appendix_table_spans"][0]
        # Authored 99 clamps to the 3 rows remaining from its own row.
        self.assertEqual(spans[1][0]["rowspan"], 3)
        self.assertLessEqual(1 + spans[1][0]["rowspan"], len(spans))
        # A rowspan that clamps to 1 has no effective span, so the table
        # reports null rather than a non-null all-1x1 spans block.
        clamped_away = parse_honbun(
            build("5", 0), law_id="r122RG00000070", source_url="https://example.test/70.html"
        )
        self.assertEqual(clamped_away["appendix_table_spans"], [None])

    def test_appendix_table_spans_keep_fully_covered_row_with_no_source_cells(self) -> None:
        html = primary_page(
            "東松島市手数料テスト条例",
            '<div><div class="eline"><div class="article"><p class="num"><span class="num cm">第1条</span>　<span class="clause"><span class="p cm">手数料を徴収する。</span></span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_section"><p class="num"><span class="num cm">別表</span><span class="table-title cm">(第1条関係)</span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table class="b-on">'
            '<tr><td><p class="p">号</p></td><td><p class="p">金額</p></td></tr>'
            '<tr><td rowspan="3"><p class="p">1</p></td><td rowspan="3"><p class="p">共通</p></td></tr>'
            '<tr></tr>'
            '<tr></tr>'
            '<tr><td><p class="p">2</p></td><td><p class="p">Y</p></td></tr>'
            '</table></div></div></div></div>',
        )
        law = parse_honbun(html, law_id="r122RG00000070", source_url="https://example.test/70.html")
        self.assertEqual(
            law["appendix_table_rows"],
            [[["号", "金額"], ["1", "共通"], [], [], ["2", "Y"]]],
        )
        spans = law["appendix_table_spans"][0]
        self.assertEqual(spans[2], [])
        self.assertEqual(spans[3], [])
        self.assertEqual([entry["col"] for entry in spans[4]], [0, 1])
        covered = self._covered_parents(law["appendix_table_rows"][0], spans)
        self.assertEqual(covered[(2, 0)], "1")
        self.assertEqual(covered[(3, 1)], "共通")
        flat = [line for row in law["appendix_table_rows"][0] for cell in row for line in cell.split("\n")]
        self.assertEqual(flat, law["appendix_tables"][0].split("\n")[1:])

    def test_appendix_table_spans_all_empty_source_row_under_coverage_is_normalized(self) -> None:
        # Review #127 follow-up: a covered row whose only source cell is
        # empty must be kept as [] in both rows and spans, not as [""]. The
        # old parser dropped such a row, so publishing [""] added a "" to
        # the flattened rows that the text lines do not have. The row still
        # counts for row numbers and consumes one row of the coverage from
        # above: the "1" (rowspan=3) parent ends exactly after the B row.
        def build(empty_row: str) -> str:
            return primary_page(
                "東松島市手数料テスト条例",
                '<div><div class="eline"><div class="article"><p class="num"><span class="num cm">第1条</span>　<span class="clause"><span class="p cm">手数料を徴収する。</span></span></p></div></div></div>\n'
                '<div><div class="eline"><div class="table_section"><p class="num"><span class="num cm">別表</span><span class="table-title cm">(第1条関係)</span></p></div></div></div>\n'
                '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table class="b-on">'
                '<tr><td><p class="p">号</p></td><td><p class="p">金額</p></td></tr>'
                '<tr><td rowspan="3"><p class="p">1</p></td><td><p class="p">A</p></td></tr>'
                f'{empty_row}'
                '<tr><td><p class="p">B</p></td></tr>'
                '<tr><td><p class="p">2</p></td><td><p class="p">C</p></td></tr>'
                '</table></div></div></div></div>',
            )

        one = lambda col: {"col": col, "rowspan": 1, "colspan": 1}  # noqa: E731
        expected_rows = [[["号", "金額"], ["1", "A"], [], ["B"], ["2", "C"]]]
        expected_spans = [
            [
                [one(0), one(1)],
                [{"col": 0, "rowspan": 3, "colspan": 1}, one(1)],
                [],
                [one(1)],
                [one(0), one(1)],
            ]
        ]
        for empty_row in ('<tr><td></td></tr>', '<tr><td rowspan="2"></td></tr>'):
            law = parse_honbun(
                build(empty_row), law_id="r122RG00000070", source_url="https://example.test/70.html"
            )
            self.assertEqual(law["appendix_table_rows"], expected_rows)
            self.assertEqual(law["appendix_table_spans"], expected_spans)
            self.assertEqual(len(law["appendix_table_spans"][0]), len(law["appendix_table_rows"][0]))
            self.assertEqual(law["appendix_table_rows"][0][2], [])
            self.assertEqual(law["appendix_table_spans"][0][2], [])
            # The rowspan=2 empty cell in the second build registers no
            # coverage of its own (it is not published), so B stays at
            # col 1 instead of being pushed to a phantom col 2.
            covered = self._covered_parents(law["appendix_table_rows"][0], law["appendix_table_spans"][0])
            self.assertEqual(covered[(2, 0)], "1")
            self.assertEqual(covered[(3, 0)], "1")
            self.assertEqual(covered[(3, 1)], "B")
            self.assertEqual(covered[(4, 0)], "2")
            flat = [line for row in law["appendix_table_rows"][0] for cell in row for line in cell.split("\n")]
            self.assertEqual(flat, law["appendix_tables"][0].split("\n")[1:])

    def test_appendix_table_spans_multiple_tables_plain_then_span_stay_parallel(self) -> None:
        # Two <table> blocks in one appendix entry: the first has no span
        # (its spans are reconstructed as sequential col), the second has
        # a rowspan. The concatenated spans must stay parallel to rows.
        plain_table = (
            '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table class="b-on">'
            '<tr><td><p class="p">見出し1</p></td><td><p class="p">見出し2</p></td></tr>'
            '<tr><td><p class="p">P1</p></td><td><p class="p">Q1</p></td></tr>'
            '</table></div></div></div></div>'
        )
        span_table = (
            '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table class="b-on">'
            '<tr><td rowspan="2"><p class="p">S1</p></td><td><p class="p">T1</p></td></tr>'
            '<tr><td><p class="p">T2</p></td></tr>'
            '</table></div></div></div></div>'
        )
        html = primary_page(
            "東松島市手数料テスト条例",
            '<div><div class="eline"><div class="article"><p class="num"><span class="num cm">第1条</span>　<span class="clause"><span class="p cm">手数料を徴収する。</span></span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_section"><p class="num"><span class="num cm">別表</span><span class="table-title cm">(第1条関係)</span></p></div></div></div>\n'
            f'{plain_table}\n{span_table}',
        )
        law = parse_honbun(html, law_id="r122RG00000070", source_url="https://example.test/70.html")
        one = lambda col: {"col": col, "rowspan": 1, "colspan": 1}  # noqa: E731
        self.assertEqual(
            law["appendix_table_rows"],
            [[["見出し1", "見出し2"], ["P1", "Q1"], ["S1", "T1"], ["T2"]]],
        )
        self.assertEqual(
            law["appendix_table_spans"],
            [
                [
                    [one(0), one(1)],
                    [one(0), one(1)],
                    [{"col": 0, "rowspan": 2, "colspan": 1}, one(1)],
                    [one(1)],
                ]
            ],
        )
        self.assertEqual(len(law["appendix_table_spans"][0]), len(law["appendix_table_rows"][0]))
        covered = self._covered_parents(law["appendix_table_rows"][0], law["appendix_table_spans"][0])
        self.assertEqual(covered[(3, 0)], "S1")
        flat = [line for row in law["appendix_table_rows"][0] for cell in row for line in cell.split("\n")]
        self.assertEqual(flat, law["appendix_tables"][0].split("\n")[1:])

    def test_appendix_table_spans_multiple_tables_span_then_plain_stay_parallel(self) -> None:
        # Reverse order of the previous test: the span table comes first,
        # so the following plain table's spans are reconstructed.
        plain_table = (
            '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table class="b-on">'
            '<tr><td><p class="p">見出し1</p></td><td><p class="p">見出し2</p></td></tr>'
            '<tr><td><p class="p">P1</p></td><td><p class="p">Q1</p></td></tr>'
            '</table></div></div></div></div>'
        )
        span_table = (
            '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table class="b-on">'
            '<tr><td rowspan="2"><p class="p">S1</p></td><td><p class="p">T1</p></td></tr>'
            '<tr><td><p class="p">T2</p></td></tr>'
            '</table></div></div></div></div>'
        )
        html = primary_page(
            "東松島市手数料テスト条例",
            '<div><div class="eline"><div class="article"><p class="num"><span class="num cm">第1条</span>　<span class="clause"><span class="p cm">手数料を徴収する。</span></span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_section"><p class="num"><span class="num cm">別表</span><span class="table-title cm">(第1条関係)</span></p></div></div></div>\n'
            f'{span_table}\n{plain_table}',
        )
        law = parse_honbun(html, law_id="r122RG00000070", source_url="https://example.test/70.html")
        one = lambda col: {"col": col, "rowspan": 1, "colspan": 1}  # noqa: E731
        self.assertEqual(
            law["appendix_table_rows"],
            [[["S1", "T1"], ["T2"], ["見出し1", "見出し2"], ["P1", "Q1"]]],
        )
        self.assertEqual(
            law["appendix_table_spans"],
            [
                [
                    [{"col": 0, "rowspan": 2, "colspan": 1}, one(1)],
                    [one(1)],
                    [one(0), one(1)],
                    [one(0), one(1)],
                ]
            ],
        )
        self.assertEqual(len(law["appendix_table_spans"][0]), len(law["appendix_table_rows"][0]))
        covered = self._covered_parents(law["appendix_table_rows"][0], law["appendix_table_spans"][0])
        self.assertEqual(covered[(1, 0)], "S1")
        flat = [line for row in law["appendix_table_rows"][0] for cell in row for line in cell.split("\n")]
        self.assertEqual(flat, law["appendix_tables"][0].split("\n")[1:])

    def test_appendix_table_spans_none_without_effective_span(self) -> None:
        html = primary_page(
            "東松島市手数料テスト条例",
            '<div><div class="eline"><div class="article"><p class="num"><span class="num cm">第1条</span>　<span class="clause"><span class="p cm">手数料を徴収する。</span></span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_section"><p class="num"><span class="num cm">別表</span><span class="table-title cm">(第1条関係)</span></p></div></div></div>\n'
            '<div><div class="eline"><div class="table_frame"><div class="table-wrapper"><table class="b-on">'
            '<tr><td rowspan="x" colspan="0"><p class="p">号</p></td><td><p class="p">金額</p></td></tr>'
            '<tr><td><p class="p">1</p></td><td><p class="p">300円</p></td></tr>'
            '</table></div></div></div></div>',
        )
        law = parse_honbun(html, law_id="r122RG00000070", source_url="https://example.test/70.html")
        # Non-numeric / <1 span attributes read as 1, so nothing is effective.
        self.assertEqual(law["appendix_table_rows"], [[["号", "金額"], ["1", "300円"]]])
        self.assertEqual(law["appendix_table_spans"], [None])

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
