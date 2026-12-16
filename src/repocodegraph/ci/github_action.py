"""GitHub Action PR impact formatter, local git diff analyzer, and comment upserter."""

from __future__ import annotations

import io
import json
import logging
import os
import posixpath
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from repocodegraph.core.analyzer import GraphAnalyzer
from repocodegraph.core.models import EdgeKind, NodeKind, RepoMeta, SymbolNode
from repocodegraph.core.registry import ParserRegistry
from repocodegraph.core.store import GraphStore
from repocodegraph.github.fetcher import PullRequestFile, PullRequestInfo
from repocodegraph.github.pr_impact import PrImpactResult, analyze_pr_impact
from repocodegraph.github.url_parser import GitHubUrlError, parse_github_target

logger = logging.getLogger(__name__)

PR_COMMENT_MARKER = "<!-- repocodegraph-pr-impact -->"
GITHUB_API_VERSION = "2022-11-28"
DEFAULT_GITHUB_API_BASE = "https://api.github.com"
REPOCODEGRAPH_WEB_BASE = "https://repocodegraph.com"
ATTRIBUTION_URL = "https://github.com/SaurabhJumnalkar/repocodegraph"
DEFAULT_MAX_MERMAID_NODES = 20
DEFAULT_MAX_MERMAID_EDGES = 25
DEFAULT_COLLAPSE_THRESHOLD = 8
MAX_COMMENT_PAGES = 20
_HTTP_TIMEOUT_SECONDS = 30
_GIT_TIMEOUT_SECONDS = 60


class GitHubCommentError(RuntimeError):
    """Raised when posting or updating a GitHub PR comment fails unexpectedly."""

    def __init__(self, message: str, status_code: int = 0) -> None:
        super().__init__(message)
        self.status_code = status_code


class LocalGitError(RuntimeError):
    """Raised when local git diff/ref inspection fails."""


@dataclass(frozen=True, slots=True)
class DeletedSymbolRisk:
    """A symbol deleted in the PR that still had upstream callers in the base graph."""

    symbol: SymbolNode
    upstream_callers: list[SymbolNode] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class PrDiffContext:
    """Base-vs-head diff breakdown and immediate dependency edges for PR reporting."""

    added_symbols: list[SymbolNode] = field(default_factory=list)
    modified_symbols: list[SymbolNode] = field(default_factory=list)
    deleted_symbols: list[SymbolNode] = field(default_factory=list)
    deleted_with_callers: list[DeletedSymbolRisk] = field(default_factory=list)
    base_circular_imports: int | None = None
    immediate_edges: list[tuple[str, str, str]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class LocalPrAnalysis:
    """Result bundle produced by `analyze_local_pr_impact`."""

    result: PrImpactResult
    diff_context: PrDiffContext


@dataclass(frozen=True, slots=True)
class UpsertCommentResult:
    """Outcome of an idempotent GitHub PR comment upsert."""

    action: Literal["created", "updated", "skipped_forbidden"]
    status_code: int
    comment_id: int | None = None
    html_url: str = ""
    message: str = ""


def _run_git(
    repo_path: Path,
    args: Sequence[str],
    *,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    """Execute a git command safely without invoking a shell."""
    cmd = ["git", "-C", str(repo_path), *args]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        check=False,
        timeout=_GIT_TIMEOUT_SECONDS,
    )
    if check and proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        raise LocalGitError(f"git {' '.join(args)} failed ({proc.returncode}): {stderr}")
    return proc


def _resolve_git_root(repo_path: Path) -> Path:
    proc = _run_git(repo_path, ["rev-parse", "--show-toplevel"], check=False)
    if proc.returncode == 0:
        raw = proc.stdout.decode("utf-8", errors="replace").strip()
        if raw:
            return Path(raw).resolve()
    return repo_path.resolve()


def _resolve_commit_sha(repo_path: Path, ref: str) -> str:
    proc = _run_git(repo_path, ["rev-parse", "--verify", f"{ref}^{{commit}}"], check=False)
    if proc.returncode != 0:
        return ""
    return proc.stdout.decode("utf-8", errors="replace").strip()


def _collect_git_diff_files(
    repo_path: Path,
    *,
    base_ref: str,
    head_ref: str,
) -> list[PullRequestFile]:
    """Collect changed files between `base_ref` and `head_ref` as `PullRequestFile` entries."""
    # Prefer merge-base three-dot diff so unrelated base commits don't pollute PR diff.
    status_proc = _run_git(
        repo_path,
        ["diff", "--name-status", "-M", f"{base_ref}...{head_ref}"],
        check=False,
    )
    diff_spec = f"{base_ref}...{head_ref}"
    if status_proc.returncode != 0:
        diff_spec = f"{base_ref}..{head_ref}"
        status_proc = _run_git(
            repo_path,
            ["diff", "--name-status", "-M", base_ref, head_ref],
            check=True,
        )
        numstat_proc = _run_git(
            repo_path,
            ["diff", "--numstat", "-M", base_ref, head_ref],
            check=False,
        )
    else:
        numstat_proc = _run_git(
            repo_path,
            ["diff", "--numstat", "-M", diff_spec],
            check=False,
        )

    line_counts: dict[str, tuple[int, int]] = {}
    if numstat_proc.returncode == 0:
        for line in numstat_proc.stdout.decode("utf-8", errors="replace").splitlines():
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            add_raw, del_raw = parts[0], parts[1]
            target_path = parts[-1].strip().replace("\\", "/")
            adds = int(add_raw) if add_raw.isdigit() else 0
            dels = int(del_raw) if del_raw.isdigit() else 0
            line_counts[target_path] = (adds, dels)

    pr_files: list[PullRequestFile] = []
    for line in status_proc.stdout.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        raw_status = parts[0].strip()
        code = raw_status[:1].upper()
        if code == "R" and len(parts) >= 3:
            prev_name = parts[1].strip().replace("\\", "/")
            filename = parts[2].strip().replace("\\", "/")
            status = "renamed"
        elif len(parts) >= 2:
            prev_name = ""
            filename = parts[1].strip().replace("\\", "/")
            status = {
                "A": "added",
                "M": "modified",
                "T": "modified",
                "D": "removed",
                "C": "added",
            }.get(code, "modified")
        else:
            continue

        adds, dels = line_counts.get(filename, (0, 0))
        pr_files.append(
            PullRequestFile(
                filename=filename,
                status=status,
                previous_filename=prev_name,
                additions=adds,
                deletions=dels,
            )
        )
    return pr_files


def _safe_extract_tar_bytes(tar_bytes: bytes, dest_dir: Path) -> None:
    """Safely extract git-archive tar bytes into `dest_dir`, blocking traversal and links."""
    dest_resolved = dest_dir.resolve()
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        for member in tf.getmembers():
            if (
                member.issym()
                or member.islnk()
                or member.ischr()
                or member.isblk()
                or member.isfifo()
            ):
                continue
            raw_name = member.name.replace("\\", "/")
            if not raw_name or raw_name.startswith("/"):
                continue
            norm_name = posixpath.normpath(raw_name)
            if norm_name in {".", ".."} or norm_name.startswith("../"):
                continue
            target = (dest_resolved / norm_name).resolve()
            if not target.is_relative_to(dest_resolved):
                continue
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = tf.extractfile(member)
                if extracted is None:
                    continue
                with extracted, target.open("wb") as out:
                    out.write(extracted.read())


def _index_git_ref_in_memory(
    repo_path: Path,
    ref: str,
    *,
    max_files: int,
    parser: ParserRegistry,
) -> GraphStore | None:
    """Archive `ref` into a temporary directory and parse it into an in-memory `GraphStore`."""
    proc = _run_git(repo_path, ["archive", "--format=tar", ref], check=False)
    if proc.returncode != 0 or not proc.stdout:
        return None

    with tempfile.TemporaryDirectory(prefix="rcg_ref_") as tmp_dir:
        ref_dir = Path(tmp_dir)
        try:
            _safe_extract_tar_bytes(proc.stdout, ref_dir)
            parse_res = parser.parse_directory(ref_dir, max_files=max_files)
        except (OSError, ValueError, tarfile.TarError) as exc:
            logger.warning("Skipping git archive parse for ref %s: %s", ref, exc)
            return None

    store = GraphStore(":memory:")
    store.save_graph(RepoMeta(repo_name=repo_path.name, ref=ref), parse_res)
    return store


def _collect_immediate_upstream_edges(
    store: GraphStore,
    changed_symbols: Sequence[SymbolNode],
) -> list[tuple[str, str, str]]:
    """Return `(changed_id, caller_id, edge_kind)` tuples for immediate upstream callers."""
    changed_ids = {s.id for s in changed_symbols}
    if not changed_ids:
        return []

    edges: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for edge in store.get_edges():
        if edge.kind not in {EdgeKind.CALLS, EdgeKind.IMPORTS}:
            continue
        if edge.target_id in changed_ids and edge.source_id not in changed_ids:
            item = (edge.target_id, edge.source_id, edge.kind.value)
            if item not in seen:
                seen.add(item)
                edges.append(item)
    edges.sort()
    return edges


def _compute_base_diff_context(
    *,
    head_store: GraphStore,
    base_store: GraphStore | None,
    result: PrImpactResult,
    max_depth: int,
) -> PrDiffContext:
    """Compute added/modified/deleted symbol lists, deleted caller risks, and cycle delta."""
    immediate_edges = _collect_immediate_upstream_edges(head_store, result.changed_symbols)
    changed_files_by_path = {cf.filename: cf for cf in result.changed_files}

    if base_store is None:
        added: list[SymbolNode] = []
        modified: list[SymbolNode] = []
        for sym in result.changed_symbols:
            cf = changed_files_by_path.get(sym.file_path)
            if cf is not None and cf.status == "added":
                added.append(sym)
            else:
                modified.append(sym)
        return PrDiffContext(
            added_symbols=added,
            modified_symbols=modified,
            deleted_symbols=[],
            deleted_with_callers=[],
            base_circular_imports=None,
            immediate_edges=immediate_edges,
        )

    base_analyzer = GraphAnalyzer(base_store)
    base_circular_imports = base_analyzer.count_circular_imports()

    head_nodes = {n.id: n for n in head_store.get_nodes()}
    base_nodes = {n.id: n for n in base_analyzer.nodes}

    added_syms: list[SymbolNode] = []
    modified_syms: list[SymbolNode] = []
    for sym in result.changed_symbols:
        cf = changed_files_by_path.get(sym.file_path)
        prev_id = ""
        if cf is not None and cf.previous_filename and sym.id.startswith(cf.filename):
            prev_id = cf.previous_filename + sym.id[len(cf.filename) :]
        if sym.id in base_nodes or (prev_id and prev_id in base_nodes):
            modified_syms.append(sym)
        else:
            added_syms.append(sym)

    affected_base_paths = {cf.filename for cf in result.changed_files} | {
        cf.previous_filename for cf in result.changed_files if cf.previous_filename
    }
    renamed_new_ids: set[str] = set()
    for cf in result.changed_files:
        if cf.status == "renamed" and cf.previous_filename:
            for head_id in head_nodes:
                if head_id.startswith(cf.filename):
                    renamed_new_ids.add(cf.previous_filename + head_id[len(cf.filename) :])

    deleted_syms = sorted(
        (
            node
            for node in base_analyzer.nodes
            if node.file_path in affected_base_paths
            and node.id not in head_nodes
            and node.id not in renamed_new_ids
        ),
        key=lambda n: (n.file_path, n.start_line, n.id),
    )

    deleted_ids = {s.id for s in deleted_syms}
    deleted_with_callers: list[DeletedSymbolRisk] = []
    for sym in deleted_syms:
        impact = base_analyzer.get_impact(sym.id, max_depth=max(1, max_depth))
        callers = [
            node
            for node in impact.affected_nodes
            if node.id not in deleted_ids and node.file_path != sym.file_path
        ]
        if callers:
            deleted_with_callers.append(
                DeletedSymbolRisk(symbol=sym, upstream_callers=callers)
            )

    return PrDiffContext(
        added_symbols=added_syms,
        modified_symbols=modified_syms,
        deleted_symbols=deleted_syms,
        deleted_with_callers=deleted_with_callers,
        base_circular_imports=base_circular_imports,
        immediate_edges=immediate_edges,
    )


def analyze_local_pr_impact(
    repo_path: Path,
    *,
    base_ref: str,
    head_ref: str = "HEAD",
    max_depth: int = 3,
    owner: str = "",
    repo: str = "",
    pr_number: int = 0,
    max_files: int = 1500,
) -> LocalPrAnalysis:
    """Analyze PR blast radius locally using git diff and deterministic AST/Tree-sitter graphs."""
    root = _resolve_git_root(repo_path)
    if not root.is_dir():
        raise LocalGitError(f"Repository directory not found: {repo_path}")

    resolved_base = _resolve_commit_sha(root, base_ref)
    if not resolved_base:
        raise LocalGitError(
            f"Base ref {base_ref!r} could not be resolved locally. "
            "Ensure the base commit is fetched (e.g. actions/checkout with fetch-depth: 0)."
        )

    current_head_sha = _resolve_commit_sha(root, "HEAD")
    head_sha = _resolve_commit_sha(root, head_ref) or current_head_sha or "HEAD"
    pr_files = _collect_git_diff_files(root, base_ref=base_ref, head_ref=head_ref)

    parser = ParserRegistry()
    repo_name = repo or root.name
    owner_name = owner or "local"
    pr_info = PullRequestInfo(
        number=pr_number,
        title=f"Diff {base_ref}..{head_ref}",
        html_url=(
            f"https://github.com/{owner_name}/{repo_name}/pull/{pr_number}"
            if owner and repo and pr_number > 0
            else ""
        ),
        state="open",
        head_sha=head_sha,
        head_ref=head_ref,
        base_ref=base_ref,
    )

    head_store: GraphStore | None = None
    base_store: GraphStore | None = None
    try:
        if head_ref not in {"", "HEAD"} and head_sha and head_sha != current_head_sha:
            head_store = _index_git_ref_in_memory(
                root,
                head_sha,
                max_files=max_files,
                parser=parser,
            )
        if head_store is None:
            parse_result = parser.parse_directory(root, max_files=max_files)
            head_store = GraphStore(":memory:")
            head_store.save_graph(
                RepoMeta(
                    repo_name=repo_name,
                    source_url=root.as_posix(),
                    ref=head_ref,
                    commit_sha=head_sha,
                    indexed_at=datetime.now(UTC).isoformat(),
                ),
                parse_result,
            )
        pr_result = analyze_pr_impact(
            head_store,
            owner=owner_name,
            repo=repo_name,
            pr_info=pr_info,
            pr_files=pr_files,
            cached=False,
            max_depth=max_depth,
            snapshot_id="local",
        )
        base_store = _index_git_ref_in_memory(
            root,
            resolved_base,
            max_files=max_files,
            parser=parser,
        )
        diff_context = _compute_base_diff_context(
            head_store=head_store,
            base_store=base_store,
            result=pr_result,
            max_depth=max_depth,
        )
    finally:
        if base_store is not None:
            base_store.close()
        if head_store is not None:
            head_store.close()

    return LocalPrAnalysis(result=pr_result, diff_context=diff_context)


def _render_collapsible_list(
    items: Sequence[str],
    *,
    summary: str,
    threshold: int = DEFAULT_COLLAPSE_THRESHOLD,
) -> list[str]:
    """Render Markdown bullet items, wrapping inside `<details>` when exceeding `threshold`."""
    if not items:
        return []
    bullets = [f"- {item}" for item in items]
    if len(bullets) <= threshold:
        return bullets
    return [
        "<details>",
        f"<summary>{summary} ({len(bullets)})</summary>",
        "",
        *bullets,
        "",
        "</details>",
    ]


def _escape_mermaid_label(text: str) -> str:
    return (
        text.replace('"', "'")
        .replace("\n", " ")
        .replace("\r", " ")
        .replace("[", "(")
        .replace("]", ")")
    )


def _build_mermaid_block(
    result: PrImpactResult,
    *,
    immediate_edges: Sequence[tuple[str, str, str]] | None = None,
    max_nodes: int = DEFAULT_MAX_MERMAID_NODES,
    max_edges: int = DEFAULT_MAX_MERMAID_EDGES,
) -> list[str]:
    """Render a compact Mermaid flowchart mapping changed symbols to immediate callers."""
    changed_by_id = {sym.id: sym for sym in result.changed_symbols}
    blast_by_id = {sym.id: sym for sym in result.blast_radius}

    # Build (changed_id, caller_id, kind) edges capped cleanly.
    raw_edges: list[tuple[str, str, str]] = []
    if immediate_edges:
        raw_edges.extend(immediate_edges)
    elif result.changed_symbols and result.blast_radius:
        depth_1_callers = [
            sym for sym in result.blast_radius if result.depth_map.get(sym.id, 1) <= 1
        ] or list(result.blast_radius)
        anchor = next(
            (s for s in result.changed_symbols if s.kind != NodeKind.FILE),
            result.changed_symbols[0],
        )
        for caller in depth_1_callers[:max_edges]:
            raw_edges.append((anchor.id, caller.id, "impact"))

    # Prefer non-file symbols first so diagrams highlight functions/classes cleanly.
    def _sort_key(item: tuple[str, str, str]) -> tuple[int, str, str]:
        changed_id, caller_id, _kind = item
        changed_sym = changed_by_id.get(changed_id)
        is_file = 1 if (changed_sym and changed_sym.kind == NodeKind.FILE) else 0
        return (is_file, changed_id, caller_id)

    selected_edges: list[tuple[str, str, str]] = []
    selected_changed: list[str] = []
    selected_callers: list[str] = []
    used_nodes: set[str] = set()

    for changed_id, caller_id, kind in sorted(raw_edges, key=_sort_key):
        if len(selected_edges) >= max_edges:
            break
        needed = {changed_id, caller_id} - used_nodes
        if len(used_nodes) + len(needed) > max_nodes:
            continue
        used_nodes.update(needed)
        if changed_id not in selected_changed:
            selected_changed.append(changed_id)
        if caller_id not in selected_callers:
            selected_callers.append(caller_id)
        selected_edges.append((changed_id, caller_id, kind))

    if not selected_edges and result.changed_symbols:
        for sym in result.changed_symbols[:max_nodes]:
            if sym.id not in used_nodes:
                used_nodes.add(sym.id)
                selected_changed.append(sym.id)

    if not selected_changed:
        return []

    ordered_nodes = [
        *selected_changed,
        *[c for c in selected_callers if c not in selected_changed],
    ]
    node_ids: dict[str, str] = {sym_id: f"N{idx}" for idx, sym_id in enumerate(ordered_nodes)}

    def _label(sym_id: str) -> str:
        sym = changed_by_id.get(sym_id) or blast_by_id.get(sym_id)
        if sym is not None and sym.kind != NodeKind.FILE:
            return _escape_mermaid_label(f"{sym.file_path}::{sym.name}")
        return _escape_mermaid_label(sym_id)

    lines: list[str] = [
        "```mermaid",
        "flowchart LR",
        '  subgraph Changed["Changed Symbols"]',
    ]
    for cid in selected_changed:
        lines.append(f'    {node_ids[cid]}["{_label(cid)}"]')
    lines.append("  end")

    caller_only = [c for c in selected_callers if c not in selected_changed]
    if caller_only:
        lines.append('  subgraph Callers["Immediate Upstream Callers"]')
        for caller_id in caller_only:
            lines.append(f'    {node_ids[caller_id]}["{_label(caller_id)}"]')
        lines.append("  end")

    for changed_id, caller_id, kind in selected_edges:
        edge_label = _escape_mermaid_label(kind)
        lines.append(f"  {node_ids[changed_id]} -->|{edge_label}| {node_ids[caller_id]}")

    lines.append("```")
    return lines


def format_pr_impact_markdown(
    result: PrImpactResult,
    *,
    include_mermaid: bool = True,
    repo_full_name: str | None = None,
    pr_number: int | None = None,
    is_private: bool = False,
    diff_context: PrDiffContext | None = None,
    max_mermaid_nodes: int = DEFAULT_MAX_MERMAID_NODES,
    max_mermaid_edges: int = DEFAULT_MAX_MERMAID_EDGES,
    collapse_threshold: int = DEFAULT_COLLAPSE_THRESHOLD,
) -> str:
    """Format a deterministic, privacy-safe GitHub PR Markdown report from `PrImpactResult`."""
    ctx = diff_context
    changed_files_by_path = {cf.filename: cf for cf in result.changed_files}

    if ctx is not None:
        added_count = len(ctx.added_symbols)
        modified_count = len(ctx.modified_symbols)
        deleted_count = len(ctx.deleted_symbols)
        deleted_symbols = ctx.deleted_symbols
        deleted_with_callers = ctx.deleted_with_callers
        base_cycles = ctx.base_circular_imports
        immediate_edges = ctx.immediate_edges
    else:
        added_count = sum(
            1
            for sym in result.changed_symbols
            if (cf := changed_files_by_path.get(sym.file_path)) is not None and cf.status == "added"
        )
        modified_count = len(result.changed_symbols) - added_count
        deleted_count = sum(1 for cf in result.changed_files if cf.status == "removed")
        deleted_symbols = []
        deleted_with_callers = []
        base_cycles = None
        immediate_edges = []

    removed_files = [cf for cf in result.changed_files if cf.status == "removed"]
    blast_files_count = len({n.file_path for n in result.blast_radius})
    cur_cycles = len(result.new_cycles)
    if base_cycles is not None:
        delta = cur_cycles - base_cycles
        delta_str = f" ({delta:+d} vs base)" if delta != 0 else " (±0 vs base)"
        cycles_cell = f"{cur_cycles}{delta_str}"
    else:
        cycles_cell = str(cur_cycles)

    total_changed_display = len(result.changed_symbols) + deleted_count
    lines: list[str] = [
        PR_COMMENT_MARKER,
        "",
        "### RepoCodeGraph — PR Impact Analysis",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        (
            f"| **Changed symbols** | {total_changed_display} "
            f"({added_count} added · {modified_count} modified · {deleted_count} deleted) |"
        ),
        (
            f"| **Upstream blast radius** | {len(result.blast_radius)} symbols "
            f"across {blast_files_count} files |"
        ),
        f"| **Affected tests** | {len(result.affected_tests)} |",
        f"| **Circular imports** | {cycles_cell} |",
        "",
        "#### Deleted & Modified Symbol Risk",
        "",
    ]

    if deleted_with_callers:
        lines.append(
            "> [!WARNING]\n"
            f"> **{len(deleted_with_callers)} deleted symbol(s) still had upstream callers "
            "in the base graph:**"
        )
        risk_items: list[str] = []
        for risk in deleted_with_callers:
            caller_preview = ", ".join(
                f"`{c.file_path}:{c.start_line}` (`{c.name}`)"
                for c in risk.upstream_callers[:4]
            )
            extra = (
                f" (+{len(risk.upstream_callers) - 4} more)"
                if len(risk.upstream_callers) > 4
                else ""
            )
            risk_items.append(
                f"`{risk.symbol.id}` (`{risk.symbol.kind.value}`, L{risk.symbol.start_line}) "
                f"← called by {caller_preview}{extra}"
            )
        lines.extend(
            _render_collapsible_list(
                risk_items,
                summary="View deleted symbols with upstream callers",
                threshold=collapse_threshold,
            )
        )
        lines.append("")
    elif deleted_symbols or removed_files:
        removed_items = [
            f"`{sym.id}` (`{sym.kind.value}`, removed)" for sym in deleted_symbols
        ] or [f"`{cf.filename}` (file removed)" for cf in removed_files]
        lines.append("**Removed files / symbols:**")
        lines.extend(
            _render_collapsible_list(
                removed_items,
                summary="View removed files and symbols",
                threshold=collapse_threshold,
            )
        )
        lines.append("")

    if result.changed_symbols:
        added_ids = {s.id for s in ctx.added_symbols} if ctx is not None else set()
        changed_items: list[str] = []
        for sym in result.changed_symbols:
            if ctx is not None:
                badge = "added" if sym.id in added_ids else "modified"
            else:
                cf = changed_files_by_path.get(sym.file_path)
                badge = cf.status if cf is not None else "modified"
            changed_items.append(
                f"`{sym.id}` (`{sym.kind.value}`, {badge}, "
                f"`{sym.file_path}:{sym.start_line}-{sym.end_line}`)"
            )
        lines.append("**Changed symbols:**")
        lines.extend(
            _render_collapsible_list(
                changed_items,
                summary="View all changed symbols",
                threshold=collapse_threshold,
            )
        )
    elif not removed_files and not deleted_symbols:
        lines.append("_No indexed source symbols matched the files changed in this PR._")

    if result.blast_radius:
        lines.append("")
        lines.append("**Upstream callers in blast radius:**")
        caller_items = [
            f"`{node.id}` (`{node.kind.value}`, hop {result.depth_map.get(node.id, 1)}, "
            f"`{node.file_path}:{node.start_line}`)"
            for node in result.blast_radius
        ]
        lines.extend(
            _render_collapsible_list(
                caller_items,
                summary="View all upstream impacted symbols",
                threshold=collapse_threshold,
            )
        )

    lines.extend(["", "#### Affected Tests", ""])
    if result.affected_tests:
        test_items = [
            f"`{t.file_path}:{t.start_line}` — `{t.name}`"
            for t in result.affected_tests
        ]
        lines.extend(
            _render_collapsible_list(
                test_items,
                summary="View all affected tests",
                threshold=collapse_threshold,
            )
        )
    else:
        lines.append("_No affected test symbols detected in upstream blast radius._")

    if include_mermaid:
        mermaid_lines = _build_mermaid_block(
            result,
            immediate_edges=immediate_edges,
            max_nodes=max_mermaid_nodes,
            max_edges=max_mermaid_edges,
        )
        if mermaid_lines:
            lines.extend(["", "#### Blast Radius Graph", "", *mermaid_lines])

    lines.extend(["", "---"])
    cleaned_repo = (repo_full_name or "").strip().strip("/")
    if not is_private and cleaned_repo and pr_number is not None and pr_number > 0:
        deep_link = f"{REPOCODEGRAPH_WEB_BASE}/{cleaned_repo}/pull/{pr_number}"
        lines.append(
            f"[Explore interactive graph ↗]({deep_link}) · "
            f"Powered by [RepoCodeGraph]({ATTRIBUTION_URL})"
        )
    else:
        lines.append(f"Powered by [RepoCodeGraph]({ATTRIBUTION_URL})")

    return "\n".join(lines) + "\n"


def write_step_summary(
    markdown: str,
    *,
    step_summary_path: Path | str | None = None,
) -> bool:
    """Append the Markdown report to `GITHUB_STEP_SUMMARY` if configured."""
    raw_path = (
        str(step_summary_path)
        if step_summary_path is not None
        else os.environ.get("GITHUB_STEP_SUMMARY", "")
    ).strip()
    if not raw_path:
        return False
    target = Path(raw_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(markdown)
        if not markdown.endswith("\n"):
            fh.write("\n")
    return True


def _validate_api_base(api_base_url: str) -> str:
    cleaned = api_base_url.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme != "https" or not parsed.netloc:
        raise GitHubCommentError(f"Invalid GitHub API base URL: {api_base_url!r}")
    return cleaned


def _github_json_request(
    *,
    method: str,
    url: str,
    token: str,
    payload: dict[str, Any] | None = None,
    urlopen_fn: Callable[..., Any] | None = None,
) -> tuple[int, Any, dict[str, str]]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": GITHUB_API_VERSION,
        "User-Agent": "RepoCodeGraph-PR-Bot",
    }
    data: bytes | None = None
    if payload is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urlopen_fn or urllib.request.urlopen
    with opener(req, timeout=_HTTP_TIMEOUT_SECONDS) as resp:
        status = int(getattr(resp, "status", 200))
        raw_body = resp.read().decode("utf-8") if resp is not None else ""
        resp_headers = {k.lower(): v for k, v in getattr(resp, "headers", {}).items()}
    parsed = json.loads(raw_body) if raw_body.strip() else None
    return status, parsed, resp_headers


def upsert_pr_comment(
    *,
    repo_full_name: str,
    pr_number: int,
    body: str,
    token: str,
    api_base_url: str = DEFAULT_GITHUB_API_BASE,
    step_summary_path: Path | str | None = None,
    urlopen_fn: Callable[..., Any] | None = None,
) -> UpsertCommentResult:
    """Create or update the RepoCodeGraph PR comment idempotently via GitHub REST API."""
    write_step_summary(body, step_summary_path=step_summary_path)

    if pr_number < 1:
        raise ValueError(f"pr_number must be >= 1, got {pr_number}")
    if not token or not token.strip():
        raise GitHubCommentError("GitHub token is required to post or update PR comments.")

    try:
        target = parse_github_target(repo_full_name)
    except GitHubUrlError as exc:
        raise ValueError(f"Invalid repository name {repo_full_name!r}: {exc}") from exc

    base_url = _validate_api_base(api_base_url)
    existing_comment_id: int | None = None

    try:
        for page in range(1, MAX_COMMENT_PAGES + 1):
            list_url = (
                f"{base_url}/repos/{target.owner}/{target.repo}"
                f"/issues/{pr_number}/comments?per_page=100&page={page}"
            )
            _status, comments, resp_headers = _github_json_request(
                method="GET",
                url=list_url,
                token=token,
                urlopen_fn=urlopen_fn,
            )
            if not isinstance(comments, list) or not comments:
                break
            for item in comments:
                if isinstance(item, dict) and PR_COMMENT_MARKER in str(item.get("body", "")):
                    raw_id = item.get("id")
                    if isinstance(raw_id, int):
                        existing_comment_id = raw_id
                        break
            if existing_comment_id is not None:
                break
            link_header = resp_headers.get("link", "")
            if len(comments) < 100 and 'rel="next"' not in link_header:
                break

        if existing_comment_id is not None:
            patch_url = (
                f"{base_url}/repos/{target.owner}/{target.repo}"
                f"/issues/comments/{existing_comment_id}"
            )
            status, updated, _ = _github_json_request(
                method="PATCH",
                url=patch_url,
                token=token,
                payload={"body": body},
                urlopen_fn=urlopen_fn,
            )
            html_url = str(updated.get("html_url", "")) if isinstance(updated, dict) else ""
            return UpsertCommentResult(
                action="updated",
                status_code=status,
                comment_id=existing_comment_id,
                html_url=html_url,
            )

        post_url = (
            f"{base_url}/repos/{target.owner}/{target.repo}"
            f"/issues/{pr_number}/comments"
        )
        status, created, _ = _github_json_request(
            method="POST",
            url=post_url,
            token=token,
            payload={"body": body},
            urlopen_fn=urlopen_fn,
        )
        created_id = created.get("id") if isinstance(created, dict) else None
        html_url = str(created.get("html_url", "")) if isinstance(created, dict) else ""
        return UpsertCommentResult(
            action="created",
            status_code=status,
            comment_id=created_id if isinstance(created_id, int) else None,
            html_url=html_url,
        )
    except urllib.error.HTTPError as exc:
        status_code = exc.code
        exc.close()
        if status_code == 403:
            logger.warning(
                "Skipping PR comment on %s#%d: GitHub API returned HTTP 403 "
                "(read-only token, e.g. forked PR). Step summary was still written if enabled.",
                target.full_name,
                pr_number,
            )
            return UpsertCommentResult(
                action="skipped_forbidden",
                status_code=403,
                message="GitHub API returned 403 Forbidden (likely read-only fork PR token).",
            )
        raise GitHubCommentError(
            f"GitHub API request failed with HTTP {status_code} "
            f"for {target.full_name}#{pr_number}.",
            status_code=status_code,
        ) from exc
    except urllib.error.URLError as exc:
        raise GitHubCommentError(
            f"GitHub API network error for {target.full_name}#{pr_number}: {exc.reason}"
        ) from exc
