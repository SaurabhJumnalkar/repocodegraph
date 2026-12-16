# RepoCodeGraph GitHub Action (PR Impact Bot)

Automate deterministic AST & Tree-sitter blast-radius analysis on every Pull Request—running **100% locally inside your GitHub Actions runner** with zero LLM calls, zero external network uploads, and zero API keys.

---

## 1. Overview

On each Pull Request event, `SaurabhJumnalkar/repocodegraph@v0.2.0` inspects the local git diff between the PR base commit and `HEAD`, parses both snapshots in memory across Python, JavaScript/TypeScript, Java, Go, and Rust, and posts a concise, advisory report:

- **Summary Metrics Table:** Counts of **Changed symbols** (`added · modified · deleted`), **Upstream blast radius** (symbols and files affected), **Affected tests**, and **Circular imports** (including the delta vs. the base branch when available).
- **Deleted & Modified Symbol Risk:** Emits a GitHub `[!WARNING]` alert whenever a symbol deleted in the PR still had upstream callers in the base graph, with exact `file_path:line` call sites. Long lists (`> 8` items) automatically collapse inside `<details>` blocks.
- **Affected Tests:** Lists test symbols (`file_path:line — test_name`) reachable upstream from the modified code so reviewers and CI know which tests matter most.
- **Native GitHub Mermaid Diagram:** Renders a compact `flowchart LR` graph (capped at `20` nodes and `25` edges) mapping changed symbols to their immediate upstream `calls` / `imports` callers.
- **Single Self-Updating Comment:** Embeds the hidden marker `<!-- repocodegraph-pr-impact -->` and updates (`PATCH`) the existing bot comment on subsequent pushes instead of creating duplicate comments.

---

## 2. Quickstart

Create `.github/workflows/pr-impact.yml` in your repository:

```yaml
name: PR Impact

on:
  pull_request:

permissions:
  contents: read
  pull-requests: write

jobs:
  pr-impact:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout repository
        uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: RepoCodeGraph PR Impact
        uses: SaurabhJumnalkar/repocodegraph@v0.2.0
```

> **Why `fetch-depth: 0`?** Full git history lets RepoCodeGraph compute a clean merge-base diff (`base...head`) and archive the base commit locally to detect **deleted symbols with upstream callers** and **circular-import deltas**.

---

## 3. Inputs Reference

Every input below corresponds directly to [`action.yml`](../action.yml):

| Input | Type | Required | Default | Description |
| --- | --- | --- | --- | --- |
| `github-token` | `string` | No | `${{ github.token }}` | GitHub token used to post or update the PR impact comment. |
| `base-ref` | `string` | No | `""` (PR base SHA / `origin/<base_ref>`) | Base git ref or commit SHA to diff against. Defaults to `github.event.pull_request.base.sha` or `origin/<github.base_ref>`. |
| `max-depth` | `string` | No | `"3"` | Maximum upstream blast-radius traversal depth. |
| `include-mermaid` | `string` | No | `"true"` | Include a compact Mermaid blast-radius diagram in the PR comment (`"true"` or `"false"`). |
| `post-comment` | `string` | No | `"true"` | Post or update the Pull Request comment (`"true"` or `"false"`). Always writes to `$GITHUB_STEP_SUMMARY`. |
| `python-version` | `string` | No | `"3.12"` | Python version to configure via `actions/setup-python@v5` (`>=3.12` required by `repocodegraph`). |

### Example with Custom Options

```yaml
- name: RepoCodeGraph PR Impact
  uses: SaurabhJumnalkar/repocodegraph@v0.2.0
  with:
    max-depth: "4"
    include-mermaid: "true"
    post-comment: "true"
    python-version: "3.12"
```

---

## 4. Security, Privacy & Private Repos

- **100% Local Execution in Your Runner:** All `git diff`, `git archive`, AST/Tree-sitter parsing, and NetworkX blast-radius calculations run inside your GitHub-hosted or self-hosted runner. Zero source code is ever transmitted to `repocodegraph.com` or any third-party API, and zero LLM keys are required.
- **Automatic Private-Repo Detection:** The action passes `github.event.repository.private` to `--private` automatically. On private repositories, `repocodegraph.com/{owner}/{repo}/pull/{pr}` deep-links are strictly omitted from the PR comment and Step Summary.
- **Graceful Fork-PR Behavior:** Pull requests opened from external forks receive a read-only `GITHUB_TOKEN`. When the GitHub API returns `403 Forbidden` on comment creation/update, RepoCodeGraph logs a warning, still writes the full report to `$GITHUB_STEP_SUMMARY`, and exits cleanly (`0`) so CI is never blocked.
- **Injection-Safe Input Handling:** All action inputs and GitHub event fields are passed through `env:` environment variables (`RCG_BASE_REF`, `RCG_REPO`, `RCG_PR_NUMBER`, `RCG_IS_PRIVATE`, etc.) rather than interpolated inside `run:` shell scripts, preventing GitHub Actions script-injection vulnerabilities.

---

## 5. Local CLI Usage (`rcg pr-comment`)

Preview the exact Markdown report locally before opening a Pull Request using `rcg pr-comment` (or `repocodegraph pr-comment` / `python -m repocodegraph pr-comment`):

```bash
# Print PR impact Markdown against origin/main to stdout
rcg pr-comment --repo-path . --base-ref origin/main

# Write the report to a file with custom depth and private-repo mode
rcg pr-comment --repo-path . --base-ref origin/main --max-depth 4 --private -o pr-impact.md

# Preview without the Mermaid diagram
rcg pr-comment --repo-path . --base-ref main --no-mermaid
```

### Key `rcg pr-comment` Flags

| Flag | Default | Purpose |
| --- | --- | --- |
| `--repo-path PATH` | `.` | Local git repository checkout path. |
| `--base-ref TEXT` | Auto (`origin/main`, `origin/master`, `main`, `master`, `HEAD~1`) | Base git ref or commit SHA for PR diff comparison (also reads `RCG_BASE_REF`). |
| `--head-ref TEXT` | `HEAD` | Head git ref or commit SHA to compare against `--base-ref`. |
| `--max-depth INT` | `3` | Maximum upstream blast-radius traversal depth. |
| `--include-mermaid / --no-mermaid` | `--include-mermaid` | Include or omit the compact Mermaid blast-radius diagram. |
| `--repo TEXT` | `RCG_REPO` / `GITHUB_REPOSITORY` | GitHub repository slug (`owner/name`) for PR deep-links and comment upserts. |
| `--pr-number INT` | `RCG_PR_NUMBER` | Pull Request number (`>= 1`). |
| `--private` | `false` (`RCG_IS_PRIVATE`) | Omit `repocodegraph.com` deep-links from the generated Markdown. |
| `--post-comment` | `false` | Upsert the PR comment via GitHub REST API using `GITHUB_TOKEN` (or `REPOCODEGRAPH_GITHUB_TOKEN`). |
| `--output, -o PATH` | `None` (stdout) | Write the Markdown report to a file instead of stdout. |

---

## 6. Troubleshooting

### Shallow clone warning (`Base ref '...' is unavailable locally`)

If your workflow omits `fetch-depth: 0` on `actions/checkout@v4`, the action attempts a single-commit fallback fetch (`git fetch --no-tags --depth=1`). If the base commit is still unreachable, the action emits a warning and skips cleanly without failing CI.

**Fix:** Always configure `fetch-depth: 0` on checkout:

```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0
```

### Forked PRs return `403` and no PR comment appears

GitHub restricts `GITHUB_TOKEN` to read-only permissions for `pull_request` workflows triggered from forked repositories. RepoCodeGraph handles `403 Forbidden` gracefully and exits with code `0`.

**Where to find the report:** Open the workflow run's **Summary** tab—`$GITHUB_STEP_SUMMARY` still contains the full Markdown report and Mermaid diagram.

### Disabling Mermaid diagrams on very large PRs

While RepoCodeGraph automatically caps Mermaid output at `20` nodes and `25` edges, you can disable the diagram block completely if you prefer a minimal text-only comment:

```yaml
- uses: SaurabhJumnalkar/repocodegraph@v0.2.0
  with:
    include-mermaid: "false"
```
