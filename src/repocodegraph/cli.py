"""Typer CLI entry point for RepoCodeGraph."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import httpx
import typer

from repocodegraph import __version__
from repocodegraph.ci.github_action import (
    GitHubCommentError,
    LocalGitError,
    analyze_local_pr_impact,
    format_pr_impact_markdown,
    upsert_pr_comment,
    write_step_summary,
)
from repocodegraph.config import (
    Settings,
    get_settings,
    resolve_cache_dir,
    resolve_db_path_env,
    resolve_local_db_path,
)
from repocodegraph.core.analyzer import GraphAnalyzer
from repocodegraph.core.models import ParseResult, RepoMeta
from repocodegraph.core.registry import ParserRegistry
from repocodegraph.core.store import GraphStore
from repocodegraph.github.cache import SnapshotCache
from repocodegraph.github.fetcher import GitHubFetcher, GitHubFetchError
from repocodegraph.github.url_parser import GitHubUrlError, parse_github_target

app = typer.Typer(
    name="repocodegraph",
    help="Deterministic codebase dependency graph, health X-Ray, and GraphRAG CLI.",
    no_args_is_help=True,
)


@dataclass(frozen=True, slots=True)
class PrewarmItemResult:
    """Outcome for a single repository processed by `prewarm_showcase_cache`."""

    repo: str
    status: str  # "warmed" | "cached" | "failed"
    snapshot_id: str = ""
    node_count: int = 0
    edge_count: int = 0
    error: str = ""


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"repocodegraph {__version__}")
        raise typer.Exit()


def _index_local_directory(
    target: Path,
    db_path: Path,
    settings: Settings,
) -> tuple[RepoMeta, ParseResult, int, int]:
    """Parse a local directory and persist its dependency graph into `db_path`."""
    parser = ParserRegistry()
    result = parser.parse_directory(target, max_files=settings.max_py_files)

    meta = RepoMeta(
        repo_name=target.name,
        source_url=target.as_posix(),
        ref="local",
        commit_sha="",
        subdir="",
        indexed_at=datetime.now(UTC).isoformat(),
    )

    with GraphStore(db_path) as store:
        store.save_graph(meta, result)
        node_count, edge_count = store.counts()
    return meta, result, node_count, edge_count


def prewarm_showcase_cache(
    settings: Settings,
    *,
    repos: Sequence[str] | None = None,
    fetcher: GitHubFetcher | None = None,
    github_client: httpx.Client | None = None,
) -> list[PrewarmItemResult]:
    """Download and index configured showcase repositories into `SnapshotCache`."""
    targets = (
        [r.strip() for r in repos if r.strip()]
        if repos
        else [item.full_name for item in settings.showcase_repos]
    )
    cache = SnapshotCache(
        settings.cache_dir,
        ttl_seconds=settings.cache_ttl_seconds,
        max_bytes=settings.cache_max_bytes,
    )
    active_fetcher = fetcher or GitHubFetcher(settings, client=github_client)
    parser = ParserRegistry()
    outcomes: list[PrewarmItemResult] = []

    for slug in targets:
        try:
            target = parse_github_target(slug)
            resolved_ref, commit_sha, pr_info = active_fetcher.resolve_snapshot_metadata(target)
            hit = cache.get_cached_snapshot(
                owner=target.owner,
                repo=target.repo,
                commit_sha=commit_sha,
                subdir=target.subdir,
            )
            if hit is not None:
                snap, _meta, node_count, edge_count = hit
                outcomes.append(
                    PrewarmItemResult(
                        repo=target.full_name,
                        status="cached",
                        snapshot_id=snap.snapshot_id,
                        node_count=node_count,
                        edge_count=edge_count,
                    )
                )
                continue

            with active_fetcher.checkout_archive(
                target,
                resolved_ref=resolved_ref,
                commit_sha=commit_sha,
                pr_info=pr_info,
            ) as checkout:
                result = parser.parse_directory(
                    checkout.scan_root,
                    max_files=settings.max_py_files,
                )
                with tempfile.TemporaryDirectory(prefix="repocodegraph_prewarm_") as tmp_dir:
                    temp_db = Path(tmp_dir) / "snapshot.db"
                    with GraphStore(temp_db) as store:
                        store.save_graph(checkout.meta, result)
                        node_count, edge_count = store.counts()
                    stored = cache.store_snapshot(
                        owner=target.owner,
                        repo=target.repo,
                        commit_sha=commit_sha,
                        subdir=target.subdir,
                        source_db_path=temp_db,
                    )
                outcomes.append(
                    PrewarmItemResult(
                        repo=target.full_name,
                        status="warmed",
                        snapshot_id=stored.snapshot_id if stored is not None else "",
                        node_count=node_count,
                        edge_count=edge_count,
                    )
                )
        except (GitHubUrlError, GitHubFetchError, OSError, RuntimeError) as exc:
            outcomes.append(
                PrewarmItemResult(
                    repo=slug,
                    status="failed",
                    error=str(exc),
                )
            )

    return outcomes


@app.callback()
def _root_callback(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_version_callback,
            is_eager=True,
            help="Show the RepoCodeGraph version and exit.",
        ),
    ] = False,
) -> None:
    """RepoCodeGraph CLI root."""
    _ = version


def main() -> None:
    """Console script entry point for `repocodegraph`."""
    app()


@app.command("index")
def index_repo(
    path: Annotated[
        Path,
        typer.Argument(help="Local repository directory to parse and index."),
    ],
    db: Annotated[
        Path | None,
        typer.Option("--db", "-d", help="SQLite database output path."),
    ] = None,
) -> None:
    """Parse a local repository (Python, JS/TS, Java) and persist its graph to SQLite."""
    settings = get_settings()
    target = path.resolve()
    if not target.is_dir():
        typer.secho(f"Error: directory not found: {path}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    db_path = resolve_local_db_path(db_override=db, target_path=target)
    meta, result, node_count, edge_count = _index_local_directory(target, db_path, settings)

    typer.echo(
        f"Indexed '{meta.repo_name}' -> {db_path} "
        f"({node_count} nodes, {edge_count} edges, {len(result.errors)} errors)"
    )
    if result.errors:
        for err in result.errors:
            typer.secho(f"  Warning [{err.file_path}]: {err.error}", fg=typer.colors.YELLOW)


@app.command("analyze")
def analyze_repo(
    db: Annotated[
        Path | None,
        typer.Option("--db", "-d", help="SQLite database path to analyze."),
    ] = None,
    complexity_threshold: Annotated[
        int,
        typer.Option("--complexity-threshold", "-c", help="Minimum cyclomatic complexity to flag."),
    ] = 10,
) -> None:
    """Run Codebase Health X-Ray analysis on an indexed RepoCodeGraph database."""
    db_path = resolve_local_db_path(db_override=db, target_path=Path.cwd())
    env_db = resolve_db_path_env()
    if not db_path.exists() and db is None and not env_db:
        fallback = get_settings().db_path
        if fallback.exists():
            db_path = fallback
    if not db_path.exists():
        typer.secho(
            f"Error: database not found: {db_path}. Run 'repocodegraph index <path>' first.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    with GraphStore(db_path) as store:
        meta = store.get_meta()
        report = GraphAnalyzer(store).analyze_health(
            complexity_threshold=complexity_threshold
        )

    s = report.summary
    typer.echo(
        f"Health X-Ray for '{meta.repo_name or db_path}' "
        f"({s.total_nodes} nodes, {s.total_edges} edges)"
    )
    typer.echo(
        f"  Circular Imports: {s.circular_imports} | "
        f"Hub Files: {s.hub_files} | "
        f"High Complexity (>={complexity_threshold}): {s.high_complexity} | "
        f"Dead Code: {s.dead_code}"
    )

    if report.cycles:
        typer.echo("\nCircular Imports:")
        for cycle in report.cycles:
            chain = " -> ".join([*cycle.files, cycle.files[0]])
            typer.echo(f"  - [{cycle.length}] {chain}")

    if report.hub_files:
        typer.echo("\nHub Files:")
        for hub in report.hub_files:
            typer.echo(
                f"  - {hub.file_path} (fan-in={hub.fan_in}, symbols={hub.symbol_count})"
            )

    if report.high_complexity:
        typer.echo(f"\nHigh Complexity (>={complexity_threshold}):")
        for fn in report.high_complexity:
            typer.echo(f"  - {fn.id} (complexity={fn.complexity}, L{fn.start_line}-{fn.end_line})")

    if report.dead_code:
        typer.echo("\nDead Code Candidates:")
        for sym in report.dead_code:
            typer.echo(f"  - {sym.id} ({sym.kind.value}, L{sym.start_line})")


@app.command("serve")
def serve_web(
    path: Annotated[
        Path | None,
        typer.Argument(
            help="Optional local repository directory to index and serve immediately.",
        ),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", "-d", help="SQLite database path to serve."),
    ] = None,
    host: Annotated[
        str,
        typer.Option("--host", "-h", help="Bind host for the web server."),
    ] = "127.0.0.1",
    port: Annotated[
        int,
        typer.Option("--port", "-p", help="Bind port for the web server."),
    ] = 8000,
) -> None:
    """Start the RepoCodeGraph FastAPI server and interactive web UI."""
    import uvicorn

    from repocodegraph.api.app import create_app

    base_settings = get_settings()
    resolved_cache = resolve_cache_dir()
    target_dir: Path | None = None

    if path is not None:
        target_dir = path.resolve()
        if not target_dir.is_dir():
            typer.secho(f"Error: directory not found: {path}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)

    db_path = resolve_local_db_path(db_override=db, target_path=target_dir)
    settings = replace(base_settings, db_path=db_path, cache_dir=resolved_cache)

    if target_dir is not None:
        meta, _result, node_count, edge_count = _index_local_directory(
            target_dir, db_path, settings
        )
        typer.echo(
            f"Indexed '{meta.repo_name}' -> {db_path} ({node_count} nodes, {edge_count} edges)"
        )

    web_app = create_app(db_path=db_path, settings=settings)
    typer.echo(f"Serving RepoCodeGraph at http://{host}:{port} (db: {db_path})")
    uvicorn.run(web_app, host=host, port=port, log_level="info")


@app.command("prewarm")
def prewarm_command(
    cache_dir: Annotated[
        Path | None,
        typer.Option("--cache-dir", help="SnapshotCache directory to populate."),
    ] = None,
    repo: Annotated[
        list[str] | None,
        typer.Option("--repo", "-r", help="Override showcase repo (owner/repo); repeatable."),
    ] = None,
) -> None:
    """Pre-populate SnapshotCache with configured showcase repositories."""
    base_settings = get_settings()
    resolved_cache = resolve_cache_dir(cache_override=cache_dir)
    settings = replace(base_settings, cache_dir=resolved_cache)

    outcomes = prewarm_showcase_cache(settings, repos=repo)
    failures = 0
    for item in outcomes:
        if item.status == "failed":
            failures += 1
            typer.secho(f"  [FAILED] {item.repo}: {item.error}", fg=typer.colors.RED, err=True)
        else:
            typer.echo(
                f"  [{item.status.upper()}] {item.repo} "
                f"(snapshot={item.snapshot_id}, {item.node_count} nodes, {item.edge_count} edges)"
            )
    if failures:
        raise typer.Exit(code=1)


@app.command("mcp")
def mcp_command(
    path: Annotated[
        Path,
        typer.Argument(help="Local repository directory to expose over MCP stdio."),
    ] = Path("."),
    db: Annotated[
        Path | None,
        typer.Option("--db", "-d", help="SQLite database path override."),
    ] = None,
    reindex: Annotated[
        bool,
        typer.Option("--reindex", help="Force fresh parse before starting the MCP loop."),
    ] = False,
) -> None:
    """Start the lightweight zero-dependency MCP stdio server for AI coding agents."""
    from repocodegraph.mcp.server import configure_stdio_logging, run_stdio_server

    configure_stdio_logging()
    target_dir = path.resolve()
    if not target_dir.is_dir():
        typer.secho(f"Error: directory not found: {path}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    settings = get_settings()
    db_path = resolve_local_db_path(db_override=db, target_path=target_dir)

    if reindex or not db_path.exists():
        _index_local_directory(target_dir, db_path, settings)

    def _reindex() -> dict[str, object]:
        meta, result, node_count, edge_count = _index_local_directory(
            target_dir, db_path, settings
        )
        return {
            "status": "ok",
            "repo_name": meta.repo_name,
            "node_count": node_count,
            "edge_count": edge_count,
            "error_count": len(result.errors),
        }

    run_stdio_server(db_path=db_path, reindex_fn=_reindex)


def _auto_detect_base_ref(repo_path: Path) -> str:
    """Resolve a sensible default git base ref when `--base-ref` is omitted."""
    import subprocess

    for candidate in ("origin/main", "origin/master", "main", "master", "HEAD~1"):
        proc = subprocess.run(
            ["git", "-C", str(repo_path), "rev-parse", "--verify", f"{candidate}^{{commit}}"],
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0:
            return candidate
    return "HEAD~1"


@app.command("pr-comment")
def pr_comment_command(
    repo_path: Annotated[
        Path,
        typer.Option("--repo-path", help="Local git repository checkout path."),
    ] = Path("."),
    base_ref: Annotated[
        str | None,
        typer.Option("--base-ref", help="Base git ref or commit SHA for PR diff comparison."),
    ] = None,
    head_ref: Annotated[
        str,
        typer.Option("--head-ref", help="Head git ref or commit SHA (default HEAD)."),
    ] = "HEAD",
    max_depth: Annotated[
        int,
        typer.Option("--max-depth", help="Maximum upstream blast-radius traversal depth."),
    ] = 3,
    include_mermaid: Annotated[
        bool,
        typer.Option(
            "--include-mermaid/--no-mermaid",
            help="Include a compact Mermaid blast-radius subgraph.",
        ),
    ] = True,
    repo: Annotated[
        str | None,
        typer.Option("--repo", help="GitHub repository slug (owner/name)."),
    ] = None,
    pr_number: Annotated[
        int | None,
        typer.Option("--pr-number", help="GitHub Pull Request number."),
    ] = None,
    private: Annotated[
        bool,
        typer.Option(
            "--private",
            help="Mark repository as private (omits repocodegraph.com deep links).",
        ),
    ] = False,
    post_comment: Annotated[
        bool,
        typer.Option(
            "--post-comment",
            help="Post or update the PR comment via GitHub REST API using GITHUB_TOKEN.",
        ),
    ] = False,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Optional file path to write the Markdown report."),
    ] = None,
) -> None:
    """Generate deterministic PR impact Markdown locally and optionally upsert a PR comment."""
    settings = get_settings()
    target_dir = repo_path.resolve()
    if not target_dir.is_dir():
        typer.secho(
            f"Warning: repository directory not found: {repo_path}",
            fg=typer.colors.YELLOW,
            err=True,
        )
        return

    resolved_repo = (
        repo or os.getenv("RCG_REPO") or os.getenv("GITHUB_REPOSITORY") or ""
    ).strip()
    resolved_pr = pr_number
    if resolved_pr is None:
        raw_pr = os.getenv("RCG_PR_NUMBER", "").strip()
        if raw_pr.isdigit():
            resolved_pr = int(raw_pr)

    is_private = private or (
        os.getenv("RCG_IS_PRIVATE", "").strip().lower() in {"1", "true", "yes"}
    )

    resolved_base = (base_ref or os.getenv("RCG_BASE_REF") or "").strip()
    if not resolved_base:
        resolved_base = _auto_detect_base_ref(target_dir)

    owner = ""
    repo_name = ""
    if "/" in resolved_repo:
        owner, repo_name = resolved_repo.split("/", 1)

    try:
        analysis = analyze_local_pr_impact(
            target_dir,
            base_ref=resolved_base,
            head_ref=head_ref,
            max_depth=max(1, max_depth),
            owner=owner,
            repo=repo_name,
            pr_number=resolved_pr or 0,
            max_files=settings.max_py_files,
        )
    except (LocalGitError, ValueError, OSError) as exc:
        typer.secho(f"Warning: PR impact analysis skipped: {exc}", fg=typer.colors.YELLOW, err=True)
        return

    markdown = format_pr_impact_markdown(
        analysis.result,
        include_mermaid=include_mermaid,
        repo_full_name=resolved_repo or None,
        pr_number=resolved_pr,
        is_private=is_private,
        diff_context=analysis.diff_context,
    )

    write_step_summary(markdown)

    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(markdown, encoding="utf-8")
        typer.echo(f"Wrote PR impact report to {output}")
    else:
        typer.echo(markdown, nl=False)

    if not post_comment:
        return

    token = (os.getenv("GITHUB_TOKEN") or os.getenv("REPOCODEGRAPH_GITHUB_TOKEN") or "").strip()
    if not token:
        typer.secho(
            "Warning: --post-comment set, but GITHUB_TOKEN is not set. Skipping PR comment.",
            fg=typer.colors.YELLOW,
            err=True,
        )
        return
    if not resolved_repo or not resolved_pr or resolved_pr < 1:
        typer.secho(
            "Warning: --post-comment requires --repo (owner/name) and --pr-number >= 1. "
            "Skipping PR comment.",
            fg=typer.colors.YELLOW,
            err=True,
        )
        return

    try:
        res = upsert_pr_comment(
            repo_full_name=resolved_repo,
            pr_number=resolved_pr,
            body=markdown,
            token=token,
            step_summary_path="",
        )
    except (GitHubCommentError, ValueError) as exc:
        typer.secho(
            f"Warning: failed to post PR comment: {exc}",
            fg=typer.colors.YELLOW,
            err=True,
        )
        return

    if res.action == "skipped_forbidden":
        typer.secho(f"Warning: {res.message}", fg=typer.colors.YELLOW, err=True)
    else:
        typer.echo(
            f"PR comment {res.action} on {resolved_repo}#{resolved_pr} "
            f"(comment_id={res.comment_id})",
            err=True,
        )


if __name__ == "__main__":
    main()
