"""Offline tests for SEO endpoints, guide pages, QnA/FAQ, and CSP invariants."""

from __future__ import annotations

import json
import re
from pathlib import Path
from xml.etree import ElementTree

from fastapi.testclient import TestClient

from repocodegraph.api.app import DOC_PAGES, GUIDE_PAGES, create_app
from repocodegraph.config import Settings


def _make_client(tmp_path: Path, *, domain: str = "localhost") -> TestClient:
    db_path = tmp_path / "seo_test.db"
    cache_dir = tmp_path / "seo_cache"
    settings = Settings(
        public_mode=True,
        db_path=db_path,
        cache_dir=cache_dir,
        domain=domain,
    )
    app = create_app(db_path=db_path, settings=settings)
    return TestClient(app)


def _extract_json_ld_blocks(html: str) -> list[dict]:
    pattern = re.compile(
        r'<script\s+type="application/ld\+json">\s*(.*?)\s*</script>',
        re.DOTALL,
    )
    return [json.loads(match.group(1)) for match in pattern.finditer(html)]


def test_robots_sitemap_and_llms_txt(tmp_path: Path) -> None:
    client = _make_client(tmp_path, domain="repocodegraph.com")

    robots_res = client.get("/robots.txt")
    assert robots_res.status_code == 200
    assert "text/plain" in robots_res.headers["content-type"]
    assert "Allow: /docs" in robots_res.text
    assert "Allow: /guides" in robots_res.text
    assert "Allow: /faq" in robots_res.text
    assert "Disallow: /api/" in robots_res.text
    assert "Sitemap: https://repocodegraph.com/sitemap.xml" in robots_res.text

    sitemap_res = client.get("/sitemap.xml")
    assert sitemap_res.status_code == 200
    assert "application/xml" in sitemap_res.headers["content-type"]
    root = ElementTree.fromstring(sitemap_res.text)
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locs = {el.text for el in root.findall("sm:url/sm:loc", ns) if el.text}
    assert "https://repocodegraph.com/" in locs
    assert "https://repocodegraph.com/docs" in locs
    for slug in DOC_PAGES:
        assert f"https://repocodegraph.com/docs/{slug}" in locs
    assert "https://repocodegraph.com/guides" in locs
    assert "https://repocodegraph.com/faq" in locs
    for slug in GUIDE_PAGES:
        assert f"https://repocodegraph.com/guides/{slug}" in locs

    llms_res = client.get("/llms.txt")
    assert llms_res.status_code == 200
    assert "RepoCodeGraph" in llms_res.text
    assert "https://repocodegraph.com/docs/repocodegraph-vs-codegraph" in llms_res.text
    assert "https://repocodegraph.com/guides/mcp-server-setup" in llms_res.text
    assert "https://repocodegraph.com/faq" in llms_res.text


def test_localhost_domain_falls_back_to_canonical_domain(tmp_path: Path) -> None:
    client = _make_client(tmp_path, domain="localhost")
    sitemap_res = client.get("/sitemap.xml")
    assert sitemap_res.status_code == 200
    assert "https://repocodegraph.com/guides" in sitemap_res.text

    # Domain with unexpected query/ampersand characters is stripped cleanly to valid XML
    dirty_client = _make_client(tmp_path, domain="example.com/path?foo=bar&baz=1")
    dirty_sitemap = dirty_client.get("/sitemap.xml")
    assert dirty_sitemap.status_code == 200
    ElementTree.fromstring(dirty_sitemap.text)
    assert "https://example.com/guides" in dirty_sitemap.text
    assert "foo=bar" not in dirty_sitemap.text


def test_guides_faq_and_csp_invariants(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    public_pages = (
        "/",
        "/docs",
        *(f"/docs/{slug}" for slug in DOC_PAGES),
        "/guides",
        *(f"/guides/{slug}" for slug in GUIDE_PAGES),
        "/faq",
    )
    for path in public_pages:
        res = client.get(path)
        assert res.status_code == 200, path
        assert "text/html" in res.headers["content-type"]
        csp = res.headers.get("content-security-policy") or ""
        assert "script-src 'self'" in csp
        assert "unsafe-inline" not in csp
        assert "<script>" not in res.text
        assert 'name="robots"' in res.text
        assert 'rel="canonical"' in res.text
        h1_matches = re.findall(r"<h1[^>]*>.*?</h1>", res.text, re.S)
        assert len(h1_matches) == 1, f"Expected exactly 1 <h1> on {path}, got {len(h1_matches)}"
        title_match = re.search(r"<title>(.*?)</title>", res.text, re.S)
        desc_match = re.search(r'<meta name="description" content="(.*?)"', res.text, re.S)
        assert title_match and 35 <= len(title_match.group(1)) <= 65, path
        assert desc_match and 120 <= len(desc_match.group(1)) <= 165, path
        blocks = _extract_json_ld_blocks(res.text)
        assert blocks, f"Missing JSON-LD on {path}"
        if path != "/":
            assert any(b.get("@type") == "BreadcrumbList" for b in blocks), path

    # Verify root workspace exposes structured data and QnA/docs/guides links
    root_html = client.get("/").text
    root_types = {block.get("@type") for block in _extract_json_ld_blocks(root_html)}
    assert {"SoftwareApplication", "FAQPage"}.issubset(root_types)
    assert 'href="/docs"' in root_html
    assert 'href="/guides"' in root_html
    assert 'href="/faq"' in root_html
    assert "Quick Q&amp;A" in root_html

    # Verify FAQPage JSON-LD has valid questions/answers
    faq_html = client.get("/faq").text
    faq_blocks = _extract_json_ld_blocks(faq_html)
    assert faq_blocks[0]["@type"] == "FAQPage"
    assert len(faq_blocks[0]["mainEntity"]) >= 5

    # Unknown doc/guide slugs return 404 instead of falling through to URL-swap
    assert client.get("/docs/non-existent-doc").status_code == 404
    assert client.get("/guides/non-existent-guide").status_code == 404
    assert client.get("/api/docs").status_code == 200

    # Regular GitHub owner/repo URL-swap route still works and carries noindex
    swap_res = client.get("/karpathy/nanoGPT")
    assert swap_res.status_code == 200
    assert 'id="graph-svg"' in swap_res.text
    assert swap_res.headers.get("x-robots-tag") == "noindex, follow"
    assert client.head("/karpathy/nanoGPT").status_code == 200

    # Crawler and documentation routes support HEAD and expose expected Cache-Control
    head_paths = (
        "/",
        "/docs",
        "/guides",
        "/faq",
        "/robots.txt",
        "/sitemap.xml",
        "/llms.txt",
        "/favicon.ico",
    )
    for head_path in head_paths:
        assert client.head(head_path).status_code == 200, head_path
    for cached_html in ("/docs", "/guides", "/faq"):
        assert "max-age=300" in (client.get(cached_html).headers.get("cache-control") or "")

    # Static assets for editorial pages serve cleanly
    assert client.get("/static/pages.css").status_code == 200
    assert client.get("/static/pages.js").status_code == 200
    css_text = client.get("/static/styles.css").text
    assert "@container canvas" in css_text
    assert "rg-pop-in" in css_text

    # Crawler files advertise short public caching
    assert "max-age=300" in (client.get("/robots.txt").headers.get("cache-control") or "")
    assert "max-age=300" in (client.get("/sitemap.xml").headers.get("cache-control") or "")
    assert "max-age=300" in (client.get("/llms.txt").headers.get("cache-control") or "")

    # Web guides and CLI docs include GitHub Action PR Bot & pr-comment documentation
    blast_guide_html = client.get("/guides/blast-radius-analysis").text
    assert "SaurabhJumnalkar/repocodegraph@v0.2.0" in blast_guide_html
    assert "docs/github-action.md" in blast_guide_html
    cli_docs_html = client.get("/docs/cli-and-configuration").text
    assert "pr-comment" in cli_docs_html
