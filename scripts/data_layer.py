#!/usr/bin/env python3
"""In-repo data layer for ordinance sources (DESIGN D1-D8 + amendment A1).

Storage is governed by DESIGN amendment A1 (D1 revised): ``law.json`` is
parsed from the full fetched page, but ``source.html`` stores only the
extracted body layer -- the primary region plus the secondary region,
verbatim (see ``parse_honbun.extract_body_layer``). The full page is
never stored; a page whose body layer cannot be extracted fails closed
and writes nothing for that law. ``classification`` and ``history`` come
from the unstored 書誌情報 apparatus, so they are fetch-recorded fields
(``FETCH_RECORDED_FIELDS``): kept in ``law.json``, excluded from the
re-parse comparison, carried over on re-parse apply, and shape-checked
only by validation.

Layout (D1/D2 as amended)::

    data/
      laws/<id>/source.html   extracted body layer (primary + secondary, verbatim)
      laws/<id>/law.json      canonical parser output (no volatile builder fields, D3)
      manifest.json           per-law version tuple + dataset header

Each stored manifest entry also records the per-law extraction outcome
(``extraction``: stored under the body-layer scope -- amendment A1 §1);
failed laws in a batch are recorded in the batch report returned by
``store_laws`` (``{"stored": [...], "failed": [{"id", "reason"}]}``),
which the backfill caller persists as its coverage report. The
changed-only sweep path is ``store_sweep_laws`` (design step 5): a law
whose wire/source/text triple and metadata still match its manifest
entry is reported unchanged and left completely untouched. Its weekly
mode (PR-B) additionally prunes manifest entries absent from the
freshly collected full index, fail-closed behind the shrink guard
(``PRUNE_SHRINK_THRESHOLD``).

The manifest header carries ``schema_version`` (law.json shape, starts at 1),
``parser_commit`` (the scripts-tree commit that produced the stored JSON),
``generated_from`` (menu hash + content current date + law count), the
``fetched_at`` range and the dataset ``attribution`` block.  Each per-law
entry carries ``source_sha256`` (over the stored body layer, the re-parse
identity), ``wire_sha256`` (the raw-byte digest ``fetch_text`` already
computes over the full fetched page, recorded at fetch time only),
``text_sha256``, the real per-law ``fetched_at``, ``index_title`` and
``source_url`` (D2), plus ``parse_warnings`` copied from the stored JSON
so informational warnings are recorded in the manifest entry as D5 requires.

Stdlib only, no network anywhere in this module: ``store`` consumes text a
caller already fetched, ``reparse`` reads only stored sources (D5) and
``validate`` only reads the data tree.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parse_honbun import (
    BODY_LAYER_EXTRACTION_REASONS,
    HISTORY_DATE_RE,
    HISTORY_NUMBER_RE,
    BodyLayerExtractionError,
    extract_body_layer,
    parse_honbun,
)
from reiki_common import DATASET_ATTRIBUTION

SUPPORTED_SCHEMA_VERSION = 1
SAFE_ID_RE = re.compile(r"^r\d+RG\d+$", re.I)
# Volatile builder fields are added at Pages-build time and never stored (D3).
VOLATILE_FIELDS = ("fetched_at_utc", "menu_sha256", "content_current_date", "data_version")
# Fetch-recorded fields (amendment A1): sourced from the 書誌情報 apparatus
# of the full fetched page, which is not stored. Captured into law.json at
# store time; re-parse must exclude them from comparison and carry the
# stored values over on apply; validation checks presence/shape only.
FETCH_RECORDED_FIELDS = ("classification", "history")
# Apparatus-dependent warnings (parallel to FETCH_RECORDED_FIELDS): parse
# warnings produced from unstored regions of the full fetched page, so a
# re-parse of the stored body layer can never reproduce them. Grep
# classification of every warning site in scripts/parse_honbun.py:
# figure_image_unresolved, chapter_heading_unstructured and
# appendix_marker_unparsed come from lines of the stored primary region,
# and no_articles_parsed / item_structure_mismatch /
# external_resource_only / figure_caption_lines_unverified are derived
# from that same primary-parsed content -- all reproducible from the
# layer. history_table_empty_or_unrecognized is the sole exception: it
# is emitted when the 書誌情報 (shoshi) scope exists but its history
# table is empty/unrecognized, and the shoshi region is not stored.
# Contract: re-parse comparison ignores deltas in this set and --apply
# carries the stored values over, so an unchanged body reports unchanged
# and a recorded warning is never silently dropped.
APPARATUS_DEPENDENT_WARNINGS = ("history_table_empty_or_unrecognized",)
# Attribution keys every manifest must carry (validation, amendment A1):
# the DATASET_ATTRIBUTION fields, each a non-empty string.
# content_current_date is required (present and string-typed) whenever
# generated_from.content_current_date is non-empty, and optional (but
# string-typed when present) when the header date is unknown.
ATTRIBUTION_REQUIRED_FIELDS = tuple(DATASET_ATTRIBUTION)
COVERAGE_DROP_LIMIT = 0.10
# Weekly prune shrink guard (step 5 PR-B, D7 fail-closed): a freshly
# collected full index smaller than this fraction of the pre-run stored
# corpus is treated as a truncated crawl, never as a mass repeal --
# prune nothing and fail the run. Deliberately complementary to
# COVERAGE_DROP_LIMIT (0.90 == 1 - 0.10): index-attested deletions that
# pass this guard and whose remaining laws store successfully cannot
# trip validate_data's count-drop guard, while unattested drops (mass
# store failure, manual ops) still do.
PRUNE_SHRINK_THRESHOLD = 0.90


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def manifest_path(data_root: Path) -> Path:
    return Path(data_root) / "manifest.json"


def laws_dir(data_root: Path) -> Path:
    return Path(data_root) / "laws"


def law_dir(data_root: Path, law_id: str) -> Path:
    return laws_dir(data_root) / law_id


def _attribution_block(manifest: dict[str, Any]) -> dict[str, Any]:
    block = dict(DATASET_ATTRIBUTION)
    current_date = str((manifest.get("generated_from") or {}).get("content_current_date") or "")
    if current_date:
        block["content_current_date"] = current_date
    return block


def empty_manifest(schema_version: int = SUPPORTED_SCHEMA_VERSION, parser_commit: str = "") -> dict[str, Any]:
    return {
        "schema_version": schema_version,
        "parser_commit": parser_commit,
        "generated_from": {"menu_sha256": "", "content_current_date": "", "law_count": 0},
        "fetched_at_range": {"earliest": None, "latest": None},
        "attribution": dict(DATASET_ATTRIBUTION),
        "laws": {},
    }


def load_manifest(data_root: Path) -> dict[str, Any]:
    """Load data/manifest.json; a missing file means an empty manifest."""
    path = manifest_path(data_root)
    if not path.exists():
        return empty_manifest()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"manifest is not an object: {path}")
    data.setdefault("laws", {})
    data.setdefault("generated_from", {"menu_sha256": "", "content_current_date": "", "law_count": 0})
    data.setdefault("fetched_at_range", {"earliest": None, "latest": None})
    data.setdefault("attribution", _attribution_block(data))
    return data


def save_manifest(data_root: Path, manifest: dict[str, Any]) -> None:
    # The store/save path always writes the attribution block (amendment A1).
    manifest.setdefault("attribution", _attribution_block(manifest))
    path = manifest_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Sorted keys keep data commits diff-stable as laws are added/removed.
    text = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    # Write via a sibling temp file + replace so a failed save never
    # leaves a truncated manifest behind (per-law saves in store_laws
    # rely on the on-disk manifest always matching the stored files).
    tmp_path = path.with_name(".manifest.json.tmp")
    tmp_path.write_text(text, encoding="utf-8")
    tmp_path.replace(path)


def canonical_law(parser_output: dict[str, Any]) -> dict[str, Any]:
    """Parser output with volatile builder fields stripped (D3)."""
    return {k: v for k, v in parser_output.items() if k not in VOLATILE_FIELDS}


def _fetched_at_range(entries: Iterable[dict[str, Any]]) -> dict[str, Any]:
    stamps = [str(e.get("fetched_at") or "") for e in entries]
    stamps = [s for s in stamps if s]
    if not stamps:
        return {"earliest": None, "latest": None}
    return {"earliest": min(stamps), "latest": max(stamps)}


def _refresh_header(manifest: dict[str, Any], *, menu_sha256: str = "", content_current_date: str = "") -> None:
    generated_from = manifest.setdefault(
        "generated_from", {"menu_sha256": "", "content_current_date": "", "law_count": 0}
    )
    if menu_sha256:
        generated_from["menu_sha256"] = menu_sha256
    if content_current_date:
        generated_from["content_current_date"] = content_current_date
    generated_from["law_count"] = len(manifest.get("laws") or {})
    manifest["fetched_at_range"] = _fetched_at_range((manifest.get("laws") or {}).values())
    manifest["attribution"] = _attribution_block(manifest)


def _entry_from_fetch(fetch: dict[str, Any], law_data: dict[str, Any], *, source_text: str) -> dict[str, Any]:
    # source_sha256 is over the stored body layer (the re-parse identity);
    # wire_sha256 stays the fetch-time digest of the full page (amendment A1).
    return {
        "source_sha256": sha256_text(source_text),
        "wire_sha256": str(fetch.get("wire_sha256") or ""),
        "text_sha256": str(law_data.get("text_sha256") or ""),
        "fetched_at": str(fetch.get("fetched_at") or ""),
        "index_title": str(fetch.get("index_title") or fetch.get("title") or law_data.get("index_title") or ""),
        "source_url": str(fetch.get("source_url") or fetch.get("url") or law_data.get("source_url") or ""),
        "parse_warnings": list(law_data.get("parse_warnings") or []),
        # Per-law extraction outcome (amendment A1 §1, M2): entries are
        # only built after extract_body_layer has succeeded, so a stored
        # law records success under the body-layer scope. Failure reasons
        # for laws that never reach an entry use the same vocabulary
        # (BODY_LAYER_EXTRACTION_REASONS) in the batch report.
        "extraction": {"status": "stored", "scope": "body_layer", "reason": ""},
    }


def _prepare_store(fetch: dict[str, Any]) -> tuple[str, str, dict[str, Any], dict[str, Any]]:
    """Validate/extract/parse one fetch, writing nothing.

    Every failure-prone step (id/text shape, body-layer extraction,
    full-page parse) happens here, before any file is touched, so a
    failed law leaves no partial state on disk (M3).
    """
    law_id = str(fetch.get("id") or fetch.get("law_id") or "")
    if not SAFE_ID_RE.match(law_id):
        raise ValueError(f"invalid law id: {law_id!r}")
    if "text" not in fetch:
        raise ValueError(f"fetch for {law_id} has no text")
    text = str(fetch["text"])
    # Extract the body layer before anything is written: on failure this
    # law fails with a named problem and nothing is stored for it (no
    # whole-page fallback, amendment A1).
    try:
        layer = extract_body_layer(text)
    except BodyLayerExtractionError as exc:
        raise BodyLayerExtractionError(exc.reason, law_id=law_id) from exc
    entry_probe = _entry_from_fetch(fetch, {}, source_text=layer)
    # law.json is still parsed from the full fetched page, so title, dates,
    # classification and history are all captured at store time.
    law_data = canonical_law(
        parse_honbun(
            text,
            law_id=law_id,
            source_url=entry_probe["source_url"],
            index_title=entry_probe["index_title"],
        )
    )
    entry = _entry_from_fetch(fetch, law_data, source_text=layer)
    return law_id, layer, law_data, entry


def _write_law_files(data_root: Path, law_id: str, layer: str, law_data: dict[str, Any]) -> None:
    """Write source.html + law.json for one prepared law.

    Both files go through sibling temp files + replace, and the previous
    contents (if any) are snapshotted first: on any write failure the
    previous state is restored best-effort and the error re-raised, so
    the manifest (saved by the caller only after this returns) is never
    left describing files that were not fully written (M3).
    """
    directory = law_dir(data_root, law_id)
    source_path = directory / "source.html"
    law_path = directory / "law.json"
    directory_existed = directory.exists()
    old_source = source_path.read_bytes() if source_path.exists() else None
    old_law = law_path.read_bytes() if law_path.exists() else None
    source_tmp = directory / ".source.html.tmp"
    law_tmp = directory / ".law.json.tmp"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        source_tmp.write_bytes(layer.encode("utf-8"))
        source_tmp.replace(source_path)
        law_tmp.write_text(json.dumps(law_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        law_tmp.replace(law_path)
    except Exception:
        try:
            if old_source is None:
                source_path.unlink(missing_ok=True)
            else:
                source_tmp.write_bytes(old_source)
                source_tmp.replace(source_path)
            if old_law is None:
                law_path.unlink(missing_ok=True)
            else:
                law_tmp.write_bytes(old_law)
                law_tmp.replace(law_path)
        except OSError:
            pass
        for tmp in (source_tmp, law_tmp):
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        if not directory_existed:
            try:
                directory.rmdir()
            except OSError:
                pass
        raise


def _store_one(data_root: Path, manifest: dict[str, Any], fetch: dict[str, Any]) -> dict[str, Any]:
    law_id, layer, law_data, entry = _prepare_store(fetch)
    _write_law_files(data_root, law_id, layer, law_data)
    manifest.setdefault("laws", {})[law_id] = entry
    return entry


def store_law(
    data_root: Path,
    fetch: dict[str, Any],
    *,
    parser_commit: str = "",
    menu_sha256: str = "",
    content_current_date: str = "",
    schema_version: int = SUPPORTED_SCHEMA_VERSION,
) -> dict[str, Any]:
    """Store one fetched law and update the manifest. Returns the manifest entry.

    ``fetch`` keys: ``id``, ``text`` (the full decoded fetched page, parsed
    for ``law.json``; only its extracted body layer is stored as
    ``source.html``), ``wire_sha256`` (raw-byte digest of the full page
    from ``fetch_text``), ``source_url``, ``index_title`` and the real
    per-law ``fetched_at``. Raises ``BodyLayerExtractionError`` when the
    page has no complete body layer; nothing is written for that law.
    """
    manifest = load_manifest(data_root)
    manifest.setdefault("schema_version", schema_version)
    if parser_commit:
        manifest["parser_commit"] = parser_commit
    entry = _store_one(data_root, manifest, fetch)
    _refresh_header(manifest, menu_sha256=menu_sha256, content_current_date=content_current_date)
    save_manifest(data_root, manifest)
    return entry


def store_laws(
    data_root: Path,
    fetches: Iterable[dict[str, Any]],
    *,
    parser_commit: str = "",
    menu_sha256: str = "",
    content_current_date: str = "",
    schema_version: int = SUPPORTED_SCHEMA_VERSION,
    replace: bool = False,
) -> dict[str, Any]:
    """Store a batch of fetched laws, one independent outcome per law (M3).

    Returns the batch report ``{"stored": [<law_id>, ...], "failed":
    [{"id": <law_id>, "reason": <reason>}, ...]}`` -- for extraction
    failures ``reason`` is the BodyLayerExtractionError reason (the
    BODY_LAYER_EXTRACTION_REASONS vocabulary; M2 symmetry for failed
    laws, persisted by the backfill caller as its coverage report).
    One law's failure never aborts the batch. The manifest is saved
    after every successfully stored law (and once more at the end, so
    even an all-failed batch leaves a consistent manifest), and every
    law is fully prepared (extracted + parsed) before its files are
    written, so after any batch the on-disk state validates: a law's
    files and its manifest entry are never out of sync.

    With ``replace=True`` the manifest is rebuilt from the batch alone and law
    directories for ids in the previous manifest but not successfully
    stored in this batch are removed (deletion by file removal, D7; a
    failed law's stale stored version is therefore pruned, not kept).
    Without it, entries merge into the existing manifest (the daily
    tier stores only changed laws); a failed law keeps any previously
    stored version untouched.
    """
    fetches = list(fetches)
    previous = load_manifest(data_root) if replace else None
    manifest = empty_manifest(schema_version=schema_version, parser_commit=parser_commit) if replace else load_manifest(data_root)
    manifest.setdefault("schema_version", schema_version)
    if parser_commit:
        manifest["parser_commit"] = parser_commit
    stored: list[str] = []
    failed: list[dict[str, str]] = []
    for fetch in fetches:
        law_id = str(fetch.get("id") or fetch.get("law_id") or "") if isinstance(fetch, dict) else ""
        try:
            _store_one(data_root, manifest, fetch)
        except BodyLayerExtractionError as exc:
            failed.append({"id": str(exc.law_id or law_id), "reason": exc.reason})
            continue
        except Exception as exc:
            failed.append({"id": law_id, "reason": str(exc) or repr(exc)})
            continue
        stored.append(law_id)
        _refresh_header(manifest, menu_sha256=menu_sha256, content_current_date=content_current_date)
        save_manifest(data_root, manifest)
    if replace and previous is not None:
        kept = set(stored)
        for old_id in sorted(set((previous.get("laws") or {}).keys()) - kept):
            directory = law_dir(data_root, old_id)
            if directory.exists():
                shutil.rmtree(directory)
            (manifest.get("laws") or {}).pop(old_id, None)
    stored = list(dict.fromkeys(stored))
    _refresh_header(manifest, menu_sha256=menu_sha256, content_current_date=content_current_date)
    save_manifest(data_root, manifest)
    return {"stored": stored, "failed": failed}


class SweepShrinkGuardError(ValueError):
    """Weekly prune refused: collected index implausibly smaller than corpus.

    Raised by ``store_sweep_laws`` before anything is written, so a
    truncated index crawl can never become a mass deletion (PR-B
    fail-closed shrink guard). The sweep driver pre-checks the same
    condition before fetching (``prune_shrink_guard_tripped``) and
    reports it as a blocked run instead of reaching this raise.
    """

    def __init__(self, index_total: int, manifest_count: int) -> None:
        self.index_total = index_total
        self.manifest_count = manifest_count
        self.threshold = PRUNE_SHRINK_THRESHOLD
        super().__init__(
            f"weekly prune blocked by shrink guard: index_total={index_total} "
            f"< {PRUNE_SHRINK_THRESHOLD:.0%} of manifest_count={manifest_count}; "
            "refusing to prune (possible truncated index crawl)"
        )


def prune_shrink_guard_tripped(index_total: int, manifest_count: int) -> bool:
    """True when a weekly prune must be refused fail-closed (see threshold)."""
    return manifest_count > 0 and index_total < PRUNE_SHRINK_THRESHOLD * manifest_count


def _sweep_entry_matches(data_root: Path, law_id: str, stored: Any, prepared: dict[str, Any]) -> bool:
    """True when a prepared sweep entry is identical to the stored entry.

    Identity is the D4 hash triple plus the two manifest metadata fields
    the index supplies: ``wire_sha256`` (fetch-time digest of the full
    page), ``source_sha256`` (over the stored body layer), ``text_sha256``
    (over the parsed plain text), ``index_title`` and ``source_url``.
    ``fetched_at`` is deliberately *not* part of identity: a re-fetch of
    an unchanged law must not churn its record (step 5). The stored
    files must also still exist, so a manifest entry whose files were
    lost is re-stored (healed) instead of reported unchanged.
    """
    if not isinstance(stored, dict):
        return False
    for key in ("wire_sha256", "source_sha256", "text_sha256", "index_title", "source_url"):
        if str(stored.get(key) or "") != str(prepared.get(key) or ""):
            return False
    directory = law_dir(Path(data_root), law_id)
    return (directory / "source.html").exists() and (directory / "law.json").exists()


def store_sweep_laws(
    data_root: Path,
    fetches: Iterable[dict[str, Any]],
    *,
    parser_commit: str = "",
    menu_sha256: str = "",
    content_current_date: str = "",
    schema_version: int = SUPPORTED_SCHEMA_VERSION,
    prune_index_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Changed-only store for fetch->store sweeps (design step 5, PR-A/PR-B).

    A new entry point rather than a flag on ``store_laws``: the existing
    batch contract (``{"stored", "failed"}``, always-store, optional
    ``replace`` pruning) is kept byte-for-byte intact for its current
    callers, and the sweep gets its own report shape. Merge-only by
    default -- a sweep never prunes laws absent from its batch
    (``store_laws``'s ``replace=True`` remains that pruning path).

    Weekly prune (PR-B, D7): when ``prune_index_ids`` is given (the
    weekly driver passes the freshly collected full index's ids), then
    after storing, every manifest entry whose id is absent from that
    set is pruned -- its ``data/laws/<id>/`` directory is removed and
    the entry dropped (deletion by file removal; history retains it).
    The sweep driver passes this in weekly mode only; daily-diff never
    prunes. Fail-closed shrink guard: if the index is implausibly
    smaller than the pre-run stored corpus (``index_total`` below
    ``PRUNE_SHRINK_THRESHOLD`` of the manifest law count -- a truncated
    crawl, not a mass repeal), ``SweepShrinkGuardError`` is raised
    before anything is written and nothing is pruned or stored.

    Per law, the fetch is fully prepared first (body-layer extraction +
    full-page parse, writing nothing -- the M3 contract), then the
    prepared hash triple (wire/source/text) and metadata are compared
    with the manifest entry (``_sweep_entry_matches``):

    - all equal: the law is **unchanged**. Its files and manifest entry
      are not touched at all (no ``fetched_at`` churn, no manifest save
      for that law); a batch of only-unchanged laws leaves
      ``data/manifest.json`` byte-identical, header included.
    - otherwise: the law is stored through the existing amended path
      (``_write_law_files`` + entry + per-law manifest save).

    Wire-only change (wire differs, layer and text identical -- e.g.
    template chrome outside the body layer changed): the law counts as
    *stored*, not unchanged. ``wire_sha256`` is a fetch-time record, not
    a stored artifact (amendment A1 §2): the new wire digest and the
    real fetch time are recorded in the manifest entry, or the sweep
    filter stays permanently dirty and every later sweep re-reports the
    same cosmetic change as new. Only ``source.html`` is guaranteed
    byte-identical here (source/text identity is unchanged): when the
    wire change touches the unstored 書誌情報 apparatus, the full-page
    parse yields updated fetch-recorded fields (``classification`` /
    ``history``) and ``parse_warnings``, so ``law.json`` changes too --
    which is correct behaviour (recording is the point) and still
    classifies as source-only churn. Only a wire change outside every
    parsed region leaves the data commit manifest-only.

    Failures follow the ``store_laws`` M3 contract: extraction failures
    record the bare ``BODY_LAYER_EXTRACTION_REASONS`` reason, any other
    per-law failure its message; one law's failure never aborts the
    batch and never leaves inconsistent state -- a failed law keeps any
    previously stored version untouched. ``parser_commit``, when given,
    is only persisted together with a stored law (it names the commit
    that produced the stored JSON, D2), so an all-unchanged sweep under
    a new parser does not rewrite the header. The same rule covers the
    rest of the provenance header (the ``generated_from`` menu/date):
    those fields persist only when at least one law was stored, so a
    prune-only run -- like an all-unchanged one -- leaves them
    untouched and saves the manifest with entries removed but the
    provenance header byte-identical (only the derived law count /
    fetched-at range, which validate checks against the entries, are
    refreshed).

    Returns ``{"stored": [...], "unchanged": [...], "pruned": [...],
    "failed": [{"id", "reason"}], "counts": {"stored": n, "unchanged": n,
    "pruned": n, "failed": n}}`` (``pruned`` is empty unless
    ``prune_index_ids`` was given).
    """
    fetches = list(fetches)
    manifest = load_manifest(data_root)
    manifest_count_before = len(manifest.get("laws") or {})
    index_ids: set[str] | None = None
    if prune_index_ids is not None:
        index_ids = {str(law_id) for law_id in prune_index_ids}
        # Fail-closed shrink guard, checked before anything is written:
        # a truncated crawl must never prune (or store against) a corpus
        # it implausibly shrinks.
        if prune_shrink_guard_tripped(len(index_ids), manifest_count_before):
            raise SweepShrinkGuardError(len(index_ids), manifest_count_before)
    manifest.setdefault("schema_version", schema_version)
    # parser_commit is NOT set here: it persists only together with a
    # stored law (see the stored path below), so an all-unchanged or
    # prune-only sweep under a new parser leaves the header untouched.
    stored: list[str] = []
    unchanged: list[str] = []
    failed: list[dict[str, str]] = []
    for fetch in fetches:
        law_id = str(fetch.get("id") or fetch.get("law_id") or "") if isinstance(fetch, dict) else ""
        try:
            prepared_id, layer, law_data, entry = _prepare_store(fetch)
        except BodyLayerExtractionError as exc:
            failed.append({"id": str(exc.law_id or law_id), "reason": exc.reason})
            continue
        except Exception as exc:
            failed.append({"id": law_id, "reason": str(exc) or repr(exc)})
            continue
        existing = (manifest.get("laws") or {}).get(prepared_id)
        if existing is not None and _sweep_entry_matches(data_root, prepared_id, existing, entry):
            unchanged.append(prepared_id)
            continue
        try:
            _write_law_files(data_root, prepared_id, layer, law_data)
        except Exception as exc:
            failed.append({"id": prepared_id, "reason": str(exc) or repr(exc)})
            continue
        manifest.setdefault("laws", {})[prepared_id] = entry
        stored.append(prepared_id)
        # First successful store persists the provenance header (D2).
        if parser_commit:
            manifest["parser_commit"] = parser_commit
        _refresh_header(manifest, menu_sha256=menu_sha256, content_current_date=content_current_date)
        save_manifest(data_root, manifest)
    stored = list(dict.fromkeys(stored))
    unchanged = list(dict.fromkeys(unchanged))
    pruned: list[str] = []
    if index_ids is not None:
        # Weekly prune (PR-B): index-attested absence is the deletion
        # signal (D7). Directory + manifest entry are both removed, so
        # the post-prune tree validates clean.
        for law_id in sorted(set((manifest.get("laws") or {}).keys()) - index_ids):
            directory = law_dir(Path(data_root), law_id)
            if directory.exists():
                shutil.rmtree(directory)
            (manifest.get("laws") or {}).pop(law_id, None)
            pruned.append(law_id)
        if pruned:
            if stored:
                _refresh_header(manifest, menu_sha256=menu_sha256, content_current_date=content_current_date)
            else:
                # Prune-only run: no law was stored, so the provenance
                # header (parser_commit, generated_from menu/date) is
                # left byte-identical; only the derived law count /
                # fetched-at range are refreshed (validate checks them
                # against the remaining entries).
                _refresh_header(manifest)
            save_manifest(data_root, manifest)
    return {
        "stored": stored,
        "unchanged": unchanged,
        "pruned": pruned,
        "failed": failed,
        "counts": {
            "stored": len(stored),
            "unchanged": len(unchanged),
            "pruned": len(pruned),
            "failed": len(failed),
        },
    }


def remove_law(data_root: Path, law_id: str) -> bool:
    """Delete one stored law (directory + manifest entry). Returns whether it existed."""
    manifest = load_manifest(data_root)
    existed = law_id in (manifest.get("laws") or {})
    directory = law_dir(data_root, law_id)
    if directory.exists():
        shutil.rmtree(directory)
        existed = True
    if existed:
        (manifest.get("laws") or {}).pop(law_id, None)
        _refresh_header(manifest)
        save_manifest(data_root, manifest)
    return existed


def classify_law_change(old: dict[str, Any], new: dict[str, Any]) -> str:
    """Primary per-law class for a stored law present in both manifests (D4/D7).

    Precedence retitled > text_revision > source_only_churn > unchanged: a
    title/URL change is the most visible metadata event, text_sha256 change
    (with or without source change, e.g. parser-induced) is a real revision,
    and a source/wire change with identical text is cosmetic HTML churn.  The
    diff report records every underlying boolean so nothing is hidden.
    """
    retitled = str(old.get("index_title") or "") != str(new.get("index_title") or "") or str(
        old.get("source_url") or ""
    ) != str(new.get("source_url") or "")
    if retitled:
        return "retitled"
    if str(old.get("text_sha256") or "") != str(new.get("text_sha256") or ""):
        return "text_revision"
    if str(old.get("source_sha256") or "") != str(new.get("source_sha256") or "") or str(
        old.get("wire_sha256") or ""
    ) != str(new.get("wire_sha256") or ""):
        return "source_only_churn"
    return "unchanged"


def diff_manifests(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Hash-pair classification of every law between two manifests (D4/D7)."""
    old_laws = old.get("laws") or {}
    new_laws = new.get("laws") or {}
    counts = {"unchanged": 0, "source_only_churn": 0, "text_revision": 0, "added": 0, "deleted": 0, "retitled": 0}
    laws: dict[str, Any] = {}
    for law_id in sorted(set(old_laws) | set(new_laws)):
        old_entry = old_laws.get(law_id)
        new_entry = new_laws.get(law_id)
        if old_entry is None:
            classification = "added"
        elif new_entry is None:
            classification = "deleted"
        else:
            classification = classify_law_change(old_entry, new_entry)
        counts[classification] += 1
        detail: dict[str, Any] = {"classification": classification}
        if old_entry is not None and new_entry is not None:
            detail["source_changed"] = str(old_entry.get("source_sha256") or "") != str(new_entry.get("source_sha256") or "")
            detail["wire_changed"] = str(old_entry.get("wire_sha256") or "") != str(new_entry.get("wire_sha256") or "")
            detail["text_changed"] = str(old_entry.get("text_sha256") or "") != str(new_entry.get("text_sha256") or "")
            detail["retitled"] = str(old_entry.get("index_title") or "") != str(new_entry.get("index_title") or "") or str(
                old_entry.get("source_url") or ""
            ) != str(new_entry.get("source_url") or "")
            if detail["retitled"]:
                detail["old_index_title"] = str(old_entry.get("index_title") or "")
                detail["new_index_title"] = str(new_entry.get("index_title") or "")
        laws[law_id] = detail
    return {
        "counts": counts,
        "total_old": len(old_laws),
        "total_new": len(new_laws),
        "parser_commit_changed": str(old.get("parser_commit") or "") != str(new.get("parser_commit") or ""),
        "schema_version_old": old.get("schema_version"),
        "schema_version_new": new.get("schema_version"),
        "laws": laws,
    }


def validate_data(
    data_root: Path,
    previous_manifest: dict[str, Any] | None = None,
    previous_count: int | None = None,
) -> list[str]:
    """Manifest <-> files consistency problems (empty = valid), D2/D6."""
    root = Path(data_root)
    path = manifest_path(root)
    if not path.exists():
        return ["missing_manifest"]
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"unreadable_manifest:{exc!r}"]
    problems: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifest_not_object"]
    if manifest.get("schema_version") != SUPPORTED_SCHEMA_VERSION:
        problems.append(f"unsupported_schema_version:{manifest.get('schema_version')!r}")
    if "parser_commit" not in manifest:
        problems.append("missing_parser_commit")
    elif not str(manifest.get("parser_commit") or "").strip():
        problems.append("empty_parser_commit")
    # Attribution block (amendment A1): the store/save path writes it on
    # every new manifest, so its presence and source shape are required
    # here; additional keys inside the block are tolerated (additive).
    attribution = manifest.get("attribution")
    if attribution is None:
        problems.append("missing_attribution")
    elif not isinstance(attribution, dict):
        problems.append("bad_attribution_type")
    else:
        # Every DATASET_ATTRIBUTION key is required, string-typed and
        # non-empty (L1/F2): source_name/source_url were already checked
        # for emptiness; the three note fields are now checked the same.
        # content_current_date is required (present and string-typed)
        # whenever generated_from.content_current_date is non-empty, and
        # stays optional (string-typed when present) when it is unknown.
        # Additional keys inside the block are tolerated (additive).
        for key in ATTRIBUTION_REQUIRED_FIELDS:
            if key not in attribution:
                problems.append(f"missing_attribution_field:{key}")
            elif not isinstance(attribution[key], str):
                problems.append(f"bad_attribution_field_type:{key}")
            elif not attribution[key].strip():
                problems.append(f"bad_attribution_{key}")
        header_generated_from = manifest.get("generated_from")
        header_current_date = ""
        if isinstance(header_generated_from, dict):
            header_current_date = str(header_generated_from.get("content_current_date") or "")
        if "content_current_date" not in attribution:
            if header_current_date:
                problems.append("missing_attribution_field:content_current_date")
        elif not isinstance(attribution["content_current_date"], str):
            problems.append("bad_attribution_field_type:content_current_date")
    entries: dict[str, Any] = manifest.get("laws") or {}
    if not isinstance(entries, dict):
        return problems + ["bad_laws_type"]
    generated_from = manifest.get("generated_from") or {}
    header_count = generated_from.get("law_count")
    if header_count is not None and header_count != len(entries):
        problems.append(f"law_count_mismatch:header={header_count}:entries={len(entries)}")
    expected_range = _fetched_at_range(entries.values())
    recorded_range = manifest.get("fetched_at_range") or {}
    for bound in ("earliest", "latest"):
        if expected_range[bound] is not None and recorded_range.get(bound) != expected_range[bound]:
            problems.append(f"fetched_at_range_mismatch:{bound}")

    for law_id in sorted(entries):
        entry = entries[law_id] or {}
        if not isinstance(entry, dict):
            problems.append(f"bad_manifest_entry:{law_id}")
            entry = {}
        if not SAFE_ID_RE.match(law_id):
            problems.append(f"invalid_law_id:{law_id}")
        if not str(entry.get("wire_sha256") or "").strip():
            problems.append(f"empty_wire_sha256:{law_id}")
        if not str(entry.get("fetched_at") or "").strip():
            problems.append(f"empty_fetched_at:{law_id}")
        directory = law_dir(root, law_id)
        source_path = directory / "source.html"
        if not source_path.exists():
            problems.append(f"missing_source:{law_id}")
        elif sha256_bytes(source_path.read_bytes()) != str(entry.get("source_sha256") or ""):
            problems.append(f"source_sha256_mismatch:{law_id}")
        law_path = directory / "law.json"
        if not law_path.exists():
            problems.append(f"missing_law_json:{law_id}")
            continue
        try:
            law = json.loads(law_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            problems.append(f"unreadable_law_json:{law_id}:{exc!r}")
            continue
        if not isinstance(law, dict):
            problems.append(f"bad_law_json_type:{law_id}")
            continue
        if law.get("id") != law_id:
            problems.append(f"law_id_mismatch:{law_id}")
        if str(law.get("text_sha256") or "") != str(entry.get("text_sha256") or ""):
            problems.append(f"text_sha256_mismatch:{law_id}")
        for field in VOLATILE_FIELDS:
            if field in law:
                problems.append(f"volatile_field_in_canonical:{law_id}:{field}")
        # Fetch-recorded fields (amendment A1) cannot be re-derived from
        # the stored body layer, so they are checked for presence and
        # shape only -- never for agreement with the stored source.
        # Shape rules are the parser/builder ones: classification is a
        # string; history is a list of {date, number} rows whose values
        # match HISTORY_DATE_RE / HISTORY_NUMBER_RE.
        for field in FETCH_RECORDED_FIELDS:
            if field not in law:
                problems.append(f"fetch_recorded_field_missing:{law_id}:{field}")
                continue
            if field == "classification":
                if not isinstance(law[field], str):
                    problems.append(f"bad_classification_type:{law_id}")
            else:
                history_value = law[field]
                if not isinstance(history_value, list):
                    problems.append(f"bad_history_type:{law_id}")
                else:
                    for history_entry in history_value:
                        if not isinstance(history_entry, dict):
                            problems.append(f"bad_history_entry:{law_id}")
                            continue
                        date_value = str(history_entry.get("date") or "")
                        number_value = str(history_entry.get("number") or "")
                        if not HISTORY_DATE_RE.match(date_value) or not HISTORY_NUMBER_RE.match(number_value):
                            problems.append(f"bad_history_row:{law_id}:{date_value[:20]}:{number_value[:20]}")
        if entry.get("source_url") and law.get("source_url") != entry.get("source_url"):
            problems.append(f"source_url_mismatch:{law_id}")
        if "index_title" in entry and law.get("index_title") != entry.get("index_title"):
            problems.append(f"index_title_mismatch:{law_id}")
        if "parse_warnings" in entry and list(law.get("parse_warnings") or []) != list(entry.get("parse_warnings") or []):
            problems.append(f"parse_warnings_mismatch:{law_id}")

    directory_root = laws_dir(root)
    if directory_root.exists():
        for child in sorted(directory_root.iterdir()):
            if child.is_dir() and child.name not in entries:
                problems.append(f"orphan_law_dir:{child.name}")

    prev_count = previous_count
    if prev_count is None and previous_manifest is not None:
        prev_laws = previous_manifest.get("laws") or {}
        prev_count = len(prev_laws) if isinstance(prev_laws, dict) else 0
    if prev_count:
        drop = (prev_count - len(entries)) / prev_count
        if drop > COVERAGE_DROP_LIMIT:
            problems.append(f"count_drop_too_large:{prev_count}->{len(entries)}")
    return problems


def _warning_delta(old_warnings: list[str], new_warnings: list[str]) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    # Imported lazily: build_static_api imports this module for --from-data,
    # so a top-level import here would be circular.
    from build_static_api import classify_warning

    def delta(source: list[str], other: list[str]) -> list[dict[str, str]]:
        remaining = list(other)
        out: list[dict[str, str]] = []
        for warning in source:
            if warning in remaining:
                remaining.remove(warning)
            else:
                out.append({"warning": warning, "class": classify_warning(warning)})
        return out

    return delta(list(new_warnings), list(old_warnings)), delta(list(old_warnings), list(new_warnings))


def reparse_data(data_root: Path, *, parser_commit: str = "", apply: bool = False) -> dict[str, Any]:
    """Offline re-parse of every stored source (zero network, D5).

    Returns the change report: per law whether the canonical JSON changed and
    the warning delta classified blocking/informational/unclassified.  The
    comparison excludes FETCH_RECORDED_FIELDS and --apply carries their
    stored values over; apparatus-dependent warnings
    (APPARATUS_DEPENDENT_WARNINGS) are likewise carried over and their
    deltas ignored.  With
    ``apply=True`` changed JSON is written back and the manifest updated, but
    only when no blocking/unclassified warning was newly added and no law
    failed to re-parse; otherwise the report carries ``refused`` and nothing
    is written (a blocking class fails the data commit, D5).
    """
    root = Path(data_root)
    manifest = load_manifest(root)
    entries: dict[str, Any] = manifest.get("laws") or {}
    laws: dict[str, Any] = {}
    summary = {
        "total": 0,
        "changed": 0,
        "unchanged": 0,
        "errors": 0,
        "blocking_added": 0,
        "informational_added": 0,
        "unclassified_added": 0,
        "blocking_removed": 0,
        "informational_removed": 0,
        "unclassified_removed": 0,
    }
    pending_writes: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for law_id in sorted(entries):
        entry = entries[law_id] or {}
        summary["total"] += 1
        directory = law_dir(root, law_id)
        source_path = directory / "source.html"
        law_path = directory / "law.json"
        if not source_path.exists():
            laws[law_id] = {"changed": False, "error": "missing_source"}
            summary["errors"] += 1
            continue
        try:
            stored = json.loads(law_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            laws[law_id] = {"changed": False, "error": f"unreadable_law_json:{exc!r}"}
            summary["errors"] += 1
            continue
        text = source_path.read_bytes().decode("utf-8", errors="replace")
        try:
            reparsed = canonical_law(
                parse_honbun(
                    text,
                    law_id=law_id,
                    source_url=str(entry.get("source_url") or ""),
                    index_title=str(entry.get("index_title") or ""),
                )
            )
        except Exception as exc:
            laws[law_id] = {"changed": False, "error": f"parse_error:{exc!r}"}
            summary["errors"] += 1
            continue
        # Fetch-recorded fields are not re-derivable from the stored body
        # layer (the layer re-parse yields "" / [] for them): carry the
        # stored values over and exclude the fields from comparison, so
        # an --apply can never wipe them (amendment A1).
        for field in FETCH_RECORDED_FIELDS:
            if field in stored:
                reparsed[field] = copy.deepcopy(stored[field])
        # Apparatus-dependent warnings are produced from unstored
        # regions, so the layer re-parse can never reproduce them (M1):
        # carry the stored values over and drop any such warning from
        # the re-parse side, making deltas in this set invisible to the
        # comparison and to --apply (parallel to FETCH_RECORDED_FIELDS).
        merged_warnings = [
            w for w in (reparsed.get("parse_warnings") or []) if w not in APPARATUS_DEPENDENT_WARNINGS
        ]
        for warning in stored.get("parse_warnings") or []:
            if warning in APPARATUS_DEPENDENT_WARNINGS and warning not in merged_warnings:
                merged_warnings.append(warning)
        reparsed["parse_warnings"] = merged_warnings
        changed = {k: v for k, v in reparsed.items() if k not in FETCH_RECORDED_FIELDS} != {
            k: v for k, v in stored.items() if k not in FETCH_RECORDED_FIELDS
        }
        added, removed = _warning_delta(
            list(stored.get("parse_warnings") or []), list(reparsed.get("parse_warnings") or [])
        )
        for item in added:
            summary[f"{item['class']}_added"] = summary.get(f"{item['class']}_added", 0) + 1
        for item in removed:
            summary[f"{item['class']}_removed"] = summary.get(f"{item['class']}_removed", 0) + 1
        laws[law_id] = {
            "changed": changed,
            "old_text_sha256": str(stored.get("text_sha256") or ""),
            "new_text_sha256": str(reparsed.get("text_sha256") or ""),
            "added_warnings": added,
            "removed_warnings": removed,
        }
        summary["changed" if changed else "unchanged"] += 1
        if changed:
            pending_writes.append((law_id, reparsed, entry))

    blocking_added = summary["blocking_added"] + summary["unclassified_added"]
    report: dict[str, Any] = {
        "summary": summary,
        "parser_commit": parser_commit or str(manifest.get("parser_commit") or ""),
        "applied": False,
        "refused": False,
        "laws": laws,
    }
    if apply:
        if blocking_added or summary["errors"]:
            report["refused"] = True
            report["refuse_reason"] = (
                "blocking_or_unclassified_warnings_added" if blocking_added else "reparse_errors"
            )
            return report
        for law_id, reparsed, entry in pending_writes:
            (law_dir(root, law_id) / "law.json").write_text(
                json.dumps(reparsed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            entry["text_sha256"] = str(reparsed.get("text_sha256") or "")
            entry["parse_warnings"] = list(reparsed.get("parse_warnings") or [])
        if parser_commit:
            manifest["parser_commit"] = parser_commit
        _refresh_header(manifest)
        save_manifest(root, manifest)
        report["applied"] = True
        report["written"] = [law_id for law_id, _data, _entry in pending_writes]
    return report


def _load_json_file(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _emit(report: Any, out: str | None) -> None:
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(text, encoding="utf-8")
    print(text, end="")


def _cmd_store(args: argparse.Namespace) -> int:
    raw = _load_json_file(Path(args.input))
    if not isinstance(raw, list):
        print("ERROR: store input must be a list of fetch entries", file=sys.stderr)
        return 2
    fetches: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            print("ERROR: store input entries must be objects", file=sys.stderr)
            return 2
        entry = dict(item)
        if "text" not in entry and entry.get("source_path"):
            candidate = Path(str(entry["source_path"]))
            if not candidate.is_absolute():
                beside_input = Path(args.input).resolve().parent / candidate
                candidate = beside_input if beside_input.exists() else candidate
            entry["text"] = candidate.read_text(encoding="utf-8", errors="replace")
            entry.setdefault("wire_sha256", sha256_bytes(candidate.read_bytes()))
        fetches.append(entry)
    report = store_laws(
        Path(args.data_root),
        fetches,
        parser_commit=args.parser_commit,
        menu_sha256=args.menu_sha256,
        content_current_date=args.content_current_date,
        replace=args.replace,
    )
    _emit(report, "")
    if report["failed"]:
        names = ", ".join(f"{item['id']}:{item['reason']}" for item in report["failed"])
        print(f"ERROR: {len(report['failed'])} law(s) failed to store: {names}", file=sys.stderr)
        return 2
    print(f"stored {len(report['stored'])} law(s) under {args.data_root}", file=sys.stderr)
    return 0


def _cmd_diff(args: argparse.Namespace) -> int:
    old = _load_json_file(Path(args.old_manifest))
    new = _load_json_file(Path(args.new_manifest))
    _emit(diff_manifests(old, new), args.out)
    return 0


def _cmd_reparse(args: argparse.Namespace) -> int:
    report = reparse_data(Path(args.data_root), parser_commit=args.parser_commit, apply=args.apply)
    _emit(report, args.out)
    blocking_added = report["summary"]["blocking_added"] + report["summary"]["unclassified_added"]
    if report.get("refused") or (args.fail_on_blocking and blocking_added):
        return 3
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    previous = _load_json_file(Path(args.previous_manifest)) if args.previous_manifest else None
    problems = validate_data(Path(args.data_root), previous_manifest=previous)
    _emit({"ok": not problems, "problems": problems}, args.out)
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Store, diff, re-parse and validate the in-repo law data layer (offline).")
    sub = parser.add_subparsers(dest="command", required=True)

    p_store = sub.add_parser("store", help="Store fetched (text, wire_digest) entries + index metadata")
    p_store.add_argument("--data-root", default="data")
    p_store.add_argument("--input", required=True, help="JSON list of {id,text(full fetched page)|source_path,wire_sha256,source_url,index_title,fetched_at}")
    p_store.add_argument("--parser-commit", default="")
    p_store.add_argument("--menu-sha256", default="")
    p_store.add_argument("--content-current-date", default="")
    p_store.add_argument("--replace", action="store_true", help="Rebuild the manifest from this batch only")
    p_store.set_defaults(func=_cmd_store)

    p_diff = sub.add_parser("diff", help="Hash-pair classification between two manifests")
    p_diff.add_argument("--old-manifest", required=True)
    p_diff.add_argument("--new-manifest", required=True)
    p_diff.add_argument("--out", default="")
    p_diff.set_defaults(func=_cmd_diff)

    p_reparse = sub.add_parser("reparse", help="Offline re-parse of stored sources")
    p_reparse.add_argument("--data-root", default="data")
    p_reparse.add_argument("--parser-commit", default="")
    p_reparse.add_argument("--apply", action="store_true", help="Write changed JSON back (refused on blocking warning deltas)")
    p_reparse.add_argument("--fail-on-blocking", action="store_true", help="Exit 3 when a blocking/unclassified warning was newly added")
    p_reparse.add_argument("--out", default="")
    p_reparse.set_defaults(func=_cmd_reparse)

    p_validate = sub.add_parser("validate", help="Manifest <-> files consistency + count-drop guard")
    p_validate.add_argument("--data-root", default="data")
    p_validate.add_argument("--previous-manifest", default="")
    p_validate.add_argument("--out", default="")
    p_validate.set_defaults(func=_cmd_validate)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc!r}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
