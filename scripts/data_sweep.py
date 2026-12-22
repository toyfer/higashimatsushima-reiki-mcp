#!/usr/bin/env python3
"""Fetch -> changed-only store sweep driver (design step 5, PR-A).

A separate script rather than a ``data_layer`` CLI subcommand: fetching
is a network act and ``data_layer`` is documented network-free
(``store`` consumes text a caller already fetched), so the sweep's
fetch/selection policy lives here and the storage policy stays in
``data_layer``. This driver reuses the repo's existing pieces instead
of adding a second crawler or HTTP stack:

- the index is the existing ``daily_check.py`` collect output
  (``data/status/latest.json`` shape: ``laws`` = ``[{id, title, url,
  source_page}]`` plus ``menu_sha256`` / ``current_date``);
- fetching is ``daily_check.fetch_text`` (same retry/backoff, same
  wire digest), with the same ``0.35`` s default delay as the current
  full build (``build_static_api.py --delay``);
- storing is ``data_layer.store_sweep_laws`` (changed-only; unchanged
  laws are left byte-for-byte untouched).

Modes (D4 tiers):

- ``weekly``: fetch every law in the current index.
- ``daily-diff``: fetch only laws that are new in the index, retitled,
  or moved (``url``/``source_page`` changed) versus the previous index
  supplied with ``--previous-index``, plus laws missing from the
  manifest. Everything else is reported ``skipped`` and not fetched.
  Note: a law moved by ``source_page`` only (same url/title/body) is
  fetched, but the manifest has no ``source_page`` field (D2 carries
  ``source_url`` only), so the changed-only store then reports it
  ``unchanged`` -- selection and storage identity are separate checks.

Per selected law the driver builds the fetch entry the store path
expects -- full page ``text``, the ``fetch_text`` wire digest, the
real per-law ``fetched_at`` (captured when the fetch returns),
``index_title`` from the index and ``source_url`` from the index --
then runs the changed-only store once over the batch. Per-law fetch
failures are collected exactly like store failures; one law's failure
never aborts the batch.

The coverage report is written as JSON to ``--coverage-report``:
``{"mode", "parser_commit", "counts": {"index_total", "selected",
"stored", "unchanged", "pruned", "failed", "skipped"}, "laws": [{"id",
"outcome": "stored"|"unchanged"|"failed"|"skipped"|"pruned", "reason",
"selection_reason"}, ...]}`` in index order, followed by any pruned
(index-absent) laws. A summary line is printed to stdout. Exit code
is nonzero (1) iff any law failed or pruning was blocked by the
shrink guard; usage/configuration errors (missing or empty index,
unresolvable parser commit) exit 2 before any fetch.

``parser_commit`` for the manifest comes from the checkout's git HEAD
(``git rev-parse HEAD`` in ``--repo-root``, default the repository
root containing this script) -- the driver runs inside the repo in
CI, so the digest is wired explicitly and never a hand-typed
constant. ``--parser-commit`` exists only as an explicit override for
tests/local runs.

Deletion (PR-B): in weekly mode only, after storing, manifest entries
absent from the freshly collected full index are pruned (files +
entry removed, reported ``pruned``; see ``store_sweep_laws``).
Daily-diff never prunes. Fail-closed shrink guard: a weekly index
implausibly smaller than the stored corpus (see
``data_layer.PRUNE_SHRINK_THRESHOLD``) prunes and stores nothing and
fails the run before any fetch -- a truncated crawl must never nuke
the corpus.

Stdlib only. No city-site fetch happens in tests: ``fetch_text`` is
injected/mocked there.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from daily_check import fetch_text  # noqa: E402  (patched in tests as data_sweep.fetch_text)
from data_layer import (  # noqa: E402
    PRUNE_SHRINK_THRESHOLD,
    SAFE_ID_RE,
    SweepShrinkGuardError,
    load_manifest,
    prune_shrink_guard_tripped,
    store_sweep_laws,
)

DEFAULT_DELAY_SECONDS = 0.35

FetchFn = Callable[[str], tuple[str, str]]


def read_index(path: Path) -> dict[str, Any]:
    """Read a daily_check collect output (``data/status/latest.json``).

    Returns ``{"laws": {id: law, ...} (file order), "menu_sha256": str,
    "content_current_date": str}``. A bare list of laws is also
    accepted. A missing file reads as an empty index (the previous
    index of a daily-diff run may legitimately not exist yet); callers
    that require a current index must check for emptiness themselves
    (``main`` does).
    """
    path = Path(path)
    if not path.exists():
        return {"laws": {}, "menu_sha256": "", "content_current_date": ""}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        laws_raw: list[Any] = raw
        menu_sha256 = ""
        current_date = ""
    elif isinstance(raw, dict):
        laws_raw = raw.get("laws") or []
        if not isinstance(laws_raw, list):
            raise ValueError(f"index laws is not a list: {path}")
        menu_sha256 = str(raw.get("menu_sha256") or "")
        current_date = str(raw.get("current_date") or raw.get("content_current_date") or "")
    else:
        raise ValueError(f"index is not an object or list: {path}")
    laws: dict[str, Any] = {}
    for entry in laws_raw:
        if isinstance(entry, dict):
            laws[str(entry.get("id") or "")] = entry
        else:
            laws[""] = entry
    return {"laws": laws, "menu_sha256": menu_sha256, "content_current_date": current_date}


def _index_title(law: dict[str, Any]) -> str:
    return str(law.get("title") or law.get("index_title") or "")


def _index_url(law: dict[str, Any]) -> str:
    return str(law.get("url") or law.get("source_url") or "")


def select_laws(
    mode: str,
    current: dict[str, Any],
    previous: dict[str, Any],
    manifest_ids: set[str],
) -> dict[str, str]:
    """Selected law ids -> selection reason, in current-index order.

    ``weekly`` selects every law. ``daily-diff`` selects, per D4, laws
    new in the index, retitled, or moved (``url`` or ``source_page``
    changed) versus the previous index, plus laws missing from the
    manifest. Reason precedence when several apply (first wins):
    ``new_in_index`` > ``retitled`` > ``moved`` > ``missing_from_manifest``.
    """
    if mode == "weekly":
        return {law_id: "weekly" for law_id in current}
    if mode != "daily-diff":
        raise ValueError(f"unknown sweep mode: {mode!r}")
    selected: dict[str, str] = {}
    for law_id, law in current.items():
        if not isinstance(law, dict):
            selected[law_id] = "new_in_index"
            continue
        old = previous.get(law_id)
        if not isinstance(old, dict):
            selected[law_id] = "new_in_index"
        elif _index_title(law) != _index_title(old):
            selected[law_id] = "retitled"
        elif _index_url(law) != _index_url(old) or str(law.get("source_page") or "") != str(
            old.get("source_page") or ""
        ):
            selected[law_id] = "moved"
        elif law_id not in manifest_ids:
            selected[law_id] = "missing_from_manifest"
    return selected


def git_head_commit(repo_root: Path) -> str:
    """The checkout's git HEAD SHA (the manifest ``parser_commit``)."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(Path(repo_root)), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(f"could not resolve git HEAD in {repo_root}: {exc!r}") from exc
    sha = proc.stdout.strip()
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", sha):
        raise RuntimeError(f"git HEAD in {repo_root} is not a commit SHA: {sha!r}")
    return sha


def run_sweep(
    current: dict[str, Any],
    previous: dict[str, Any],
    data_root: Path,
    *,
    mode: str = "weekly",
    parser_commit: str = "",
    menu_sha256: str = "",
    content_current_date: str = "",
    delay: float = DEFAULT_DELAY_SECONDS,
    fetch_fn: FetchFn | None = None,
) -> dict[str, Any]:
    """Fetch the selected laws and run the changed-only store.

    Returns the coverage report dict (see module docstring). Fetch
    failures and store failures both land in ``failed`` outcomes with
    their reason; everything else is stored/unchanged/skipped.
    """
    fetch = fetch_fn or fetch_text
    manifest_ids = set((load_manifest(Path(data_root)).get("laws") or {}).keys())
    selected = select_laws(mode, current, previous, manifest_ids)
    if mode == "weekly" and prune_shrink_guard_tripped(len(current), len(manifest_ids)):
        # Fail-closed shrink guard (PR-B): the collected index is
        # implausibly smaller than the stored corpus -- treat it as a
        # truncated crawl, not a mass repeal. Fetch and store nothing,
        # prune nothing, and report a blocked run (main exits 1; the
        # workflow's stored/pruned commit gates stay closed).
        blocked: list[dict[str, str]] = [
            {"id": law_id, "outcome": "skipped", "reason": "shrink_guard_blocked", "selection_reason": selected.get(law_id, "")}
            for law_id in current
        ]
        return {
            "mode": mode,
            "parser_commit": parser_commit,
            "prune_blocked": True,
            "shrink_guard": {
                "index_total": len(current),
                "manifest_count": len(manifest_ids),
                "threshold": PRUNE_SHRINK_THRESHOLD,
            },
            "counts": {
                "index_total": len(current),
                "selected": len(selected),
                "stored": 0,
                "unchanged": 0,
                "pruned": 0,
                "failed": 0,
                "skipped": len(current),
            },
            "laws": blocked,
        }
    outcomes: dict[str, dict[str, str]] = {}
    fetches: list[dict[str, Any]] = []
    for law_id, reason in selected.items():
        law = current.get(law_id) or {}
        url = _index_url(law) if isinstance(law, dict) else ""
        if not isinstance(law, dict) or not SAFE_ID_RE.match(law_id) or not url:
            outcomes[law_id] = {"outcome": "failed", "reason": "invalid_index_entry", "selection_reason": reason}
            continue
        try:
            text, wire_sha256 = fetch(url)
        except Exception as exc:  # per-law isolation: collect, never abort
            outcomes[law_id] = {
                "outcome": "failed",
                "reason": str(exc) or repr(exc),
                "selection_reason": reason,
            }
            continue
        fetched_at = datetime.now(timezone.utc).isoformat()
        if delay > 0:
            time.sleep(delay)
        fetches.append(
            {
                "id": law_id,
                "text": text,
                "wire_sha256": wire_sha256,
                "fetched_at": fetched_at,
                "index_title": _index_title(law),
                "source_url": url,
            }
        )
    prune_blocked = False
    if fetches or mode == "weekly":
        # Weekly mode always reaches the store (even with no successful
        # fetches) so index-attested pruning still runs; the shrink
        # guard inside the store re-checks fail-closed before writing.
        try:
            store_report = store_sweep_laws(
                Path(data_root),
                fetches,
                parser_commit=parser_commit,
                menu_sha256=menu_sha256,
                content_current_date=content_current_date,
                prune_index_ids=set(current.keys()) if mode == "weekly" else None,
            )
        except SweepShrinkGuardError:
            # Defense in depth: the pre-fetch check above already
            # refuses this, but a corpus changed under the driver must
            # still not prune or store.
            prune_blocked = True
            store_report = {"stored": [], "unchanged": [], "pruned": [], "failed": []}
    else:
        # Nothing fetched (all selected failed/invalid, or none
        # selected): do not touch the data tree at all. Daily-diff
        # never prunes, so there is nothing else to do.
        store_report = {"stored": [], "unchanged": [], "pruned": [], "failed": []}
    if prune_blocked:
        for law_id in (entry["id"] for entry in fetches):
            outcomes[law_id] = {
                "outcome": "skipped",
                "reason": "shrink_guard_blocked",
                "selection_reason": selected.get(law_id, ""),
            }
    stored_ids = set(store_report["stored"])
    unchanged_ids = set(store_report["unchanged"])
    # store_sweep_laws keys outcomes by law id; map its entries back.
    pending = {entry["id"]: entry for entry in fetches}
    for law_id in pending:
        reason = selected[law_id]
        if law_id in stored_ids:
            outcomes[law_id] = {"outcome": "stored", "reason": "", "selection_reason": reason}
        elif law_id in unchanged_ids:
            outcomes[law_id] = {"outcome": "unchanged", "reason": "", "selection_reason": reason}
    for failure in store_report["failed"]:
        law_id = failure["id"]
        outcomes[law_id] = {
            "outcome": "failed",
            "reason": failure["reason"],
            "selection_reason": selected.get(law_id, ""),
        }
    laws_report: list[dict[str, str]] = []
    counts = {
        "index_total": len(current),
        "selected": len(selected),
        "stored": 0,
        "unchanged": 0,
        "pruned": 0,
        "failed": 0,
        "skipped": 0,
    }
    for law_id in current:
        if law_id in outcomes:
            entry = dict(outcomes[law_id])
        else:
            entry = {"outcome": "skipped", "reason": "not_selected", "selection_reason": ""}
        entry = {"id": law_id, **entry}
        counts[entry["outcome"]] += 1
        laws_report.append(entry)
    # Pruned laws are absent from the index by definition, so they
    # cannot appear in index order above; append them after it.
    for law_id in store_report.get("pruned") or []:
        entry = {"id": law_id, "outcome": "pruned", "reason": "absent_from_index", "selection_reason": ""}
        counts["pruned"] += 1
        laws_report.append(entry)
    report: dict[str, Any] = {
        "mode": mode,
        "parser_commit": parser_commit,
        "counts": counts,
        "laws": laws_report,
    }
    if prune_blocked:
        report["prune_blocked"] = True
        report["shrink_guard"] = {
            "index_total": len(current),
            "manifest_count": len(manifest_ids),
            "threshold": PRUNE_SHRINK_THRESHOLD,
        }
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fetch selected index laws and store them changed-only (design step 5)."
    )
    parser.add_argument("--mode", choices=("weekly", "daily-diff"), default="weekly")
    parser.add_argument("--index", default="data/status/latest.json", help="Current index (daily_check collect output)")
    parser.add_argument(
        "--previous-index",
        default="",
        help="Previous index for daily-diff (missing/unset reads as an empty index)",
    )
    parser.add_argument("--data-root", default="data")
    parser.add_argument("--coverage-report", required=True, help="Coverage report JSON output path")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY_SECONDS)
    parser.add_argument("--parser-commit", default="", help="Override git HEAD (tests/local only; CI uses git HEAD)")
    parser.add_argument("--repo-root", default="", help="Repo root for git HEAD (default: parent of scripts/)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        current_index = read_index(Path(args.index))
        if not current_index["laws"]:
            print(f"ERROR: no laws in index {args.index}", file=sys.stderr)
            return 2
        previous_index = read_index(Path(args.previous_index)) if args.previous_index else {"laws": {}}
        repo_root = Path(args.repo_root) if args.repo_root else Path(__file__).resolve().parent.parent
        parser_commit = args.parser_commit.strip() or git_head_commit(repo_root)
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc!r}", file=sys.stderr)
        return 2
    report = run_sweep(
        current_index["laws"],
        previous_index["laws"],
        Path(args.data_root),
        mode=args.mode,
        parser_commit=parser_commit,
        menu_sha256=current_index["menu_sha256"],
        content_current_date=current_index["content_current_date"],
        delay=args.delay,
    )
    coverage_path = Path(args.coverage_report)
    coverage_path.parent.mkdir(parents=True, exist_ok=True)
    coverage_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    counts = report["counts"]
    print(
        f"sweep mode={args.mode} selected={counts['selected']} stored={counts['stored']} "
        f"unchanged={counts['unchanged']} pruned={counts.get('pruned', 0)} failed={counts['failed']} "
        f"skipped={counts['skipped']} coverage={args.coverage_report}"
    )
    return 1 if counts["failed"] or report.get("prune_blocked") else 0


if __name__ == "__main__":
    raise SystemExit(main())
