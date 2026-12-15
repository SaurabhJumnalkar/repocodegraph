"""Offline tests for dynamic SVG README badges and the Copy README badge export UI."""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree

import httpx
from fastapi.testclient import TestClient

from repocodegraph.api.app import create_app
from repocodegraph.api.badges import (
    COLOR_CTA,
    COLOR_HEALTHY,
    COLOR_LABEL,
    COLOR_WARNING,
    render_badge_svg,
)
from repocodegraph.config import Settings
from repocodegraph.core.analyzer import GraphAnalyzer
from repocodegraph.core.models import (
    DependencyEdge,
    EdgeKind,
    NodeKind,
    ParseResult,
    RepoMeta,
    SymbolNode,
)
from repocodegraph.core.registry import ParserRegistry
from repocodegraph.core.store import GraphStore
from repocodegraph.github.cache import SnapshotCache

SAMPLE_REPO = Path(__file__).parent / "fixtures" / "sample_repo"
SVG_NS = {"svg": "http://www.w3.org/2000/svg"}


def _make_badge_app(
    tmp_path: Path,
    *,
    github_client: httpx.Client | None = None,
) -> tuple[TestClient, SnapshotCache]:
    db_path = tmp_path / "badges_test.db"
    cache_dir = tmp_path / "badges_cache"
    settings = Settings(public_mode=True, db_path=db_path, cache_dir=cache_dir)
    application = create_app(
        db_path=db_path,
        settings=settings,
        github_client=github_client,
    )
    return TestClient(application), application.state.snapshot_cache


def _seed_snapshot(
    cache: SnapshotCache,
    tmp_path: Path,
    *,
    owner: str,
    repo: str,
    commit_sha: str,
    result: ParseResult,
) -> tuple[int, int]:
    temp_db = tmp_path / f"{owner}_{repo}_{commit_sha}.db"
    meta = RepoMeta(
        repo_name=f"{owner}/{repo}",
        source_url=f"https://github.com/{owner}/{repo}",
        ref="main",
        commit_sha=commit_sha,
        subdir="",
        indexed_at="2026-01-01T00:00:00+00:00",
    )
    with GraphStore(temp_db) as store:
        store.save_graph(meta, result)
        node_count, _ = store.counts()
        cycles = GraphAnalyzer(store).count_circular_imports()

    cache.store_snapshot(
        owner=owner,
        repo=repo,
        commit_sha=commit_sha,
        subdir="",
        source_db_path=temp_db,
    )
    return node_count, cycles


def test_generic_badge_endpoint(tmp_path: Path) -> None:
    client, _ = _make_badge_app(tmp_path)
    with client:
        for method in ("GET", "HEAD"):
            res = client.request(method, "/badge.svg")
            assert res.status_code == 200
            assert res.headers["content-type"] == "image/svg+xml; charset=utf-8"
            assert res.headers["cache-control"] == "public, max-age=300, s-maxage=300"
            assert res.headers["x-content-type-options"] == "nosniff"
            if method == "GET":
                assert "<svg" in res.text
                assert "style=" not in res.text
                assert "RepoCodeGraph" in res.text
                assert "Interactive Code Graph" in res.text
                assert COLOR_LABEL in res.text
                assert COLOR_CTA in res.text
                root = ElementTree.fromstring(res.text)
                assert root.tag.endswith("svg")


def test_repo_badge_cache_miss_returns_cta_without_network(tmp_path: Path) -> None:
    def _fail_transport(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Badge route must never hit network: {request.url}")

    with httpx.Client(transport=httpx.MockTransport(_fail_transport)) as no_net_client:
        client, _ = _make_badge_app(tmp_path, github_client=no_net_client)
        with client:
            res = client.get("/badge/karpathy/nanoGPT.svg")
            assert res.status_code == 200
            assert res.headers["content-type"] == "image/svg+xml; charset=utf-8"
            assert res.headers["cache-control"] == "public, max-age=300, s-maxage=300"
            assert res.headers["x-content-type-options"] == "nosniff"
            assert "RepoCodeGraph" in res.text
            assert "Explore Graph" in res.text
            assert COLOR_LABEL in res.text
            assert COLOR_CTA in res.text
            assert "style=" not in res.text
            ElementTree.fromstring(res.text)


def test_repo_badge_cache_hit_healthy_cycles_and_cta_override(tmp_path: Path) -> None:
    client, cache = _make_badge_app(tmp_path)

    clean_result = ParseResult(
        nodes=[
            SymbolNode(
                id="a.py",
                kind=NodeKind.FILE,
                name="a.py",
                file_path="a.py",
                start_line=1,
                end_line=3,
            ),
            SymbolNode(
                id="b.py",
                kind=NodeKind.FILE,
                name="b.py",
                file_path="b.py",
                start_line=1,
                end_line=3,
            ),
        ],
        edges=[
            DependencyEdge(
                source_id="a.py",
                target_id="b.py",
                kind=EdgeKind.IMPORTS,
                source_line=1,
                snippet="import b",
            )
        ],
    )
    clean_nodes, clean_cycles = _seed_snapshot(
        cache,
        tmp_path,
        owner="octocat",
        repo="clean-repo",
        commit_sha="1111111",
        result=clean_result,
    )
    assert clean_nodes == 2
    assert clean_cycles == 0

    sample_result = ParserRegistry().parse_directory(SAMPLE_REPO)
    sample_nodes, sample_cycles = _seed_snapshot(
        cache,
        tmp_path,
        owner="acme",
        repo="sample-repo",
        commit_sha="2222222",
        result=sample_result,
    )
    assert sample_nodes > 0
    assert sample_cycles > 0

    with client:
        clean_res = client.get("/badge/octocat/clean-repo.svg")
        assert clean_res.status_code == 200
        assert "2 nodes · 0 cycles" in clean_res.text
        assert COLOR_HEALTHY in clean_res.text
        assert COLOR_WARNING not in clean_res.text
        ElementTree.fromstring(clean_res.text)

        cycle_res = client.get("/badge/acme/sample-repo.svg")
        assert cycle_res.status_code == 200
        assert f"{sample_nodes} nodes · {sample_cycles} cycles" in cycle_res.text
        assert COLOR_WARNING in cycle_res.text
        assert COLOR_HEALTHY not in cycle_res.text
        ElementTree.fromstring(cycle_res.text)

        cta_res = client.get("/badge/acme/sample-repo.svg?style=cta")
        assert cta_res.status_code == 200
        assert "Explore Graph" in cta_res.text
        assert "nodes" not in cta_res.text
        assert COLOR_CTA in cta_res.text
        ElementTree.fromstring(cta_res.text)


def test_repo_badge_rejects_invalid_segments(tmp_path: Path) -> None:
    client, _ = _make_badge_app(tmp_path)
    bad_paths = [
        ("/badge/%2e%2e/repo.svg", ".."),
        ("/badge/octocat/%2e%2e.svg", ".."),
        ("/badge/octocat/..%2fetc.svg", ".."),
        ("/badge/octocat/<script>alert(1)</script>.svg", "<script>"),
        ("/badge/octocat/<script>.svg", "<script>"),
        ("/badge/octocat/bad%20repo.svg", "bad repo"),
        (f"/badge/octocat/{'a' * 101}.svg", "a" * 101),
    ]
    with client:
        for path, raw_marker in bad_paths:
            res = client.get(path)
            assert res.status_code in {400, 404}, path
            assert raw_marker not in res.text


def test_badge_svg_dynamic_sizing_and_escaping() -> None:
    short_svg = render_badge_svg("RepoCodeGraph", "Explore Graph")
    long_svg = render_badge_svg("RepoCodeGraph", "12345 nodes · 99 cycles")
    assert "style=" not in short_svg
    assert "style=" not in long_svg

    short_root = ElementTree.fromstring(short_svg)
    long_root = ElementTree.fromstring(long_svg)
    assert int(long_root.attrib["width"]) > int(short_root.attrib["width"])

    rects = long_root.findall(".//svg:g[@clip-path='url(#r)']/svg:rect", SVG_NS)
    assert len(rects) == 3
    left_w = int(rects[0].attrib["width"])
    right_x = int(rects[1].attrib["x"])
    right_w = int(rects[1].attrib["width"])
    assert right_x == left_w
    assert left_w + right_w == int(long_root.attrib["width"])

    texts = long_root.findall(".//svg:g[@text-anchor='middle']/svg:text", SVG_NS)
    assert len(texts) == 4
    assert float(texts[0].attrib["x"]) == left_w / 2
    assert float(texts[2].attrib["x"]) == left_w + (right_w / 2)

    escaped_svg = render_badge_svg("Repo<Code>", 'a & "b" <script>')
    assert "<script>" not in escaped_svg
    assert "&lt;script&gt;" in escaped_svg
    ElementTree.fromstring(escaped_svg)


def test_frontend_copy_badge_action_and_canonical_route(tmp_path: Path) -> None:
    client, _ = _make_badge_app(tmp_path)
    with client:
        html_res = client.get("/")
        assert html_res.status_code == 200
        html = html_res.text

        expected_btn = (
            '<button id="copy-badge-btn" class="dropdown-item" '
            'type="button" role="menuitem">Copy README badge</button>'
        )
        assert expected_btn in html
        share_idx = html.index('id="copy-share-btn"')
        badge_idx = html.index('id="copy-badge-btn"')
        dropdown_end_idx = html.index("</div>", share_idx)
        assert share_idx < badge_idx < dropdown_end_idx

        js_res = client.get("/static/app.js")
        assert js_res.status_code == 200
        js = js_res.text
        assert "copy-badge-btn" in js
        assert "Copied README badge Markdown!" in js
        assert "https://repocodegraph.com" in js
        assert "/badge/" in js
        assert "Index a public GitHub repo to copy a README badge" in js
        assert "parseUrlSwapLocation" in js

        swap_res = client.get("/octocat/clean-repo")
        assert swap_res.status_code == 200
        assert "text/html" in swap_res.headers["content-type"]
        assert 'id="graph-svg"' in swap_res.text
