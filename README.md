<div align="center">

# RepoCodeGraph

**Deterministic Multi-Language Codebase Graph, Blast Radius, Grounded GraphRAG & MCP Intelligence**

[![PyPI version](https://img.shields.io/pypi/v/repocodegraph?color=3776AB&logo=pypi&logoColor=white)](https://pypi.org/project/repocodegraph/)
[![RepoCodeGraph](https://repocodegraph.com/badge/SaurabhJumnalkar/repocodegraph.svg)](https://repocodegraph.com/SaurabhJumnalkar/repocodegraph)
[![CI](https://github.com/SaurabhJumnalkar/repocodegraph/actions/workflows/ci.yml/badge.svg)](https://github.com/SaurabhJumnalkar/repocodegraph/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Languages](https://img.shields.io/badge/Languages-Python%20%7C%20JS%2FTS%20%7C%20Java%20%7C%20Go%20%7C%20Rust-0D9488)](#core-capabilities)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)](src/repocodegraph/api/app.py)
[![Tree-sitter](https://img.shields.io/badge/Tree--sitter-Multi--Language-4F46E5)](src/repocodegraph/core/registry.py)
[![SQLite WAL](https://img.shields.io/badge/SQLite-WAL%20Mode-003B57?logo=sqlite&logoColor=white)](src/repocodegraph/core/store.py)
[![D3.js](https://img.shields.io/badge/D3.js-v7%20Canvas-F9A03C?logo=d3dotjs&logoColor=white)](src/repocodegraph/api/static/app.js)
[![MCP Ready](https://img.shields.io/badge/MCP-stdio%20%2B%20HTTP-10B981)](docs/MCP.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B)](pyproject.toml)

<p>
  <a href="https://repocodegraph.com"><strong>Live Web App</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="https://repocodegraph.com/mcp"><strong>Remote MCP Demo</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="#local-cli"><strong>Local CLI</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="docs/MCP.md"><strong>Agent Setup</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="docs/ARCHITECTURE.md"><strong>Architecture</strong></a>
</p>

<img src="https://raw.githubusercontent.com/SaurabhJumnalkar/repocodegraph/master/src/repocodegraph/api/static/og-image.png" alt="RepoCodeGraph interactive codebase dependency graph preview" width="840" />

</div>

---

**RepoCodeGraph** turns Python, JavaScript/TypeScript, Java, Go, and Rust repositories into a fast, proof-backed dependency graph for both **humans** and **AI coding agents**—with **$0 LLM cost** for all static analysis, blast radius, PR impact, and exports.

> **Live Demo:**
> - **Web UI:** [repocodegraph.com](https://repocodegraph.com) — paste any public GitHub URL (`owner/repo`, `/tree/<branch>/<subdir>`, or `/pull/<id>`) or explore prewarmed showcase repos.
> - **Remote MCP Demo:** `https://repocodegraph.com/mcp` — read-only Streamable HTTP demo scoped to the 3 prewarmed showcase repositories (`karpathy/nanoGPT`, `expressjs/express`, `auth0/java-jwt`). For your own or private repositories, run [`repocodegraph mcp .`](#local-cli) locally.

---

## Why RepoCodeGraph?

| Capability | RepoCodeGraph (AST / Tree-sitter + GraphRAG + MCP) | LLM Diagram Generators | Local-Only CLI / IDE Graphs |
| --- | --- | --- | --- |
| **Symbol & Call Accuracy** | Deterministic AST & Tree-sitter with exact `file:line` source proofs | Hallucinates edges & invents non-existent symbols | Deterministic, but often single-language |
| **Blast Radius & Affected Tests** | Transitive upstream callers + mapped test suites for symbols & GitHub PRs | Manual prompting; misses indirect callers | Limited or IDE-locked |
| **Exports & PR Reports** | High-DPI 2x PNG, SVG, Mermaid (`.mmd`), Share Link, **PR & Impact Markdown** | Raw Mermaid text only | Static screenshots or proprietary formats |
| **Deployment & Access** | Zero-signup public web demo + single-process offline CLI (`SQLite` + `NetworkX`) | Paid API keys required for every diagram | Heavy desktop IDE or DB setup (Neo4j/Docker) |
| **AI Agent Integration** | Built-in zero-dependency MCP server (`stdio` for local repos + HTTP demo) | None | Usually absent or requires paid plugins |

---

## Core Capabilities

- **5-Language Deterministic Parsing:**
  - **Python** (`ast`): modules, classes, functions, decorators, relative imports, call sites, cyclomatic complexity.
  - **JavaScript / TypeScript** (`tree-sitter`): `.js`, `.jsx`, `.mjs`, `.cjs`, `.ts`, `.tsx`, `tsconfig.json` / `jsconfig.json` path aliases, `package.json` entrypoints, JSDoc normalization.
  - **Java** (`tree-sitter`): packages, classes, interfaces, enums, records, overloaded method signatures, heritage (`extends`/`implements`), JUnit test annotations.
  - **Go** (`tree-sitter`): `go.mod` module resolution, structs/interfaces, pointer (`*T`) & value (`T`) receiver methods, grouped imports, `*_test.go` & `Test*`/`Benchmark*`/`Example*` detection.
  - **Rust** (`tree-sitter`): `Cargo.toml` crate resolution, structs/enums/traits, `impl Trait for Struct`, `mod`/`use crate::`/`super::`/`self::`, `?` complexity, `#[test]`/`#[cfg(test)]`/`tests/*.rs` detection.
- **Interactive D3 Graph Canvas:** Smooth force layout with **Large-Graph Auto-Guard** (auto-enables *Hide tests* above 250 nodes and *Architecture View* above 350 nodes), **Selective Focus Reveal** (`pinnedNodeIds`), folder clustering, click-an-edge `file:line` source proof popovers, and Light/Dark themes.
- **Change-Impact & Health X-Ray:** Upstream **Blast Radius**, **Affected Tests**, shortest directed **Trace Path (`A -> B`)**, **GitHub PR Impact Analysis** (`/pull/<id>`), and **Health X-Ray** (circular imports, hub files, cyclomatic complexity hotspots, framework-aware dead-code candidates).
- **GitHub Action PR Impact Bot:** Self-updating PR comments with AST blast radius, deleted-symbol caller warnings, affected tests, and compact Mermaid diagrams—100% local in your runner (`$0` LLM cost). See [docs/github-action.md](docs/github-action.md).
- **Branded PNG Share Cards & Exports:** Download branded **1200×630 PNG Share Cards**, **SVG**, **Mermaid (`.mmd`)**, **Share Links**, or one-click **PR Impact Markdown** and **Blast Radius Markdown** reports.
- **Dynamic README Badges:** Embed live SVG architecture badges (`/badge/{owner}/{repo}.svg`) displaying indexed node counts and circular-import health directly in repository READMEs.
- **Grounded GraphRAG (BYOK):** Ask architecture questions over bounded *k*-hop subgraphs with deterministic symbol & `file:line` citation verification using Gemini, Groq, OpenRouter, OpenAI, or local Ollama. See [docs/GRAPHRAG.md](docs/GRAPHRAG.md).
- **Zero-Dependency MCP Server:** Built-in JSON-RPC 2.0 server (`2025-03-26` / `2024-11-05`) exposing `repo_overview`, `search_symbols`, `symbol_context`, `blast_radius`, `trace_path`, `health_xray`, and local-only `reindex_repo`. See [docs/MCP.md](docs/MCP.md).

---

## System Architecture

```mermaid
flowchart LR
    Repo["Local Repo or Public GitHub URL"] --> Registry["ParserRegistry (Python AST + Tree-sitter JS/TS, Java, Go, Rust)"]
    Registry --> Store["SQLite GraphStore (WAL Mode)"]
    Store --> Cache["SnapshotCache (Commit-SHA, Reader Leases, Seed Hydration)"]
    Store --> Analyzer["NetworkX GraphAnalyzer + SubgraphExtractor"]
    Cache --> API["FastAPI App (GZipMiddleware + Sliding-Window Rate Limiter)"]
    Analyzer --> API
    API --> UI["D3.js Canvas + Exports (2x PNG / SVG / .mmd / Markdown)"]
    API --> RAG["Grounded GraphRAG (BYOK HTTPS / Local Ollama + Citation Verifier)"]
    API --> HTTPMCP["Remote MCP Demo (POST /mcp)"]
    Store --> STDIOMCP["Local MCP Server (repocodegraph mcp .)"]
```

---

## Local CLI

Run RepoCodeGraph locally on private or large repositories with zero external databases or Node build steps. SQLite indexes are stored cleanly inside your OS user-cache directory (`%LOCALAPPDATA%\repocodegraph` on Windows, `~/Library/Caches/repocodegraph` on macOS, `~/.cache/repocodegraph` on Linux)—never cluttering the target repository with `.db` files.

### Install

```bash
# PyPI / pip
pip install repocodegraph

# Or isolated CLI install with pipx / uv
pipx install repocodegraph

# Or editable local development install
pip install -e ".[dev]"
```

### Commands

You can invoke the CLI as `repocodegraph` or via the short alias `rcg`:

```bash
# Index a repository and open the interactive web UI (http://127.0.0.1:8000)
repocodegraph serve /path/to/your/repo
rcg serve .

# Start the zero-dependency MCP stdio server for AI coding agents (defaults to '.')
repocodegraph mcp .
rcg mcp /path/to/your/repo --reindex

# Index only, or run Codebase Health X-Ray in the terminal
repocodegraph index /path/to/your/repo
rcg analyze

# Prewarm showcase repository snapshots into SnapshotCache
repocodegraph prewarm

# Print installed version
repocodegraph --version
rcg --version
```

> **Windows Smart App Control note:** If Windows Application Control blocks pip-generated `.exe` shims (`repocodegraph.exe`), invoke the Python module directly instead—every command and flag is identical:
>
> ```powershell
> python -m repocodegraph serve .
> python -m repocodegraph mcp .
> python -m repocodegraph --version
> ```

---

## GitHub Action (Automated PR Impact)

Get deterministic AST blast-radius reports, affected tests, deleted-symbol caller warnings, and a compact Mermaid graph on every Pull Request—**100% local in your runner** (zero source code ever leaves GitHub, read-only `contents: read`, advisory & non-blocking):

```yaml
name: PR Impact
on: [pull_request]
permissions:
  contents: read
  pull-requests: write
jobs:
  pr-impact:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: SaurabhJumnalkar/repocodegraph@v0.2.0
```

See [docs/github-action.md](docs/github-action.md) for all action inputs, private-repo & fork-PR privacy guarantees, local `rcg pr-comment` CLI previews, and troubleshooting.

---

## Quick MCP Setup

Connect **Claude Code**, **Cursor**, or **Gemini CLI** to your local repository via `stdio` (replace `"command": "repocodegraph"` with `"command": "python", "args": ["-m", "repocodegraph", "mcp", "."]` on Windows if needed):

```json
{
  "mcpServers": {
    "repocodegraph": {
      "command": "repocodegraph",
      "args": ["mcp", "."]
    }
  }
}
```

See [docs/MCP.md](docs/MCP.md) for client-specific Claude Code, Cursor, and Gemini CLI configurations—both local `stdio` and the remote showcase HTTP demo (`https://repocodegraph.com/mcp`)—plus the full tool reference.

---

## Configuration Reference

All `REPOCODEGRAPH_*` variables transparently fall back to legacy `REPOGRAPH_*` names when unset.

| Variable | Default | Purpose |
| --- | --- | --- |
| `REPOCODEGRAPH_PUBLIC_MODE` | `false` | Enable public GitHub-only demo mode (blocks local filesystem indexing) |
| `REPOCODEGRAPH_DB_PATH` | `.repocodegraph.db` (CLI: OS user cache) | Override SQLite database path |
| `REPOCODEGRAPH_CACHE_DIR` | `.repocodegraph_cache` (CLI: OS user cache) | Override `SnapshotCache` directory |
| `REPOCODEGRAPH_SEED_CACHE_DIR` | `""` | Prewarmed seed cache directory hydrated into an empty `REPOCODEGRAPH_CACHE_DIR` |
| `REPOCODEGRAPH_DOMAIN` | `localhost` | Domain served by Caddy for automatic TLS |
| `REPOCODEGRAPH_CACHE_TTL_SECONDS` | `86400` | Snapshot cache TTL in seconds (24 hours) |
| `REPOCODEGRAPH_CACHE_MAX_BYTES` | `524288000` | Maximum `SnapshotCache` disk quota (500 MB) |
| `REPOCODEGRAPH_MAX_DOWNLOAD_BYTES` | `26214400` | Maximum GitHub zipball download size (25 MB) |
| `REPOCODEGRAPH_MAX_DECOMPRESSED_BYTES` | `104857600` | Maximum extracted archive size (100 MB) |
| `REPOCODEGRAPH_MAX_FILES` | `1500` | Maximum supported source files per repository (`REPOCODEGRAPH_MAX_PY_FILES` alias) |
| `REPOCODEGRAPH_PARSE_TIMEOUT_SECONDS` | `20` | Per-repository parse timeout in seconds |
| `REPOCODEGRAPH_GITHUB_TOKEN` | `""` | Optional GitHub token (also checks `GITHUB_TOKEN`) for higher API rate limits |
| `REPOCODEGRAPH_RATE_LIMIT_ENABLED` | Auto (`REPOCODEGRAPH_PUBLIC_MODE`) | Explicitly enable or disable per-IP rate limiting |
| `REPOCODEGRAPH_RATE_LIMIT_WINDOW_SECONDS` | `600` | Sliding window duration for `/api/index` and `/api/ask` (10 minutes) |
| `REPOCODEGRAPH_RATE_LIMIT_INDEX_PER_10M` | `6` | Uncached GitHub index requests allowed per IP per window |
| `REPOCODEGRAPH_RATE_LIMIT_ASK_PER_10M` | `30` | GraphRAG `/api/ask` requests allowed per IP per window |
| `REPOCODEGRAPH_TRUST_PROXY` | `false` | Honor `X-Real-IP` / `X-Forwarded-For` behind reverse proxies |
| `REPOCODEGRAPH_ENABLE_REMOTE_MCP` | `true` | Kill-switch for `GET /mcp` and `POST /mcp` (`false` returns HTTP `503`) |
| `REPOCODEGRAPH_MCP_RATE_LIMIT_PER_MIN` | `20` | Dedicated per-IP requests per minute limit for `POST /mcp` |
| `REPOCODEGRAPH_SHOWCASE_REPOS` | `karpathy/nanoGPT,expressjs/express,auth0/java-jwt` | Comma-separated showcase repos (`owner/repo` or `owner/repo:Label:Lang`) |
| `REPOCODEGRAPH_LLM_PROVIDER` | `ollama` | Local GraphRAG provider (`ollama` or `openai`) |
| `REPOCODEGRAPH_LLM_BASE_URL` | `https://api.openai.com/v1` | OpenAI-compatible base URL (checked after `OPENAI_BASE_URL`) |
| `REPOCODEGRAPH_LLM_API_KEY` | `""` | OpenAI-compatible API key (checked after `OPENAI_API_KEY`) |
| `REPOCODEGRAPH_LLM_MODEL` | `gpt-4o-mini` | OpenAI-compatible model name (checked after `OPENAI_MODEL`) |
| `REPOCODEGRAPH_LLM_TIMEOUT_SECONDS` | `60` | LLM request timeout in seconds |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Local Ollama endpoint |
| `OLLAMA_MODEL` | `llama3.1` | Local Ollama model tag |

---

## Documentation

- [Architecture & Concurrency](docs/ARCHITECTURE.md) — 5-language parsing pipeline, SQLite WAL schema, `SnapshotCache` leases, rate limiting, and frontend auto-guard.
- [GitHub Action PR Impact Bot](docs/github-action.md) — Automated PR blast-radius comments, action inputs, privacy/fork guarantees, and `rcg pr-comment` CLI usage.
- [MCP Server Guide](docs/MCP.md) — Claude Code, Cursor, and Gemini CLI setup for local `stdio` and remote HTTP demo + tool schemas.
- [Grounded GraphRAG Guide](docs/GRAPHRAG.md) — *k*-hop retrieval, citation verification, BYOK providers, SSRF protection, and example prompts.
- [Deployment Guide](docs/DEPLOYMENT.md) — Railway Free, Render Free, Docker Compose + Caddy, and production checklist.
- [Oracle Cloud ARM64 Guide](docs/DEPLOY_ORACLE.md) — Always Free Ampere A1 VM setup with `iptables` and Caddy HTTPS.

---

## Development & Testing

```bash
# Lint with ruff
python -m ruff check .

# Run full offline test suite (warnings treated as errors)
python -m pytest -v
```
