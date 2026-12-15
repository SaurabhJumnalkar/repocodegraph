"""Read-only SVG README badge rendering and cache-only repository lookup."""

from __future__ import annotations

import html
import math
import re

from repocodegraph.core.analyzer import GraphAnalyzer
from repocodegraph.core.store import GraphStore
from repocodegraph.github.cache import SnapshotCache

BADGE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
BADGE_LABEL = "RepoCodeGraph"
BADGE_GENERIC_VALUE = "Interactive Code Graph"
BADGE_CTA_VALUE = "Explore Graph"

COLOR_LABEL = "#1e293b"
COLOR_CTA = "#6366f1"
COLOR_HEALTHY = "#10b981"
COLOR_WARNING = "#f59e0b"

BADGE_CACHE_CONTROL = "public, max-age=300, s-maxage=300"

_NARROW_CHARS = frozenset("ilI1|.,:;'! ")
_SEMI_NARROW_CHARS = frozenset("ftjr()[]{}-")
_WIDE_CHARS = frozenset("mwMW@GOQCDR")


def validate_badge_segment(value: str) -> bool:
    """Return True if `value` is a safe GitHub owner or repo path segment."""
    if not value or value in {".", ".."}:
        return False
    return bool(BADGE_SEGMENT_RE.match(value))


def estimate_badge_text_width(text: str, *, padding: int = 16) -> int:
    """Estimate pill width in px for Verdana 11px text so labels never clip."""
    total = 0.0
    for ch in text:
        if ch in _NARROW_CHARS:
            total += 4.0
        elif ch == "·":
            total += 4.5
        elif ch in _SEMI_NARROW_CHARS:
            total += 4.8
        elif ch in _WIDE_CHARS:
            total += 8.8
        elif ch.isupper():
            total += 7.6
        elif ch.isdigit():
            total += 6.8
        else:
            total += 6.4
    return max(44, math.ceil(total) + padding)


def render_badge_svg(
    label: str,
    value: str,
    *,
    label_color: str = COLOR_LABEL,
    value_color: str = COLOR_CTA,
) -> str:
    """Render a flat Shields.io-style SVG badge using pure SVG attributes (no inline CSS)."""
    left_width = estimate_badge_text_width(label)
    right_width = estimate_badge_text_width(value)
    total_width = left_width + right_width
    left_x = f"{left_width / 2:.1f}"
    right_x = f"{left_width + (right_width / 2):.1f}"

    safe_label = html.escape(label, quote=True)
    safe_value = html.escape(value, quote=True)
    safe_label_color = html.escape(label_color, quote=True)
    safe_value_color = html.escape(value_color, quote=True)
    safe_title = html.escape(f"{label}: {value}", quote=True)

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_width}" height="20" '
        f'role="img" aria-label="{safe_title}">'
        f"<title>{safe_title}</title>"
        "<linearGradient id=\"s\" x2=\"0\" y2=\"100%\">"
        '<stop offset="0" stop-color="#bbb" stop-opacity=".1"/>'
        '<stop offset="1" stop-opacity=".1"/>'
        "</linearGradient>"
        f'<clipPath id="r"><rect width="{total_width}" height="20" rx="3" fill="#fff"/></clipPath>'
        '<g clip-path="url(#r)">'
        f'<rect width="{left_width}" height="20" fill="{safe_label_color}"/>'
        f'<rect x="{left_width}" width="{right_width}" height="20" fill="{safe_value_color}"/>'
        f'<rect width="{total_width}" height="20" fill="url(#s)"/>'
        "</g>"
        '<g fill="#fff" text-anchor="middle" '
        'font-family="Verdana,Geneva,DejaVu Sans,sans-serif" '
        'text-rendering="geometricPrecision" font-size="11">'
        f'<text x="{left_x}" y="15" fill="#010101" fill-opacity=".3">{safe_label}</text>'
        f'<text x="{left_x}" y="14" fill="#fff">{safe_label}</text>'
        f'<text x="{right_x}" y="15" fill="#010101" fill-opacity=".3">{safe_value}</text>'
        f'<text x="{right_x}" y="14" fill="#fff">{safe_value}</text>'
        "</g>"
        "</svg>"
    )


def build_repo_badge_svg(
    cache: SnapshotCache,
    owner: str,
    repo: str,
    *,
    style: str | None = None,
) -> str:
    """Build a repository badge strictly from existing `SnapshotCache` entries."""
    if (style or "").strip().lower() == "cta":
        return render_badge_svg(
            BADGE_LABEL,
            BADGE_CTA_VALUE,
            label_color=COLOR_LABEL,
            value_color=COLOR_CTA,
        )

    latest = cache.find_latest_for_repo(owner, repo)
    if latest is None:
        return render_badge_svg(
            BADGE_LABEL,
            BADGE_CTA_VALUE,
            label_color=COLOR_LABEL,
            value_color=COLOR_CTA,
        )

    with cache.acquire_snapshot(latest.snapshot_id) as pinned:
        if pinned is None:
            return render_badge_svg(
                BADGE_LABEL,
                BADGE_CTA_VALUE,
                label_color=COLOR_LABEL,
                value_color=COLOR_CTA,
            )
        with GraphStore(pinned.db_file) as store:
            node_count, _ = store.counts()
            cycles = GraphAnalyzer(store).count_circular_imports()

    value_text = f"{node_count} nodes · {cycles} cycles"
    value_color = COLOR_HEALTHY if cycles == 0 else COLOR_WARNING
    return render_badge_svg(
        BADGE_LABEL,
        value_text,
        label_color=COLOR_LABEL,
        value_color=value_color,
    )
