#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reiki_common import clean_text

PRIMARY_RE = re.compile(r'<div id="primary".*?<!-- /本文 -->', re.S)
# Body-layer storage (DESIGN amendment A1 revising D1; boundary
# corrected 2026-12-23): only the primary region and the secondary
# head of a fetched page are stored in-repo, each verbatim and
# concatenated in document order -- never the whole page. The primary
# region is exactly the PRIMARY_RE span that extract_structured_lines
# already scopes parsing to. The secondary candidate is a div after
# the primary region whose id or class identifies it as "secondary"
# (the amendment names <div class="secondary">; this repo's page
# fixtures model the same region as <div id="secondary">, so either
# identity marks it) AND which validates as the measured secondary:
# its own extent (open tag to its own matching close, found by a
# div-depth scan) must contain the title heading every law page
# carries, <h2 class="heading-lv2A">. Non-validating candidates (e.g.
# a navigation div that happens to carry the token) are skipped,
# never stored, so excluded regions between a spurious candidate and
# the real secondary (TOC etc.) cannot be pulled into the layer.
# Exactly one validating candidate must exist: zero is
# ``secondary_unrecognized`` (or ``secondary_missing`` when no
# candidate div exists at all) and two or more is
# ``secondary_ambiguous``.
#
# Measured anatomy (2026-12-23 correction): the original region map
# modelled the secondary as a small sibling title block ending
# before tab-area, with the landmark regions after it. Live pages
# show the real secondary is a CONTAINER, not a small title block:
# inside it, in order, the <h2 class="heading-lv2A"> title, the
# datenumber-area, a tab navigation list, <!-- /タブ -->,
# <div class="tab-area">, then the tab panels carrying the landmark
# tokens (joubun-toc TOC, main_rules duplicate body rendering,
# shoshi-inf 書誌情報); the secondary's own div-depth close comes
# only after all of them. A validating extent therefore always
# contains landmarks, so the old guard that rejected any extent
# containing a landmark rejected every real page.
#
# Corrected rule (head slice): the stored secondary slice is
# [candidate.start, boundary), where boundary is the earliest start,
# after the candidate's open and before its own close, of any
# post-secondary landmark token (POST_SECONDARY_LANDMARK_TOKENS) or
# of a tab-area marked div, whichever comes first. The h2 must lie
# inside the slice, and when a datenumber-area exists inside the
# candidate extent its end must be <= boundary -- a boundary cutting
# before the datenumber is the named failure
# ``secondary_boundary_before_datenumber``, never a silently
# truncated layer. When no boundary occurs before the candidate's
# own close (the small-secondary shape the original fixtures model),
# the slice is the whole candidate extent, exactly as before. When
# the candidate has no own close at all (the div-depth scan never
# balances), ``secondary_unbalanced`` stands as before. By
# construction the slice contains no landmark token; the tab panels
# (TOC, duplicate main_rules, shoshi-inf) stay excluded, and
# classification/history stay fetch-recorded from the full page.
# Landmark/boundary matching reuses the anchored id/class matcher
# (_tag_marks), never raw substrings, so prose mentions and
# *-nav/*-span ids (joubun-toc-nav etc.) cannot trip it.
# Attribute matching is anchored to a real id/class attribute name,
# so ``data-class="secondary"`` does not match. The failure-reason
# vocabulary is BODY_LAYER_EXTRACTION_REASONS below; extraction is
# fail-closed: exact primary+secondary head, or a named failure,
# nothing in between.
_SECONDARY_DIV_RE = re.compile(r"<div\b[^>]*>", re.I)
_DIV_TAG_RE = re.compile(r"<div\b[^>]*>|</div\s*>", re.I)
_H2_TAG_RE = re.compile(r"<h2\b[^>]*>", re.I)
# Attribute-name boundary: the character before id/class must not be a
# name character or '-', so data-class=/data-id=/xclass= cannot match.
_ID_CLASS_ATTR_RE = re.compile(r'(?<![\w-])(?:id|class)\s*=\s*"([^"]*)"', re.I)

BODY_LAYER_EXTRACTION_REASONS = (
    "primary_missing",
    "secondary_missing",
    "secondary_unrecognized",
    "secondary_ambiguous",
    "secondary_unbalanced",
    "secondary_boundary_before_datenumber",
)

# Landmark tokens carried by the tab panels inside the real secondary
# container (measured 2026-12-23): the 書誌情報 block (shoshi-inf),
# the TOC rendering's joubun-toc container, and the duplicate
# main_rules rendering. They no longer prove a swallowed extent --
# in the real container they live inside the secondary, after the
# tab-area div -- so the earliest landmark (or tab-area div) inside
# a validating extent is now the head-slice boundary that excludes
# them by construction. tab-area itself is a boundary marker here
# (a tab-area div before the datenumber-area is a named failure,
# see the region-map comment above), not a landmark token.
POST_SECONDARY_LANDMARK_TOKENS = (
    "shoshi-inf",
    "joubun-toc",
    "main_rules",
)
_ANY_TAG_RE = re.compile(r"<[^>]+>")


class BodyLayerExtractionError(ValueError):
    """Named failure when a fetched page has no complete body layer."""

    def __init__(self, reason: str, *, law_id: str = "") -> None:
        self.reason = reason
        self.law_id = law_id
        where = f":{law_id}" if law_id else ""
        super().__init__(f"body_layer_extraction_failed{where}:{reason}")


def _tag_marks(tag_text: str, token: str) -> bool:
    return any(token in match.group(1).split() for match in _ID_CLASS_ATTR_RE.finditer(tag_text))


def _div_region_end(html: str, start: int) -> int | None:
    """End offset (just past the close) of the div opening at ``start``.

    Div-depth scan from the candidate's own open tag: nested div opens
    (including a nested tab-area) increment the depth and only the
    candidate's own matching close ends the region. Returns None when
    the markup is unbalanced (no matching close before end of page).
    """
    depth = 0
    for match in _DIV_TAG_RE.finditer(html, start):
        text = match.group(0)
        if text.lower().startswith("</"):
            depth -= 1
            if depth == 0:
                return match.end()
        elif text.rstrip().endswith("/>"):
            if depth == 0:
                return match.end()
        else:
            depth += 1
    return None


def _contains_title_heading(region: str) -> bool:
    """True when ``region`` carries an <h2> marked heading-lv2A."""
    return any(_tag_marks(tag.group(0), "heading-lv2A") for tag in _H2_TAG_RE.finditer(region))


def _contains_post_secondary_landmark(region: str) -> bool:
    """True when ``region`` carries a post-secondary landmark token.

    Only id/class attribute tokens on actual tags count (via
    ``_tag_marks``, the same matcher used for candidates and headings);
    landmark strings appearing as text content do not match.
    """
    return any(
        _tag_marks(tag.group(0), token)
        for tag in _ANY_TAG_RE.finditer(region)
        for token in POST_SECONDARY_LANDMARK_TOKENS
    )


_DIV_OPEN_TAG_RE = re.compile(r"<div\b", re.I)


def _first_head_boundary(html: str, start: int, end: int) -> int | None:
    """Earliest head-slice boundary in ``html[start:end]``, or None.

    The boundary is the earliest start, after the candidate's own
    open tag, of any tag carrying a POST_SECONDARY_LANDMARK_TOKENS
    token or of a div carrying the ``tab-area`` token (both via the
    anchored ``_tag_marks`` matcher). ``None`` when neither occurs
    before ``end`` (the candidate's own div-depth close).
    """
    for tag in _ANY_TAG_RE.finditer(html, start, end):
        if tag.start() == start:
            # The candidate's own open tag: the boundary search is
            # after the candidate's open by definition.
            continue
        text = tag.group(0)
        if any(_tag_marks(text, token) for token in POST_SECONDARY_LANDMARK_TOKENS):
            return tag.start()
        if _DIV_OPEN_TAG_RE.match(text) and _tag_marks(text, "tab-area"):
            return tag.start()
    return None


def _boundary_before_datenumber(html: str, start: int, end: int, boundary: int) -> bool:
    """True when a datenumber-area in ``html[start:end]`` ends past ``boundary``.

    Uses DATENUMBER_RE -- the same matcher parse_honbun applies to the
    full page -- so every datenumber-area the parser would read (the
    enactment line and any effective-note line) must end at or before
    the boundary. A boundary cutting before any of them would store
    a layer whose re-parse loses that date/number line.
    """
    return any(match.end() > boundary for match in DATENUMBER_RE.finditer(html, start, end))


def extract_body_layer(html: str) -> str:
    """Return the stored body layer: primary region + secondary head slice.

    Both regions are verbatim slices of the fetched page, concatenated in
    document order. The secondary slice is the head slice described in
    the region-map comment above (whole extent when no landmark/tab-area
    boundary occurs inside it). Raises BodyLayerExtractionError with a
    reason from BODY_LAYER_EXTRACTION_REASONS -- there is no whole-page
    fallback and no guessed secondary end.
    """
    primary = PRIMARY_RE.search(html)
    if primary is None:
        raise BodyLayerExtractionError("primary_missing")
    candidates = [
        tag
        for tag in _SECONDARY_DIV_RE.finditer(html, primary.end())
        if _tag_marks(tag.group(0), "secondary")
    ]
    if not candidates:
        raise BodyLayerExtractionError("secondary_missing")
    validating: list[tuple[int, int]] = []
    for tag in candidates:
        end = _div_region_end(html, tag.start())
        if end is None:
            # Unbalanced candidate: its extent cannot be delimited. If
            # the rest of the page from here carries the title heading
            # this candidate may be the (malformed) measured secondary,
            # so fail closed as unbalanced rather than skipping it;
            # otherwise it is simply a non-validating candidate.
            if _contains_title_heading(html[tag.start() :]):
                raise BodyLayerExtractionError("secondary_unbalanced")
            continue
        extent = html[tag.start() : end]
        if _contains_title_heading(extent):
            boundary = _first_head_boundary(html, tag.start(), end)
            if boundary is None:
                # Small-secondary shape: no landmark/tab-area inside
                # the extent, so the whole extent is the slice.
                validating.append((tag.start(), end))
                continue
            if _boundary_before_datenumber(html, tag.start(), end, boundary):
                # The cut would drop a datenumber-area line the
                # parser reads: fail closed by name, never store a
                # truncated head.
                raise BodyLayerExtractionError("secondary_boundary_before_datenumber")
            if not _contains_title_heading(html[tag.start() : boundary]):
                # The boundary cuts before the title heading itself:
                # this candidate's head slice does not validate.
                continue
            # Head slice: [candidate.start, boundary). By construction
            # it contains no landmark token -- the boundary is the
            # first landmark/tab-area tag inside the extent.
            validating.append((tag.start(), boundary))
    if not validating:
        raise BodyLayerExtractionError("secondary_unrecognized")
    if len(validating) > 1:
        raise BodyLayerExtractionError("secondary_ambiguous")
    secondary_start, secondary_end = validating[0]
    return primary.group(0) + html[secondary_start:secondary_end]


# The page repeats every structural heading in a table of contents before the
# body. TOC rows are <p class="toc_item-chapter"> / "toc_item-section" /
# "toc_item-supplement" and may or may not carry a (第N条―第M条) range, so they
# must not reach the line list: a TOC row consumed a chapter entry and shifted
# every article's chapter/section (issue #81).
TOC_ITEM_RE = re.compile(r'<p[^>]*class="toc_item[^"]*"[^>]*>.*?</p>', re.S)
TOC_TITLE_RE = re.compile(r'<div class="toc">.*?</div>', re.S)
TITLE_TAG_RE = re.compile(r"<title>(.*?)</title>", re.S | re.I)
SECONDARY_TITLE_RE = re.compile(r'<h2 class="heading-lv2A">(.*?)</h2>', re.S)
DATENUMBER_RE = re.compile(r'<p class="datenumber-area[^"]*">(.*?)</p>', re.S)
TAIKEI_RE = re.compile(r'<span class="taikei-item">(.*?)</span>\s*</div>', re.S)
ENKAKU_ROW_RE = re.compile(r"<tr>(.*?)</tr>", re.S)
# The history table lives in the 書誌情報 tab, not in the body. Reading every
# <tr> on the page pulled appendix table rows into history (issue #36).
HISTORY_SCOPE_RE = re.compile(r'<div id="shoshi-inf".*?(?:<!-- /書誌情報 -->|</div>\s*</div>)', re.S)
HISTORY_TABLE_RE = re.compile(r"<table[^>]*>(.*?)</table>", re.S)
HISTORY_DATE_RE = re.compile(r"^(?:(?:明治|大正|昭和|平成|令和)[0-9０-９元]+年|(?:19|20)[0-9]{2}年)")
# The number cell also carries document kinds such as 訓令甲第28号, so require
# a 第N号 tail rather than a fixed prefix list.
HISTORY_NUMBER_RE = re.compile(r"^[^\s]{0,30}第[0-9０-９]+号$")
# 「第9条の2の2」「第36条の3の2」のように枝番が 2 段以上続く例規がある。
# 1 段だけを許すと番号が切り詰められ、ラベルが衝突して本文先頭に「の2」が残る (issue #97)。
ARTICLE_START_RE = re.compile(r"^第([0-9０-９]+)条((?:の[0-9０-９]+)*)\s*(.*)$")
ARTICLE_REFERENCE_TAIL_RE = re.compile(
    r"^(?:第[0-9０-９一二三四五六七八九十]+(?:項|号|目)|各号|及び|並びに|若しくは|又は|から(?!第[0-9０-９]+条まで\s*(?:[\(（]\s*)?削除)|まで|に|を|で|は|が|と|の|も|へ|より|、|。)"
)
ARTICLE_CALLOUT_ONLY_RE = re.compile(r"^[\(（][^()（）]*見出し[^()（）]*[\)）]\s*$")
HEADING_LINE_RE = re.compile(r"^[\(（].+[\)）]$")
SUPPLEMENT_RE = re.compile(
    r"^附\s*則(?=$|\s*[\(（〔抄]|\s+(?!第[0-9０-９]|別表|[にをではがともへからまでより]))"
)
SUPPLEMENT_HEAD_RE = re.compile(r"^附\s*則")
# Structural headings. The city marks chapters with <div class="chapter"><p
# class="num"><span>第N章</span><span>見出し</span></p></div> in the body and
# section headings the same way (issue #50). Without this, chapter/section
# headings were flattening into the previous article's paragraph text.
CHAPTER_LINE_RE = re.compile(r"^第([0-9０-９一二三四五六七八九十]+)章\s*(.*)$")
SECTION_LINE_RE = re.compile(r"^第([0-9０-９一二三四五六七八九十]+)節\s*(.*)$")
# A body heading line can carry the table-of-contents article range
# ("第4節 学校の組織編成(第18条―第29条)") or a deletion marker ("第5節 鉱産税 削除")
# that the chapter <div> does not. Both are noise when comparing a line with the
# structure collected from the body HTML (issue #50).
HEADING_RANGE_RE = re.compile(
    r"[\(（]\s*第[0-9０-９一二三四五六七八九十百]+条(?:\s*[―–\-~〜]\s*第[0-9０-９一二三四五六七八九十百]+条)?\s*[\)）]\s*$"
)
# "(削除)", "削除" and "・削除" all mean the provision is gone, not that the
# heading was lost, so the parser records it instead of warning.
DELETED_HEADING_RE = re.compile(r"(?:[\(（]?\s*削除\s*[\)）]?|・\s*削除)\s*$")
CHAPTER_HTML_RE = re.compile(
    r'<div class="(?:chapter|section)"><p[^>]*class="num">\s*<span[^>]*>([^<]+)</span>\s*<span[^>]*>([^<]*)</span>',
    re.S,
)
# Appendix / form tables served as downloadable files render as a form_section
# heading plus an <img> thumbnail (issue #51). html_to_text drops the file
# links, so collect them separately from the raw body HTML.
FORM_SECTION_RE = re.compile(
    r'<div class="form_section"><p[^>]*class="num">\s*<a[^>]*onClick="fileDownloadAction2\(\'([^\']+)\'\)[^>]*>\s*<span[^>]*>([^<]+)</span>\s*<span[^>]*>([^<]*)</span>',
    re.S,
)
XREF_IMG_RE = re.compile(r'<div id="e[0-9]+" class="xref_frame cm"><p><img src="([^"]+)', re.S)
APPENDIX_TABLE_RE = re.compile(r"^別表")
# 別表第1 and 別表(第2条関係) are both used by the city site; the second form
# was silently appended to the last supplement (issue #38).
# Table titles appear as 別表, 別表第1, 別表1(第2条関係) and 別表(第2条関係).
APPENDIX_START_RE = re.compile(
    r"^(?:附則)?別表(?:第?[0-9０-９]+(?:(?:の|[-－―‐‑])[0-9０-９]+)*)?(?=$|\s|[\(（])(?!\s*(?:に|を|で|は|が|と|も|へ|から|まで|より|。|、|の(?![0-9０-９])))"
)
# Prose such as 別表に掲げる… or 別表第1に定める… must stay body text without warning.
APPENDIX_TITLE_HINT_RE = re.compile(
    r"^(?:附則)?別表[0-9０-９第\(（](?!.*?(?:に|を|で|は|が|と|も|へ|から|まで|より))"
)
# 様式第N号 sections are separate forms, not a continuation of the table that
# happens to precede them (issue #61). Anchored on the 号 or an opening paren so
# ordinary prose such as 様式は… stays body text.
# 様式第1号により… wrapped to the start of a line is prose, not a heading, so
# the pattern only fires when the 号 is followed by the end of the line, a
# space, or an opening paren.
STYLE_SECTION_RE = re.compile(r"^様式(?:第?[0-9０-９]+号(?:(?:の|[-－―‐‑])[0-9０-９]+)*(?=\s|[\(（]|$)|[\(（])")
# 別表第1―1 and 別表第1の1 are sub-tables of 別表第1, so the branch number is
# part of the identity: matching only the main number made every branch collide
# with its parent (issue #61 review).
APPENDIX_NUMBER_RE = re.compile(r"^別表(?:第)?([0-9０-９]+)(?:(?:の|[-－―‐‑])([0-9０-９]+))?")
PARAGRAPH_RE = re.compile(r"^([0-9０-９]+)\s+(.+)$")
ITEM_RE = re.compile(r"^[\(（]([0-9０-９]+)[\)）]\s*(.*)$")
SUBITEM_RE = re.compile(r"^([アイウエオカキクケコサシスセソタチツテト])\s*(.*)$")
DATE_NUMBER_SPLIT_RE = re.compile(r"^(.*?)\s+(.+)$")
# Amendment notes such as (令8訓令甲23・一部改正) are parenthesised exactly like
# a heading, so they were captured as deferred headings and, when a chapter
# heading sat between them and the next article, became that article's heading
# while also disappearing from the amended article's text (issue #61).
# The city site abbreviates eras (令8, 平30, 昭62), so both the short and the
# full form must be accepted.
AMENDMENT_ERA_RE = re.compile(r"^[\(（](?:明治|明|大正|大|昭和|昭|平成|平|令和|令)\s*(?:[0-9０-９]+|元)")
AMENDMENT_WORD_RE = re.compile(r"(?:一部改正|全部改正|全改|改正|改定|追加|削除|新旧対照)")
AMENDMENT_NUMBER_RE = re.compile(r"第[0-9０-９]+号[\)）]$")

ZEN = str.maketrans("０１２３４５６７８９", "0123456789")


def to_int(value: str) -> int:
    return int(value.translate(ZEN))


def is_amendment_note(line: str) -> bool:
    """True for a parenthesised amendment note such as (令8訓令甲23・一部改正)."""
    if not AMENDMENT_ERA_RE.match(line):
        return False
    if AMENDMENT_WORD_RE.search(line):
        return True
    return bool(AMENDMENT_NUMBER_RE.search(line))


def appendix_table_key(label: str) -> tuple[int, int] | None:
    """Identify an appendix table as (main number, branch number).

    The branch is 0 for 別表第1, 1 for 別表第1―1 and 別表第1の1, so a sub-table
    can never be confused with its parent or with another parent's child.
    """
    match = APPENDIX_NUMBER_RE.match(str(label or "").strip())
    if not match:
        return None
    branch = to_int(match.group(2)) if match.group(2) else 0
    return (to_int(match.group(1)), branch)


def appendix_table_number(label: str) -> int | None:
    key = appendix_table_key(label)
    return key[0] if key else None


def appendix_table_branch(label: str) -> int | None:
    key = appendix_table_key(label)
    return key[1] if key else None


# Predicate spec is fixed in reiki-129-figure-resource DESIGN §2 (lead-revised).
# Do not change one side only: the Python and JS copies must stay identical.
def is_external_resource_only(
    text: str, resource: Any, allow_caption: bool = False, figure_count: int = 1
) -> bool:
    """Unified external_resource_only predicate (DESIGN §2, lead-revised).

    Split the non-empty lines of ``text`` into the heading (first line) and
    the remaining lines: no resource -> False; no remaining line -> True;
    caption allowance enabled, an image resource (``image_url`` non-empty)
    assigned, and at most one remaining (caption) line per figure -> True;
    else False. ``figure_count`` defaults to 1, which is exactly the legacy
    single-caption allowance. 様式 (allow_caption=False) keeps the legacy
    heading-only behaviour.
    """
    if not resource:
        return False
    lines = [line for line in str(text or "").splitlines() if line.strip()]
    if len(lines) <= 1:
        return True
    if (
        allow_caption
        and isinstance(resource, dict)
        and str(resource.get("image_url") or "").strip()
        and len(lines) - 1 <= max(1, int(figure_count or 1))
    ):
        return True
    return False


def clean_title(value: str) -> str:
    value = re.sub(r"<[^>]+>", "", value)
    value = value.replace("\xa0", " ").replace("\u3000", " ")
    return re.sub(r"\s+", " ", value).strip().lstrip("○").strip()


_BLOCK_BREAK_TAGS = {"br", "p", "div", "tr", "li"}
_VOID_TAGS = {"br", "img", "hr", "meta", "link", "input", "col", "area", "base", "embed", "param", "source", "track", "wbr"}


@dataclass(frozen=True)
class ExtractedLine:
    text: str
    in_table: bool = False
    in_article: bool = False
    in_table_section: bool = False
    in_form_section: bool = False
    in_s_head: bool = False
    # Index into _StructuredLineExtractor.tables for the outermost <table>
    # this line was flushed inside of, or None outside any table. Lets the
    # caller attach recovered table rows to the block the lines belong to.
    table_index: int | None = None
    # src of a figure_frame <img> contained in this line's block (issue #129),
    # or "" when the block has no figure image. An image-only block flushes
    # as a marker line (text=""), which is how an empty src stays visible.
    image_src: str = ""


class _StructuredLineExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[tuple[str, frozenset[str]]] = []
        self._buf: list[str] = []
        self._skip = 0
        self.lines: list[ExtractedLine] = []
        self.seen_classes: set[str] = set()
        # Recovered <table> structures in document order: tables[i] is a list
        # of rows, each row a list of cell strings. A cell's paragraphs are
        # joined with "\n" so flattening the rows reproduces the line stream
        # the text path already produces for the same table. Span attributes
        # are not expanded: each source cell appears exactly once, in order.
        self.tables: list[list[list[str]]] = []
        self._table_depth = 0
        self._cur_table: list[list[str]] | None = None
        self._cur_table_index: int | None = None
        self._cur_row: list[str] | None = None
        self._cur_cell: list[str] | None = None
        # src values of figure_frame <img> tags seen since the last flush;
        # each rides along on the line flushed for its containing block.
        self._pending_image_srcs: list[str] = []

    def _close_cell(self) -> None:
        if self._cur_cell is None:
            return
        if self._cur_row is not None:
            self._cur_row.append("\n".join(self._cur_cell))
        self._cur_cell = None

    def _close_row(self) -> None:
        self._close_cell()
        if self._cur_row is None:
            return
        # The city emits an all-empty colspec row inside <thead>; it carries
        # no text (the line path drops it too), so it is not a data row.
        if self._cur_table is not None and any(cell.strip() for cell in self._cur_row):
            self._cur_table.append(self._cur_row)
        self._cur_row = None

    def _current_flags(self) -> tuple[bool, bool, bool, bool, bool]:
        in_table = False
        in_article = False
        in_table_section = False
        in_form_section = False
        in_s_head = False
        for tag, classes in self._stack:
            if tag == "table":
                in_table = True
            if "article" in classes:
                in_article = True
            if "table_section" in classes:
                in_table_section = True
            if "form_section" in classes:
                in_form_section = True
            if "s-head" in classes:
                in_s_head = True
        return in_table, in_article, in_table_section, in_form_section, in_s_head

    def _flush(self) -> None:
        pending_images = self._pending_image_srcs
        self._pending_image_srcs = []
        if not self._buf and not pending_images:
            return
        text = clean_text("".join(self._buf))
        self._buf.clear()
        if not text and not pending_images:
            return
        in_table, in_article, in_table_section, in_form_section, in_s_head = self._current_flags()
        table_index = self._cur_table_index if in_table else None

        def emit(line_text: str, image_src: str = "") -> None:
            self.lines.append(
                ExtractedLine(
                    text=line_text,
                    in_table=in_table,
                    in_article=in_article,
                    in_table_section=in_table_section,
                    in_form_section=in_form_section,
                    in_s_head=in_s_head,
                    table_index=table_index,
                    image_src=image_src,
                )
            )

        if text:
            first_image = pending_images.pop(0) if pending_images else ""
            emit(text, first_image)
            if self._cur_cell is not None:
                self._cur_cell.append(text)
            # Extra images in the same block become their own marker lines.
            for image_src in pending_images:
                emit("", image_src)
        else:
            # Image-only block: marker line(s) so the caller can attach the
            # figure to its block (and surface an empty/unresolved src).
            for image_src in pending_images:
                emit("", image_src)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in {"script", "style"}:
            self._skip += 1
        if t in _BLOCK_BREAK_TAGS:
            self._flush()
        raw_class = ""
        for k, v in attrs:
            if k.lower() == "class" and v:
                raw_class = v
                break
        classes = frozenset(raw_class.split())
        self.seen_classes.update(classes)
        if t not in _VOID_TAGS:
            self._stack.append((t, classes))
        # Figure images (issue #129): only an <img> with a figure_frame
        # ancestor is recorded, to ride along on its block's line. xref_frame
        # images stay with parse_resources' regex path (no double intake).
        if t == "img" and any("figure_frame" in ancestor_classes for _tag, ancestor_classes in self._stack):
            src = ""
            for k, v in attrs:
                if k.lower() == "src":
                    src = v or ""
                    break
            self._pending_image_srcs.append(src.strip())
        # Table structure recovery. Only the outermost table is structured;
        # a nested table's text still flows into the enclosing cell's lines.
        if t == "table":
            self._table_depth += 1
            if self._table_depth == 1:
                self._cur_table = []
                self.tables.append(self._cur_table)
                self._cur_table_index = len(self.tables) - 1
                self._cur_row = None
                self._cur_cell = None
        elif self._table_depth == 1 and t == "tr":
            self._close_row()
            self._cur_row = []
        elif self._table_depth == 1 and t in {"td", "th"} and self._cur_row is not None:
            self._flush()
            self._close_cell()
            self._cur_cell = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style"} and self._skip:
            self._skip -= 1
        if t in {"p", "div", "tr", "li"}:
            self._flush()
        if self._table_depth == 1 and t in {"td", "th"}:
            self._flush()
            self._close_cell()
        elif self._table_depth == 1 and t == "tr":
            self._close_row()
        elif t == "table" and self._table_depth >= 1:
            if self._table_depth == 1:
                self._flush()
                self._close_row()
                self._cur_table = None
                self._cur_table_index = None
            self._table_depth -= 1
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx][0] == t:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._buf.append(data)


def extract_structured_lines(
    html: str,
) -> tuple[list[ExtractedLine], str, frozenset[str], list[list[list[str]]]]:
    match = PRIMARY_RE.search(html)
    scope = match.group(0) if match else html
    cleaned = TOC_TITLE_RE.sub("", TOC_ITEM_RE.sub("", scope))
    parser = _StructuredLineExtractor()
    parser.feed(cleaned)
    parser.close()
    parser._flush()
    return parser.lines, scope, frozenset(parser.seen_classes), parser.tables


def extract_lines(html: str) -> tuple[list[str], str]:
    items, scope, _classes, _tables = extract_structured_lines(html)
    return [item.text for item in items], scope


_PAREN_OPENS = {"(", "（"}
_PAREN_CLOSES = {")", "）"}


def split_leading_heading(rest: str) -> tuple[str, str]:
    # Japanese ordinance headings mix full-width （） and half-width () freely,
    # including mismatched pairs such as (見出し）.  Count nesting depth across
    # both widths instead of requiring each close to match its opener's width,
    # so nested headings stay intact while legacy mismatched pairs still split.
    if not rest or rest[0] not in _PAREN_OPENS:
        return "", rest
    depth = 0
    for index, char in enumerate(rest):
        if char in _PAREN_OPENS:
            depth += 1
        elif char in _PAREN_CLOSES:
            depth -= 1
            if depth == 0:
                return rest[: index + 1], rest[index + 1 :].strip()
            if depth < 0:
                return "", rest
    return "", rest


def heading_identity(text: str) -> tuple[str, bool]:
    """Return a heading line without TOC noise, and whether it is deleted.

    ``第4節 学校の組織編成(第18条―第29条)`` is the table-of-contents spelling of a
    heading the body carries without the range, and ``第5節 鉱産税 削除`` is a
    section whose text was removed. Comparing the raw line with the body
    structure failed for both and raised a spurious warning (issue #50).
    """
    base = HEADING_RANGE_RE.sub("", text).strip()
    deleted = bool(DELETED_HEADING_RE.search(base))
    if deleted:
        base = DELETED_HEADING_RE.sub("", base).strip()
    return base, deleted


def parse_chapters(scope: str) -> list[dict[str, str]]:
    """Collect structural headings from the body scope only.

    The page TOC renders the same headings as <div class="in-chapter">, which
    teams up with a "(第N条―第M条)" range. The body copy in <div
    class="chapter"> carries no range, only number and title, so it is the
    authoritative one for article metadata.
    """
    chapters: list[dict[str, str]] = []
    for number, title in CHAPTER_HTML_RE.findall(scope):
        label = re.sub(r"\s+", " ", number).strip()
        heading = re.sub(r"\s+", " ", title).strip()
        if not label:
            continue
        is_section = label.endswith("節")
        chapters.append(
            {
                "kind": "section" if is_section else "chapter",
                "number": label,
                "title": heading,
                "text": f"{label} {heading}".strip(),
            }
        )
    return chapters


def parse_resources(scope: str, source_url: str) -> list[dict[str, Any]]:
    """Collect RTF/PNG form resources referenced by appendix headings."""
    resources: list[dict[str, Any]] = []
    images = [m.group(1) for m in XREF_IMG_RE.finditer(scope)]
    for position, (href, name, suffix) in enumerate(FORM_SECTION_RE.findall(scope), start=1):
        label = f"{name}{suffix}".strip()
        image = ""
        if position - 1 < len(images):
            image = images[position - 1]
        # Attach the thumbnail whose base matches the RTF file name.
        if not image and href:
            stem = href.rsplit(".", 1)[0]
            for candidate in images:
                if stem and candidate.startswith(stem):
                    image = candidate
                    break
        # Identity, not just order: appendix tables and 様式 share this list but
        # do not correspond to law.appendix_tables one-to-one (issue #61).
        kind = "appendix" if label.startswith(("別表", "附則別表")) else "form"
        resources.append(
            {
                "label": label,
                "kind": kind,
                "table_number": appendix_table_number(label) if kind == "appendix" else None,
                "table_branch": appendix_table_branch(label) if kind == "appendix" else None,
                "seq": position,
                "href": href,
                "image_url": image,
                "source_url": source_url,
            }
        )
    return resources


def build_resource_map(appendix_tables: list[str], resources: list[dict[str, Any]]) -> list[int | None]:
    """Map each appendix table to the resource that belongs to it.

    ``law.resources[n - 1]`` assumed the two lists line up in length and order,
    which breaks as soon as HTML tables and form_section (RTF/PNG) tables are
    mixed in one ordinance (issue #61). Match on the full 別表 key, branch
    number included, and let an unnumbered 別表 take the next unclaimed
    appendix resource in document order. Anything left over stays null.
    """
    by_key: dict[tuple[int, int], int] = {}
    unnumbered: list[int] = []
    unnumbered_annex: list[int] = []
    for position, resource in enumerate(resources):
        if resource.get("kind") != "appendix":
            continue
        label = str(resource.get("label") or "").lstrip()
        key = appendix_table_key(label)
        if key is None:
            if label.startswith("附則別表"):
                unnumbered_annex.append(position)
            else:
                unnumbered.append(position)
        elif key not in by_key:
            by_key[key] = position
    mapping: list[int | None] = []
    for table in appendix_tables:
        stripped = table.lstrip()
        if stripped.startswith("附則別表"):
            mapping.append(unnumbered_annex.pop(0) if unnumbered_annex else None)
            continue
        key = appendix_table_key(stripped)
        if key is not None:
            mapping.append(by_key.get(key))
            continue
        mapping.append(unnumbered.pop(0) if unnumbered else None)
    return mapping


def history_scope(html: str) -> str | None:
    match = HISTORY_SCOPE_RE.search(html)
    return match.group(0) if match else None


def parse_history(html: str) -> list[dict[str, str]]:
    scope = history_scope(html)
    if scope is None:
        return []
    table = HISTORY_TABLE_RE.search(scope)
    if table is None:
        return []
    history: list[dict[str, str]] = []
    for row in ENKAKU_ROW_RE.findall(table.group(1)):
        cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        cells = [c for c in cells if c and c not in {"◆", "◇"}]
        if len(cells) < 2:
            continue
        date, number = cells[0], cells[1]
        # Appendix rows such as "1 | 手数料の名称" have the same two-cell shape,
        # so only keep rows that really look like an enactment/amendment entry.
        if not HISTORY_DATE_RE.match(date) or not HISTORY_NUMBER_RE.match(number):
            continue
        history.append({"date": date, "number": number})
    return history


def parse_honbun(html: str, *, law_id: str, source_url: str, index_title: str = "") -> dict[str, Any]:
    line_items, _scope, seen_classes, tables = extract_structured_lines(html)
    # Figure marker lines (text="") carry no text; keep them out of the
    # plain-text stream so text/sha stay as they were before issue #129.
    lines = [item.text for item in line_items if item.text.strip()]
    has_article_markup = "article" in seen_classes
    has_table_section_markup = "table_section" in seen_classes
    has_s_head_markup = "s-head" in seen_classes
    chapters = parse_chapters(_scope)
    resources = parse_resources(_scope, source_url)
    # Body chapter lines appear verbatim ("第2章 見出し"), while the table
    # of contents renders the same heading with a "(第N条―第M条)" range.
    # Match only the verbatim form so the TOC does not consume the counter.
    chapter_texts = {c["text"] for c in chapters}
    title_match = TITLE_TAG_RE.search(html)
    secondary_match = SECONDARY_TITLE_RE.search(html)
    title = ""
    if secondary_match:
        title = clean_title(secondary_match.group(1))
    elif title_match:
        title = clean_title(title_match.group(1))
    elif index_title:
        title = index_title.strip()

    date_number_matches = DATENUMBER_RE.findall(html)
    enacted_date = ""
    ordinance_number = ""
    effective_note = ""
    if date_number_matches:
        first = clean_title(date_number_matches[0])
        split = DATE_NUMBER_SPLIT_RE.match(first)
        if split:
            enacted_date, ordinance_number = split.group(1).strip(), split.group(2).strip()
        else:
            enacted_date = first
        if len(date_number_matches) > 1:
            effective_note = clean_title(date_number_matches[1])

    taikei_match = TAIKEI_RE.search(html)
    classification = clean_title(taikei_match.group(1)) if taikei_match else ""

    preamble: list[str] = []
    articles: list[dict[str, Any]] = []
    supplements: list[str] = []
    appendix_tables: list[str] = []
    # Parallel to appendix_tables: the recovered HTML table rows for each
    # entry, or None when the entry has no <table> structure (a downloadable
    # file, or text rendered as plain paragraphs). Kept parallel, like
    # appendix_table_resource_index, so existing consumers of the string
    # list are untouched.
    appendix_table_rows: list[list[list[str]] | None] = []
    last_attached_table: int | None = None
    appendix_styles: list[str] = []
    # (appendix index, image src, non-empty lines already in that appendix
    # when the figure appeared) for figure_frame images seen while an
    # appendix table is open (issue #129); turned into resources after the
    # loop, on a separate path from parse_resources (see below). The line
    # count keeps each figure's position relative to the appendix text, which
    # the caption verification below needs.
    pending_figures: list[tuple[int, str, int]] = []
    # A chapter and a section are tracked separately: entering a section used
    # to overwrite the chapter, so articles under any section lost theirs (#81).
    current_chapter: dict[str, str] | None = None
    current_section: dict[str, str] | None = None
    chapter_index = 0
    mode = "preamble"
    current_article: dict[str, Any] | None = None
    pending_heading = ""
    deferred_heading = ""
    structure_warnings: list[str] = []
    # Headings that exist only to say the provision was deleted. They belong to
    # navigation, not to an article body, and must not be reported as a lost
    # structure (issue #50).
    deleted_headings: list[str] = []

    def flush_article() -> None:
        nonlocal current_article
        if current_article is not None:
            current_article["text"] = "\n".join(current_article.pop("_lines")).strip()
            articles.append(current_article)
            current_article = None

    def start_appendix_table(line_text: str) -> None:
        nonlocal last_attached_table
        appendix_tables.append(line_text)
        appendix_table_rows.append(None)
        last_attached_table = None

    def absorb_deferred_heading() -> None:
        """Attach a held-back heading to the block that is ending.

        A pending heading must never cross a structural boundary. Before
        issue #61 it survived a chapter heading and landed on the next article,
        and the amendment note it came from was lost from the article body.
        """
        nonlocal deferred_heading
        if not deferred_heading:
            return
        if current_article is not None:
            current_article["_lines"].append(deferred_heading)
        elif mode == "supplement" and supplements:
            supplements[-1] = supplements[-1] + "\n" + deferred_heading
        elif mode == "appendix" and appendix_tables:
            appendix_tables[-1] = appendix_tables[-1] + "\n" + deferred_heading
        elif mode == "style" and appendix_styles:
            appendix_styles[-1] = appendix_styles[-1] + "\n" + deferred_heading
        deferred_heading = ""

    for item in line_items:
        # Figure marker (issue #129): the extractor emits text="" lines only
        # for image-only blocks, so an empty text is itself the marker (this
        # is also how an empty src stays detectable). Only while an appendix
        # table is open does the image become a candidate for that table;
        # in every other mode it is discarded, so an article-body figure can
        # never attach to an appendix.
        is_figure_marker = not item.text.strip()
        if (is_figure_marker or item.image_src) and mode == "appendix" and appendix_tables:
            figure_src = item.image_src.strip()
            if not figure_src or not figure_src.startswith("word/"):
                structure_warnings.append(f"figure_image_unresolved:{figure_src or '(empty)'}")
            else:
                table_position = len(appendix_tables) - 1
                lines_before = sum(1 for text_line in appendix_tables[table_position].splitlines() if text_line.strip())
                pending_figures.append((table_position, figure_src, lines_before))
        if is_figure_marker:
            continue
        line = item.text.strip()
        if not line:
            continue
        if title and line in {title, f"○{title}"} and mode == "preamble" and not preamble:
            continue
        if enacted_date and line == enacted_date and mode == "preamble":
            continue
        if ordinance_number and line == ordinance_number and mode == "preamble":
            continue

        if not item.in_table:
            if (
                HEADING_LINE_RE.match(line)
                and not ITEM_RE.match(line)
                and mode in {"preamble", "article"}
                and not APPENDIX_TABLE_RE.match(line)
                and not is_amendment_note(line)
            ):
                if current_article is None:
                    pending_heading = line
                else:
                    deferred_heading = line
                continue

            if line in chapter_texts:
                absorb_deferred_heading()
                if chapter_index < len(chapters):
                    entry = chapters[chapter_index]
                    chapter_index += 1
                    if entry.get("kind") == "section":
                        current_section = entry
                    else:
                        current_chapter = entry
                        current_section = None
                continue
            if CHAPTER_LINE_RE.match(line) or SECTION_LINE_RE.match(line):
                absorb_deferred_heading()
                base, deleted = heading_identity(line)
                if any(line.startswith(text) for text in chapter_texts) or any(
                    base == text or base.startswith(text) for text in chapter_texts
                ):
                    continue
                if deleted:
                    deleted_headings.append(line)
                    continue
                structure_warnings.append(f"chapter_heading_unstructured:{line[:30]}")
                continue

            article_match = ARTICLE_START_RE.match(line)
            article_context_ok = (
                not item.in_table_section
                and not item.in_form_section
                and not item.in_s_head
                and (item.in_article or not has_article_markup)
            )
            if article_match and not item.in_article:
                rest_candidate = article_match.group(3).strip()
                if ARTICLE_REFERENCE_TAIL_RE.match(rest_candidate) or ARTICLE_CALLOUT_ONLY_RE.match(rest_candidate):
                    article_match = None
            starts_article = (
                bool(article_match)
                and article_context_ok
                and not SUPPLEMENT_HEAD_RE.match(line)
                and mode not in {"supplement", "appendix", "style"}
            )
            if deferred_heading:
                if starts_article:
                    if not pending_heading:
                        pending_heading = deferred_heading
                elif current_article is not None:
                    current_article["_lines"].append(deferred_heading)
                elif not pending_heading:
                    pending_heading = deferred_heading
                deferred_heading = ""

            if starts_article and article_match is not None:
                flush_article()
                mode = "article"
                number_text = article_match.group(1)
                branch = article_match.group(2)
                rest = article_match.group(3).strip()
                heading = pending_heading
                pending_heading = ""
                body_first = rest
                if rest.startswith(("(", "（")):
                    inline_heading, inline_body = split_leading_heading(rest)
                    if inline_heading:
                        heading, body_first = inline_heading, inline_body
                label = f"第{to_int(number_text)}条"
                if branch:
                    label += "".join(f"の{to_int(part)}" for part in branch.split("の") if part)
                current_article = {
                    "number": to_int(number_text),
                    "branch": to_int(branch.split("の")[1]) if branch else None,
                    "label": label,
                    "heading": heading,
                    "chapter": current_chapter["number"] if current_chapter else "",
                    "chapter_title": current_chapter["title"] if current_chapter else "",
                    "section": current_section["number"] if current_section else "",
                    "section_title": current_section["title"] if current_section else "",
                    "_lines": [line],
                    "paragraphs": [],
                }
                if body_first:
                    current_article["paragraphs"].append({"number": 1, "text": body_first, "items": []})
                continue

            if item.in_table_section:
                absorb_deferred_heading()
                flush_article()
                mode = "appendix"
                start_appendix_table(line)
                continue

            if item.in_form_section:
                if STYLE_SECTION_RE.match(line):
                    absorb_deferred_heading()
                    flush_article()
                    mode = "style"
                    appendix_styles.append(line)
                    continue
                if line.startswith(("別表", "附則別表")):
                    absorb_deferred_heading()
                    flush_article()
                    mode = "appendix"
                    start_appendix_table(line)
                    continue

            starts_supplement = (
                (item.in_s_head and SUPPLEMENT_HEAD_RE.match(line))
                or (not has_s_head_markup and SUPPLEMENT_RE.match(line))
            )
            if starts_supplement:
                absorb_deferred_heading()
                flush_article()
                mode = "supplement"
                supplements.append(line)
                continue

            if STYLE_SECTION_RE.match(line):
                absorb_deferred_heading()
                flush_article()
                mode = "style"
                appendix_styles.append(line)
                continue

            if APPENDIX_TABLE_RE.match(line) and not has_table_section_markup:
                if APPENDIX_START_RE.match(line):
                    absorb_deferred_heading()
                    flush_article()
                    mode = "appendix"
                    start_appendix_table(line)
                    continue
                if mode in {"article", "supplement"} and APPENDIX_TITLE_HINT_RE.match(line):
                    structure_warnings.append(f"appendix_marker_unparsed:{line[:30]}")
        elif deferred_heading:
            if current_article is not None:
                current_article["_lines"].append(deferred_heading)
            elif not pending_heading:
                pending_heading = deferred_heading
            deferred_heading = ""

        # Attach the recovered rows of a <table> to the appendix entry whose
        # lines it produced. Only the first line of each table triggers the
        # attach; a second table in the same entry extends the rows.
        if (
            item.table_index is not None
            and mode == "appendix"
            and appendix_tables
            and item.table_index != last_attached_table
        ):
            recovered = tables[item.table_index]
            if recovered:
                if appendix_table_rows[-1] is None:
                    appendix_table_rows[-1] = [list(row) for row in recovered]
                else:
                    appendix_table_rows[-1].extend(list(row) for row in recovered)
            last_attached_table = item.table_index

        if mode == "preamble":
            preamble.append(line)
        elif mode == "article" and current_article is not None:
            current_article["_lines"].append(line)
            paragraph_match = PARAGRAPH_RE.match(line)
            item_match = ITEM_RE.match(line)
            if item_match and current_article["paragraphs"]:
                current_article["paragraphs"][-1]["items"].append(
                    {"label": f"({to_int(item_match.group(1))})", "text": item_match.group(2).strip()}
                )
            elif paragraph_match and not line.startswith("第"):
                current_article["paragraphs"].append(
                    {"number": to_int(paragraph_match.group(1)), "text": paragraph_match.group(2).strip(), "items": []}
                )
            elif current_article["paragraphs"]:
                last = current_article["paragraphs"][-1]
                if last["items"]:
                    last["items"][-1]["text"] = (last["items"][-1]["text"] + " " + line).strip()
                else:
                    last["text"] = (last["text"] + " " + line).strip()
            else:
                current_article["paragraphs"].append({"number": 1, "text": line, "items": []})
        elif mode == "supplement":
            if supplements:
                supplements[-1] = supplements[-1] + "\n" + line if supplements[-1] != line else line
        elif mode == "appendix":
            if appendix_tables:
                appendix_tables[-1] = appendix_tables[-1] + "\n" + line
        elif mode == "style":
            if appendix_styles:
                appendix_styles[-1] = appendix_styles[-1] + "\n" + line

    flush_article()

    # Figure resources (issue #129) are built only now that each appendix's
    # heading is final, and appended at the end of `resources`: the
    # parse_resources xref/form order and seq assignment must not see them.
    # Every figure seen while its appendix was open becomes its own resource
    # entry (multi-panel appendices such as r122RG00000289 別表第2/第3 keep
    # all panels); `appendix_table_resource_index` still points at the first
    # entry per appendix, so the existing map contract is unchanged and the
    # remaining panels are reachable through the `resources` list itself.
    figure_counts: dict[int, int] = {}
    # Non-empty lines seen after this appendix's last figure (0 when the
    # appendix has no pending figure): body text following an illustration
    # proves the appendix is not a caption-only figure table.
    lines_after_last_figure: dict[int, int] = {}
    next_seq = max((int(resource.get("seq") or 0) for resource in resources if isinstance(resource, dict)), default=0)
    for table_position, figure_src, lines_before in pending_figures:
        figure_counts[table_position] = figure_counts.get(table_position, 0) + 1
        total_lines = sum(1 for text_line in appendix_tables[table_position].splitlines() if text_line.strip())
        lines_after_last_figure[table_position] = max(total_lines - lines_before, 0)
        label = appendix_tables[table_position].split("\n", 1)[0].strip()
        next_seq += 1
        resources.append(
            {
                "label": label,
                "kind": "appendix",
                "table_number": appendix_table_number(label),
                "table_branch": appendix_table_branch(label),
                "seq": next_seq,
                "href": "",
                "image_url": figure_src,
                "source_url": source_url,
            }
        )

    body_text = "\n".join(preamble)
    plain_text = "\n".join(lines)
    parse_warnings: list[str] = list(structure_warnings)
    # An ordinance can legitimately have no 第N条 in its main body: 抄 versions of
    # amendment ordinances consist only of 附則, and 別表-only ordinances carry
    # nothing but appendix tables. Only a law with no structured content at all
    # is a parse failure (issue #95 follow-up).
    if not articles and not body_text and not supplements and not appendix_tables:
        parse_warnings.append("no_articles_parsed")
    for parsed_article in articles:
        item_lines = [
            article_line
            for article_line in parsed_article["text"].splitlines()
            if ITEM_RE.match(article_line.strip())
        ]
        structured_items = sum(len(paragraph.get("items", [])) for paragraph in parsed_article["paragraphs"])
        if len(item_lines) != structured_items:
            parse_warnings.append(
                f"item_structure_mismatch:{parsed_article['label']}:text={len(item_lines)}:structured={structured_items}"
            )
    # Appendix tables that have a downloadable RTF/PNG but no body text are
    # not silently published as complete tables (issue #51).
    # Decided from the resolved mapping, not from "resources exist": a law whose
    # only resources are 様式 must not flag a one-line table heading that has no
    # file of its own (issue #61 review).
    for table_position, (table, resource_index) in enumerate(
        zip(appendix_tables, build_resource_map(appendix_tables, resources))
    ):
        resource = resources[resource_index] if resource_index is not None else None
        # One caption line may accompany each figure panel of this appendix.
        # An image assigned by parse_resources (no pending figure) keeps the
        # legacy allowance of a single caption line.
        figure_count = figure_counts.get(table_position, 0) or 1
        if is_external_resource_only(table, resource, True, figure_count):
            parse_warnings.append(f"external_resource_only:{table[:30]}")
        elif isinstance(resource, dict) and str(resource.get("image_url") or "").strip():
            # An image-assigned appendix whose lines after the heading exceed
            # one caption per figure stays complete, but whether those extra
            # lines are mere captions cannot be verified from the text alone
            # when every line precedes a figure. Body text after the last
            # figure (e.g. r122RG00000758 別紙, where an emblem figure sits
            # inside prose) verifies the appendix is not caption-only, so
            # the warning is reserved for the genuinely ambiguous shape:
            # all lines before the figures and more than one per figure.
            nonempty_lines = [line for line in table.splitlines() if line.strip()]
            if len(nonempty_lines) - 1 > figure_count and lines_after_last_figure.get(table_position, 0) == 0:
                parse_warnings.append(f"figure_caption_lines_unverified:{nonempty_lines[0].strip()[:30]}")
    history = parse_history(html)
    if not history and history_scope(html) is not None:
        parse_warnings.append("history_table_empty_or_unrecognized")
    return {
        "id": law_id,
        "title": title or index_title,
        "index_title": index_title,
        "enacted_date": enacted_date,
        "ordinance_number": ordinance_number,
        "effective_note": effective_note,
        "classification": classification,
        "source_url": source_url,
        "preamble": preamble,
        "body_text": body_text,
        "articles": articles,
        "article_count": len(articles),
        "supplements": supplements,
        "appendix_tables": appendix_tables,
        "appendix_table_rows": appendix_table_rows,
        "appendix_styles": appendix_styles,
        "chapters": chapters,
        "deleted_headings": deleted_headings,
        "resources": resources,
        # Explicit table -> resource mapping. Consumers must use this instead of
        # law.resources[n - 1] (issue #61).
        "appendix_table_resource_index": build_resource_map(appendix_tables, resources),
        "history": history,
        "plain_text": plain_text,
        "text_sha256": hashlib.sha256(plain_text.encode("utf-8")).hexdigest(),
        "parse_warnings": parse_warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Parse one Higashimatsushima ordinance body HTML file.")
    parser.add_argument("html")
    parser.add_argument("--id", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--title", default="")
    parser.add_argument("--output", default="-")
    args = parser.parse_args()
    html = Path(args.html).read_text(encoding="utf-8", errors="replace")
    data = parse_honbun(html, law_id=args.id, source_url=args.url, index_title=args.title)
    rendered = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if args.output == "-":
        print(rendered, end="")
    else:
        Path(args.output).write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
