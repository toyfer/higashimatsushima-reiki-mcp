#!/usr/bin/env python3
from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

CHUNK_SHARD_SIZE = 500
LENGTH_NORM_ALPHA = 0.25
APPENDIX_BOOST = 1.5
POSTING_SHARD_COUNT = 16
MAX_POSTINGS_PER_TERM = 50
MAX_POSTINGS_PER_LAW_PER_TERM = 3
SNIPPET_CHARS = 280
LONG_ARTICLE_CHARS = 1200

_WS_RE = re.compile(r"\s+")


def fnv1a_32(value: str) -> int:
    result = 2166136261
    for char in value:
        result ^= ord(char)
        result = (result * 16777619) & 0xFFFFFFFF
    return result


def normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(value or "")).lower()
    return "".join(char for char in normalized if char.isalnum())


def text_bigrams(value: str) -> list[str]:
    normalized = normalize_text(value)
    if len(normalized) < 2:
        return [normalized] if normalized else []
    return [normalized[index : index + 2] for index in range(len(normalized) - 1)]


def _collapse(value: str) -> str:
    return _WS_RE.sub(" ", str(value or "")).strip()


def _paragraph_text(paragraph: dict[str, Any]) -> str:
    parts = [str(paragraph.get("text") or "")]
    for item in paragraph.get("items") or []:
        if isinstance(item, dict):
            parts.append(str(item.get("text") or ""))
    return _collapse(" ".join(parts))


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。．！？])")


def split_long_text(text: str, limit: int = LONG_ARTICLE_CHARS) -> list[str]:
    """Split collapsed prose into sentence-packed segments of at most `limit` chars.

    A long preamble used to become one oversized chunk, which lost weight against
    the length normalisation and pushed the ordinance out of the top postings
    (issue #92).
    """
    collapsed = _collapse(text)
    if len(collapsed) <= limit:
        return [collapsed] if collapsed else []
    segments: list[str] = []
    current = ""
    for sentence in (part for part in _SENTENCE_SPLIT_RE.split(collapsed) if part):
        while len(sentence) > limit:
            if current:
                segments.append(current)
                current = ""
            segments.append(sentence[:limit])
            sentence = sentence[limit:]
        if current and len(current) + len(sentence) > limit:
            segments.append(current)
            current = sentence
        else:
            current += sentence
    if current:
        segments.append(current)
    return segments


def _article_text(article: dict[str, Any]) -> str:
    text = _collapse(str(article.get("text") or ""))
    if text:
        return text
    return _collapse(" ".join(_paragraph_text(p) for p in article.get("paragraphs") or [] if isinstance(p, dict)))


def _preamble_text(law: dict[str, Any]) -> str:
    body_text = _collapse(str(law.get("body_text") or ""))
    if body_text:
        return body_text
    preamble = law.get("preamble") or []
    skip = {_collapse(str(law.get(key) or "")) for key in ("enacted_date", "ordinance_number", "title")}
    skip.discard("")
    if isinstance(preamble, list):
        kept = [_collapse(str(part)) for part in preamble]
        kept = [part for part in kept if part and part not in skip]
        text = _collapse(" ".join(kept))
    elif isinstance(preamble, str):
        text = _collapse(preamble)
    else:
        text = ""
    # When articles exist, preamble lines are mostly title/date/number
    # boilerplate; only keep a substantive purpose/scope statement.
    if (law.get("articles") or []) and len(text) < 20:
        return ""
    return text


def _resource_at(law: dict[str, Any], position: int, label: str = "") -> dict[str, Any] | None:
    """Resolve the downloadable file that belongs to one appendix table.

    The resource list mixes 様式 and 別表 entries, so a positional lookup alone
    attaches unrelated forms to a table. ``appendix_table_resource_index`` is
    the authoritative mapping; label matching and position are only fallbacks
    for data built before that mapping existed.
    """
    resources = law.get("resources") or []
    if not isinstance(resources, list):
        return None
    mapping = law.get("appendix_table_resource_index")
    if isinstance(mapping, list):
        if 0 <= position < len(mapping):
            index = mapping[position]
            if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < len(resources):
                item = resources[index]
                return item if isinstance(item, dict) else None
        return None
    wanted = label.strip()
    if len(wanted) >= 4:
        for item in resources:
            if not isinstance(item, dict):
                continue
            candidate = str(item.get("label") or "").strip()
            if len(candidate) < 4:
                continue
            if wanted.startswith(candidate) or candidate.startswith(wanted):
                return item
    if 0 <= position < len(resources):
        item = resources[position]
        return item if isinstance(item, dict) else None
    return None


def _style_resource_at(law: dict[str, Any], position: int) -> dict[str, Any] | None:
    """Resolve the downloadable file that belongs to one 様式.

    ``appendix_style_resource_index`` (built by the parser, issue #128) is
    the only authority here: unlike appendix tables there is no label or
    positional fallback, so a law without the mapping gets no resource.
    """
    resources = law.get("resources") or []
    if not isinstance(resources, list):
        return None
    mapping = law.get("appendix_style_resource_index")
    if isinstance(mapping, list) and 0 <= position < len(mapping):
        index = mapping[position]
        if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < len(resources):
            item = resources[index]
            return item if isinstance(item, dict) else None
    return None


def chunk_law(law: dict[str, Any]) -> list[dict[str, Any]]:
    law_id = str(law.get("id") or "")
    title = str(law.get("title") or "")
    source_url = str(law.get("source_url") or "")
    chunks: list[dict[str, Any]] = []

    def add(
        label: str,
        heading: str,
        body: str,
        kind: str,
        content_status: str = "complete",
        resource: dict[str, Any] | None = None,
        unit_index: int | None = None,
    ) -> None:
        collapsed = _collapse(body)
        if not collapsed:
            return
        search_parts = [title]
        if not (label and collapsed.startswith(label)):
            search_parts.append(label)
        if heading:
            search_parts.append(heading)
        search_parts.append(collapsed)
        chunk: dict[str, Any] = {
            "law_id": law_id,
            "title": title,
            "label": label,
            "heading": heading,
            "kind": kind,
            "source_url": source_url,
            "content_status": content_status,
            "snippet": collapsed[:SNIPPET_CHARS],
            # Full body text, kept so the Worker can verify a phrase and
            # build a query-aware window instead of trusting bigram
            # coincidence alone (issues #49, #52).
            "text": collapsed,
            "search_text": _collapse(" ".join(search_parts)),
        }
        if unit_index is not None:
            chunk["unit_index"] = unit_index
        if resource is not None:
            chunk["resource"] = {
                "label": str(resource.get("label") or ""),
                "href": str(resource.get("href") or ""),
                "image_url": str(resource.get("image_url") or ""),
            }
        chunks.append(chunk)

    preamble = _preamble_text(law)
    for index, segment in enumerate(split_long_text(preamble)):
        label = "前文" if index == 0 else f"前文（{index + 1}）"
        add(label, "", segment, "preamble")
    for article in law.get("articles") or []:
        if not isinstance(article, dict):
            continue
        label = str(article.get("label") or "")
        heading = str(article.get("heading") or "")
        body = _article_text(article)
        paragraphs = [p for p in article.get("paragraphs") or [] if isinstance(p, dict)]
        if not paragraphs:
            add(label, heading, body, "article")
            continue
        if len(body) <= LONG_ARTICLE_CHARS:
            add(label, heading, body, "article")
            continue
        for paragraph in paragraphs:
            number = paragraph.get("number", "")
            paragraph_label = f"{label} 第{number}項" if label and number != "" else label
            add(paragraph_label, heading, _paragraph_text(paragraph), "article_paragraph")
    for position, table in enumerate(law.get("appendix_tables") or []):
        raw_body = str(table)
        lines = raw_body.splitlines()
        first_line = lines[0].strip() if lines else ""
        label = first_line[:40] or f"別表{position + 1}"
        resource = _resource_at(law, position, label)
        # Appendix tables that only have a downloadable RTF/PNG are not
        # complete text: flag the chunk itself so the Worker can surface
        # content_status=external_resource_only per result (issue #65).
        external_only = resource is not None and "\n" not in raw_body.strip()
        content_status = "external_resource_only" if external_only else "complete"
        attached_resource = resource if external_only else None
        collapsed_lines = [_collapse(line) for line in lines if _collapse(line)]
        body_text = " ".join(collapsed_lines) if collapsed_lines else raw_body
        add(
            label,
            "",
            body_text,
            "appendix_table",
            content_status,
            attached_resource,
            unit_index=position + 1,
        )
    for position, style in enumerate(law.get("appendix_styles") or []):
        raw_body = str(style)
        lines = raw_body.splitlines()
        first_line = lines[0].strip() if lines else ""
        label = first_line[:40] or f"様式{position + 1}"
        resource = _style_resource_at(law, position)
        # Same rule as appendix tables above: a heading-only style whose
        # body is a downloadable RTF/PNG is external_resource_only, and the
        # resource is attached only in that case (issue #128).
        external_only = resource is not None and "\n" not in raw_body.strip()
        content_status = "external_resource_only" if external_only else "complete"
        attached_resource = resource if external_only else None
        collapsed_lines = [_collapse(line) for line in lines if _collapse(line)]
        body_text = " ".join(collapsed_lines) if collapsed_lines else raw_body
        add(
            label,
            "",
            body_text,
            "appendix_style",
            content_status,
            attached_resource,
            unit_index=position + 1,
        )
    for position, supplement in enumerate(law.get("supplements") or [], start=1):
        label = f"附則{position}" if len(law.get("supplements") or []) > 1 else "附則"
        add(label, "", str(supplement), "supplement", unit_index=position)
    return chunks


class SearchIndexBuilder:
    def __init__(self) -> None:
        self._chunks: list[dict[str, Any]] = []
        self._counts: list[Counter[str]] = []
        self._law_ids: set[str] = set()

    def add_law(self, law: dict[str, Any]) -> None:
        for chunk in chunk_law(law):
            counts = Counter(text_bigrams(chunk["search_text"]))
            if not counts:
                continue
            if chunk["law_id"]:
                self._law_ids.add(chunk["law_id"])
            self._chunks.append(chunk)
            self._counts.append(counts)

    def add_laws(self, laws: Iterable[dict[str, Any]]) -> None:
        for law in laws:
            self.add_law(law)

    def build(self, *, data_version: str, generated_at_utc: str) -> dict[str, Any]:
        total = len(self._chunks)
        df: Counter[str] = Counter()
        for counts in self._counts:
            df.update(counts.keys())
        idf = {term: math.log(1.0 + total / (1.0 + count)) for term, count in df.items()}
        # Mild document-length normalization: long appendix tables must not win
        # on raw digit/term repetition alone, while amount tables that define a
        # rule stay competitive because their matched terms keep high counts.
        # Appendix tables carry the operative thresholds/amounts in municipal
        # regulations, so they get a fixed boost against the length penalty;
        # full-corpus checks keep salary-style tables out of the top ranks
        # while decision-threshold tables stay reachable.
        lengths = [sum(counts.values()) for counts in self._counts]
        raw: dict[str, list[list[Any]]] = {}
        for index, counts in enumerate(self._counts):
            norm = max(lengths[index], 1) ** LENGTH_NORM_ALPHA
            boost = APPENDIX_BOOST if self._chunks[index].get("kind") == "appendix_table" else 1.0
            for term, count in counts.items():
                raw.setdefault(term, []).append(
                    [index, round((1.0 + math.log(count)) * idf[term] * boost / norm, 4)]
                )
        postings: dict[str, list[list[Any]]] = {}
        for term, entries in raw.items():
            entries.sort(key=lambda e: (-e[1], e[0]))
            per_law: Counter[str] = Counter()
            kept: list[list[Any]] = []
            for index, score in entries:
                law_id = str(self._chunks[index].get("law_id") or "")
                if law_id and per_law[law_id] >= MAX_POSTINGS_PER_LAW_PER_TERM:
                    continue
                kept.append([index, score])
                if law_id:
                    per_law[law_id] += 1
                if len(kept) >= MAX_POSTINGS_PER_TERM:
                    break
            postings[term] = kept
        chunk_files: dict[str, Any] = {}
        external_resource_chunks = 0
        external_resource_terms = 0
        for start in range(0, total, CHUNK_SHARD_SIZE):
            rows = []
            for index in range(start, min(start + CHUNK_SHARD_SIZE, total)):
                chunk = self._chunks[index]
                content_status = str(chunk.get("content_status") or "complete")
                if content_status != "complete":
                    external_resource_chunks += 1
                    external_resource_terms += len(chunk.get("search_text") or "")
                row: dict[str, Any] = {
                    "i": index,
                    "law_id": chunk["law_id"],
                    "title": chunk["title"],
                    "label": chunk["label"],
                    "heading": chunk["heading"],
                    "kind": chunk.get("kind", ""),
                    "source_url": chunk.get("source_url", ""),
                    "content_status": content_status,
                    "snippet": chunk["snippet"],
                    "text": chunk.get("text", chunk["snippet"]),
                }
                if chunk.get("unit_index") is not None:
                    row["unit_index"] = chunk["unit_index"]
                resource = chunk.get("resource")
                if isinstance(resource, dict):
                    row["resource"] = resource
                rows.append(row)
            chunk_files[f"chunks-{start // CHUNK_SHARD_SIZE:03d}.json"] = {"data_version": data_version, "chunks": rows}
        sharded: dict[int, dict[str, list[list[Any]]]] = {}
        for term in sorted(postings):
            sharded.setdefault(fnv1a_32(term) % POSTING_SHARD_COUNT, {})[term] = postings[term]
        posting_files = {
            f"postings-{shard:02d}.json": {"data_version": data_version, "terms": sharded.get(shard, {})}
            for shard in range(POSTING_SHARD_COUNT)
        }
        posting_terms = len(postings)
        posting_entries = sum(len(entries) for entries in postings.values())
        manifest = {
            "version": 1,
            "kind": "bigram-tfidf",
            "data_version": data_version,
            "generated_at_utc": generated_at_utc,
            "law_count": len(self._law_ids),
            "chunk_count": total,
            "chunk_shard_size": CHUNK_SHARD_SIZE,
            "length_norm_alpha": LENGTH_NORM_ALPHA,
            "appendix_boost": APPENDIX_BOOST,
            "posting_shards": POSTING_SHARD_COUNT,
            "max_postings_per_term": MAX_POSTINGS_PER_TERM,
            "max_postings_per_law_per_term": MAX_POSTINGS_PER_LAW_PER_TERM,
            # Vocabulary and total posting sizes, so index growth can be
            # monitored (raising these caps would enlarge the shards quickly).
            "posting_terms": posting_terms,
            "posting_entries": posting_entries,
            # Appendix tables whose body is only a downloadable file. The Worker
            # reports content_status per result so callers know the text is not
            # complete (issue #65).
            "external_resource_chunks": external_resource_chunks,
            "external_resource_chars": external_resource_terms,
            "files": {"chunks": sorted(chunk_files), "postings": sorted(posting_files)},
        }
        return {"manifest": manifest, "chunks": chunk_files, "postings": posting_files}

    def write(self, search_root: Path, *, data_version: str, generated_at_utc: str) -> dict[str, Any]:
        built = self.build(data_version=data_version, generated_at_utc=generated_at_utc)
        search_root.mkdir(parents=True, exist_ok=True)
        for group in ("chunks", "postings"):
            for name, data in built[group].items():
                (search_root / name).write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        manifest = built["manifest"]
        (search_root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return manifest


def build_search_index(laws: Iterable[dict[str, Any]]) -> SearchIndexBuilder:
    builder = SearchIndexBuilder()
    builder.add_laws(laws)
    return builder
