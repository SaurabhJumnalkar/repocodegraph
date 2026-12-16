"""Offline unit tests for RepoCodeGraph GitHub Action PR Bot, CLI, and action.yml."""

from __future__ import annotations

import io
import json
import logging
import re
import subprocess
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from repocodegraph.ci.github_action import (
    PR_COMMENT_MARKER,
    DeletedSymbolRisk,
    PrDiffContext,
    analyze_local_pr_impact,
    format_pr_impact_markdown,
    upsert_pr_comment,
)
from repocodegraph.cli import app as cli_app
from repocodegraph.core.models import CycleIssue, NodeKind, RepoMeta, SymbolNode
from repocodegraph.github.pr_impact import PrChangedFile, PrImpactResult, PrMeta

REPO_ROOT = Path(__file__).resolve().parent.parent


def _sym(
    sym_id: str,
    name: str,
    file_path: str,
    *,
    kind: NodeKind = NodeKind.FUNCTION,
    line: int = 10,
    is_test: bool = False,
) -> SymbolNode:
    return SymbolNode(
        id=sym_id,
        kind=kind,
        name=name,
        file_path=file_path,
        start_line=line,
        end_line=line + 5,
        is_test=is_test,
    )


def _sample_pr_result(
    *,
    changed_count: int = 2,
    blast_count: int = 2,
    test_count: int = 1,
    cycles: int = 1,
) -> PrImpactResult:
    changed = [
        _sym(f"pkg/mod.py::fn_{i}", f"fn_{i}", "pkg/mod.py", line=10 + i * 10)
        for i in range(changed_count)
    ]
    blast = [
        _sym(f"pkg/caller_{i}.py::use_{i}", f"use_{i}", f"pkg/caller_{i}.py", line=5 + i)
        for i in range(blast_count)
    ]
    tests = [
        _sym(
            f"tests/test_mod.py::test_fn_{i}",
            f"test_fn_{i}",
            "tests/test_mod.py",
            line=10 + i * 5,
            is_test=True,
        )
        for i in range(test_count)
    ]
    depth_map = {n.id: 1 for n in blast}
    return PrImpactResult(
        snapshot_id="local",
        pr_meta=PrMeta(
            number=42,
            title="Refactor mod",
            html_url="https://github.com/acme/widget/pull/42",
            state="open",
            owner="acme",
            repo="widget",
            head_ref="feat/refactor",
            base_ref="main",
            head_sha="abc1234",
        ),
        repo_meta=RepoMeta(repo_name="widget", ref="feat/refactor", commit_sha="abc1234"),
        node_count=20,
        edge_count=30,
        changed_files=[
            PrChangedFile(
                filename="pkg/mod.py",
                status="modified",
                matched_node_count=changed_count,
            )
        ],
        changed_symbols=changed,
        blast_radius=blast,
        depth_map=depth_map,
        affected_tests=tests,
        new_cycles=[CycleIssue(files=["pkg/a.py", "pkg/b.py"], length=2) for _ in range(cycles)],
    )


class _FakeHttpResponse:
    def __init__(self, status: int, body: Any, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self._raw = json.dumps(body).encode("utf-8") if body is not None else b""
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        return None


def test_format_pr_impact_markdown_structure_collapsing_and_mermaid() -> None:
    result = _sample_pr_result(changed_count=10, blast_count=12, test_count=2, cycles=2)
    deleted_sym = _sym("pkg/old.py::legacy_fn", "legacy_fn", "pkg/old.py", line=3)
    caller_sym = _sym("pkg/api.py::handler", "handler", "pkg/api.py", line=22)
    edges = [
        (result.changed_symbols[0].id, f"pkg/caller_{i}.py::use_{i}", "calls")
        for i in range(12)
    ]
    ctx = PrDiffContext(
        added_symbols=result.changed_symbols[:2],
        modified_symbols=result.changed_symbols[2:],
        deleted_symbols=[deleted_sym],
        deleted_with_callers=[DeletedSymbolRisk(symbol=deleted_sym, upstream_callers=[caller_sym])],
        base_circular_imports=1,
        immediate_edges=edges,
    )

    md = format_pr_impact_markdown(
        result,
        include_mermaid=True,
        repo_full_name="acme/widget",
        pr_number=42,
        is_private=False,
        diff_context=ctx,
    )

    lines = md.splitlines()
    assert lines[0] == PR_COMMENT_MARKER
    assert "### RepoCodeGraph — PR Impact Analysis" in md
    assert "| **Changed symbols** | 11 (2 added · 8 modified · 1 deleted) |" in md
    assert "| **Upstream blast radius** | 12 symbols across 12 files |" in md
    assert "| **Affected tests** | 2 |" in md
    assert "| **Circular imports** | 2 (+1 vs base) |" in md
    assert "deleted symbol(s) still had upstream callers" in md
    assert "`pkg/old.py::legacy_fn`" in md
    assert "`pkg/api.py:22`" in md
    assert "<details>" in md
    assert "<summary>View all changed symbols (10)</summary>" in md
    assert "<summary>View all upstream impacted symbols (12)</summary>" in md
    assert "`tests/test_mod.py:10` — `test_fn_0`" in md
    assert "```mermaid" in md
    assert "flowchart LR" in md

    no_mermaid = format_pr_impact_markdown(
        result,
        include_mermaid=False,
        repo_full_name="acme/widget",
        pr_number=42,
        diff_context=ctx,
    )
    assert "```mermaid" not in no_mermaid


def test_format_pr_impact_markdown_mermaid_caps_nodes_and_edges() -> None:
    result = _sample_pr_result(changed_count=5, blast_count=35, test_count=0, cycles=0)
    edges = [
        (result.changed_symbols[i % 5].id, f"pkg/caller_{i}.py::use_{i}", "calls")
        for i in range(35)
    ]
    ctx = PrDiffContext(
        modified_symbols=result.changed_symbols,
        immediate_edges=edges,
    )
    md = format_pr_impact_markdown(
        result,
        include_mermaid=True,
        diff_context=ctx,
        max_mermaid_nodes=20,
        max_mermaid_edges=25,
    )
    mermaid_section = md.split("```mermaid", 1)[1].split("```", 1)[0]
    edge_lines = [line for line in mermaid_section.splitlines() if "-->" in line]
    node_defs = [line for line in mermaid_section.splitlines() if re.match(r"^\s+N\d+\[", line)]
    assert len(edge_lines) <= 25
    assert len(node_defs) <= 20


def test_format_pr_impact_markdown_privacy_and_deep_link() -> None:
    result = _sample_pr_result()

    public_md = format_pr_impact_markdown(
        result,
        repo_full_name="acme/widget",
        pr_number=42,
        is_private=False,
    )
    expected_deep_link = (
        "[Explore interactive graph ↗](https://repocodegraph.com/acme/widget/pull/42)"
    )
    expected_attr = (
        "Powered by [RepoCodeGraph](https://github.com/SaurabhJumnalkar/repocodegraph)"
    )
    assert expected_deep_link in public_md
    assert expected_attr in public_md

    private_md = format_pr_impact_markdown(
        result,
        repo_full_name="acme/widget",
        pr_number=42,
        is_private=True,
    )
    assert "repocodegraph.com" not in private_md
    assert expected_attr in private_md

    missing_meta_md = format_pr_impact_markdown(result, is_private=False)
    assert "repocodegraph.com" not in missing_meta_md


def test_upsert_pr_comment_creates_on_missing_marker_and_writes_summary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    summary_file = tmp_path / "step_summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))

    calls: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []

    def fake_urlopen(req: urllib.request.Request, timeout: int = 30) -> _FakeHttpResponse:
        _ = timeout
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        headers = {k.lower(): v for k, v in req.header_items()}
        calls.append((req.get_method(), req.full_url, headers, body))
        if req.get_method() == "GET":
            return _FakeHttpResponse(200, [{"id": 10, "body": "unrelated comment"}])
        if req.get_method() == "POST":
            return _FakeHttpResponse(
                201,
                {"id": 555, "html_url": "https://github.com/acme/widget/pull/7#issuecomment-555"},
            )
        raise AssertionError(f"Unexpected HTTP method {req.get_method()}")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    report_md = f"{PR_COMMENT_MARKER}\n\n### RepoCodeGraph — PR Impact Analysis\n"

    res = upsert_pr_comment(
        repo_full_name="acme/widget",
        pr_number=7,
        body=report_md,
        token="ghp_super_secret_token",
    )

    assert res.action == "created"
    assert res.status_code == 201
    assert res.comment_id == 555
    assert len(calls) == 2
    assert calls[0][0] == "GET"
    assert calls[0][1].endswith("/repos/acme/widget/issues/7/comments?per_page=100&page=1")
    assert calls[1][0] == "POST"
    assert calls[1][1].endswith("/repos/acme/widget/issues/7/comments")
    assert calls[1][2]["authorization"] == "Bearer ghp_super_secret_token"
    assert calls[1][2]["accept"] == "application/vnd.github+json"
    assert calls[1][2]["x-github-api-version"] == "2022-11-28"
    assert calls[1][3] == {"body": report_md}
    assert summary_file.read_text(encoding="utf-8") == report_md


def test_upsert_pr_comment_patches_existing_comment_across_pages(tmp_path: Path) -> None:
    summary_file = tmp_path / "summary.md"
    calls: list[tuple[str, str]] = []

    def fake_urlopen(req: urllib.request.Request, timeout: int = 30) -> _FakeHttpResponse:
        _ = timeout
        calls.append((req.get_method(), req.full_url))
        if req.get_method() == "GET" and req.full_url.endswith("&page=1"):
            page1 = [{"id": i, "body": f"comment {i}"} for i in range(1, 101)]
            return _FakeHttpResponse(
                200,
                page1,
                headers={"Link": '<https://api.github.com/...?page=2>; rel="next"'},
            )
        if req.get_method() == "GET" and req.full_url.endswith("&page=2"):
            return _FakeHttpResponse(
                200,
                [{"id": 999, "body": f"{PR_COMMENT_MARKER}\nold body"}],
            )
        if req.get_method() == "PATCH":
            return _FakeHttpResponse(
                200,
                {"id": 999, "html_url": "https://github.com/acme/widget/pull/9#issuecomment-999"},
            )
        raise AssertionError(f"Unexpected request: {req.get_method()} {req.full_url}")

    report_md = f"{PR_COMMENT_MARKER}\nupdated body\n"
    res = upsert_pr_comment(
        repo_full_name="acme/widget",
        pr_number=9,
        body=report_md,
        token="secret-tok",
        step_summary_path=summary_file,
        urlopen_fn=fake_urlopen,
    )

    assert res.action == "updated"
    assert res.comment_id == 999
    assert calls == [
        ("GET", "https://api.github.com/repos/acme/widget/issues/9/comments?per_page=100&page=1"),
        ("GET", "https://api.github.com/repos/acme/widget/issues/9/comments?per_page=100&page=2"),
        ("PATCH", "https://api.github.com/repos/acme/widget/issues/comments/999"),
    ]


def test_upsert_pr_comment_handles_403_gracefully_without_leaking_token(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    summary_file = tmp_path / "summary.md"
    secret = "ghs_do_not_leak_this_token"

    def forbidden_urlopen(req: urllib.request.Request, timeout: int = 30) -> _FakeHttpResponse:
        _ = timeout
        if req.get_method() == "GET":
            return _FakeHttpResponse(200, [])
        raise urllib.error.HTTPError(
            url=req.full_url,
            code=403,
            msg="Forbidden",
            hdrs=Message(),
            fp=io.BytesIO(b'{"message":"Resource not accessible by integration"}'),
        )

    caplog.set_level(logging.WARNING)
    report_md = f"{PR_COMMENT_MARKER}\nfork PR report\n"
    res = upsert_pr_comment(
        repo_full_name="acme/widget",
        pr_number=12,
        body=report_md,
        token=secret,
        step_summary_path=summary_file,
        urlopen_fn=forbidden_urlopen,
    )

    assert res.action == "skipped_forbidden"
    assert res.status_code == 403
    assert summary_file.read_text(encoding="utf-8") == report_md
    assert "403" in caplog.text
    assert secret not in caplog.text
    assert secret not in res.message


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def test_local_git_pr_analysis_and_cli_pr_comment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "sample_git_repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "ci@example.com")
    _git(repo, "config", "user.name", "CI Bot")

    (repo / "core.py").write_text(
        "def compute(x: int) -> int:\n"
        "    return x + 1\n\n"
        "def legacy_helper() -> int:\n"
        "    return 42\n",
        encoding="utf-8",
    )
    (repo / "service.py").write_text(
        "from core import compute, legacy_helper\n\n"
        "def run_service() -> int:\n"
        "    return compute(1) + legacy_helper()\n",
        encoding="utf-8",
    )
    (repo / "test_service.py").write_text(
        "from service import run_service\n\n"
        "def test_run_service() -> None:\n"
        "    assert run_service() == 44\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base commit")
    base_sha = _git(repo, "rev-parse", "HEAD")

    # PR changes: modify compute, remove legacy_helper (still called in service.py), add fast_path
    (repo / "core.py").write_text(
        "def compute(x: int) -> int:\n"
        "    return x + 2\n\n"
        "def fast_path() -> int:\n"
        "    return 99\n",
        encoding="utf-8",
    )
    _git(repo, "add", "core.py")
    _git(repo, "commit", "-m", "pr changes")

    analysis = analyze_local_pr_impact(
        repo,
        base_ref=base_sha,
        head_ref="HEAD",
        max_depth=3,
        owner="acme",
        repo="sample",
        pr_number=5,
    )

    changed_names = {s.name for s in analysis.result.changed_symbols}
    assert "compute" in changed_names
    assert "fast_path" in changed_names
    assert {s.name for s in analysis.diff_context.deleted_symbols} == {"legacy_helper"}
    assert len(analysis.diff_context.deleted_with_callers) == 1
    assert analysis.diff_context.deleted_with_callers[0].symbol.name == "legacy_helper"
    caller_names = {c.name for c in analysis.diff_context.deleted_with_callers[0].upstream_callers}
    assert "run_service" in caller_names
    assert any(t.name == "test_run_service" for t in analysis.result.affected_tests)

    # CLI end-to-end with mocked GitHub API and step summary
    posted: list[str] = []

    def fake_urlopen(req: urllib.request.Request, timeout: int = 30) -> _FakeHttpResponse:
        _ = timeout
        if req.get_method() == "GET":
            return _FakeHttpResponse(200, [])
        if req.get_method() == "POST":
            payload = json.loads(req.data.decode("utf-8"))
            posted.append(payload["body"])
            return _FakeHttpResponse(201, {"id": 88, "html_url": "https://github.com/acme/sample/pull/5#issuecomment-88"})
        raise AssertionError(f"Unexpected method {req.get_method()}")

    summary_file = tmp_path / "cli_summary.md"
    out_file = tmp_path / "pr_report.md"
    secret = "ghp_cli_secret_value"
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("GITHUB_TOKEN", secret)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))

    runner = CliRunner()
    cli_res = runner.invoke(
        cli_app,
        [
            "pr-comment",
            "--repo-path",
            str(repo),
            "--base-ref",
            base_sha,
            "--repo",
            "acme/sample",
            "--pr-number",
            "5",
            "--post-comment",
            "--output",
            str(out_file),
        ],
    )

    assert cli_res.exit_code == 0
    assert secret not in cli_res.output
    report_text = out_file.read_text(encoding="utf-8")
    assert report_text.startswith(PR_COMMENT_MARKER)
    assert "legacy_helper" in report_text
    assert "test_run_service" in report_text
    assert "https://repocodegraph.com/acme/sample/pull/5" in report_text
    assert summary_file.read_text(encoding="utf-8") == report_text
    assert posted == [report_text]

    # Missing base ref remains advisory (exit code 0)
    bad_ref_res = runner.invoke(
        cli_app,
        ["pr-comment", "--repo-path", str(repo), "--base-ref", "nonexistent-sha-000"],
    )
    assert bad_ref_res.exit_code == 0


def test_action_yml_and_dogfood_workflow_structure_and_injection_safety() -> None:
    action_path = REPO_ROOT / "action.yml"
    workflow_path = REPO_ROOT / ".github" / "workflows" / "pr-impact.yml"
    assert action_path.is_file()
    assert workflow_path.is_file()

    action_text = action_path.read_text(encoding="utf-8")
    assert 'name: "RepoCodeGraph PR Impact"' in action_text
    assert 'icon: "git-branch"' in action_text
    assert 'color: "purple"' in action_text
    assert 'using: "composite"' in action_text
    assert "uses: actions/setup-python@v5" in action_text

    for expected_input in (
        "github-token:",
        "base-ref:",
        "max-depth:",
        "include-mermaid:",
        "post-comment:",
        "python-version:",
    ):
        assert expected_input in action_text

    # Verify zero `${{ ... }}` interpolation inside any `run:` block (script-injection defense).
    lines = action_text.splitlines()
    in_run_block = False
    run_indent = 0
    run_script_lines: list[str] = []
    for line in lines:
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        if in_run_block:
            if stripped == "" or indent > run_indent:
                run_script_lines.append(line)
                continue
            in_run_block = False
        if re.match(r"^\s*run:\s*\|?\s*$", line):
            in_run_block = True
            run_indent = indent
        elif re.match(r"^\s*run:\s+\S+", line):
            run_script_lines.append(line)

    assert run_script_lines, "Expected composite steps to contain run: scripts"
    for script_line in run_script_lines:
        assert "${{" not in script_line, f"Untrusted GitHub expression in run block: {script_line}"

    workflow_text = workflow_path.read_text(encoding="utf-8")
    assert "pull_request" in workflow_text
    assert "contents: read" in workflow_text
    assert "pull-requests: write" in workflow_text
    assert "actions/checkout@v4" in workflow_text
    assert "fetch-depth: 0" in workflow_text
    assert "uses: ./" in workflow_text
