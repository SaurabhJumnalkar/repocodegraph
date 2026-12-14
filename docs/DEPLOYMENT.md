# RepoCodeGraph Deployment Guide

RepoCodeGraph's [`Dockerfile`](../Dockerfile) builds a multi-stage, multi-arch (`linux/amd64` + `linux/arm64`) Python 3.12 image that prewarms the default showcase repositories (`karpathy/nanoGPT`, `expressjs/express`, `auth0/java-jwt`) into `/opt/repocodegraph/seed_cache` at image build time.

---

## 1. Railway Free

1. Create a new Railway project from the GitHub repository (`Dockerfile` is detected automatically).
2. **Dynamic Port & Single Worker:** The container starts with `--port ${PORT:-8000} --workers 1` and exposes `/api/healthz` for health checks. Do **not** scale above 1 worker so in-process `SnapshotCache` reader leases and rate-limiter windows remain consistent.
3. **Persistent Cache Volume (Optional but Recommended):**
   - Attach a Railway Volume mounted at `/data/cache`.
   - Set `RAILWAY_RUN_UID=0` so the non-root `repocodegraph` process (or volume mount permissions) can write to `/data/cache` cleanly, or ensure `/data/cache` is writable.
   - On cold startup, `SnapshotCache` hydrates `/data/cache` automatically from `REPOCODEGRAPH_SEED_CACHE_DIR=/opt/repocodegraph/seed_cache` without overwriting existing snapshots.
4. **Serverless / App Sleep:** Compatible out of the box. Showcase repositories remain warm in `/opt/repocodegraph/seed_cache` across restarts.
5. **Recommended Railway Environment Variables:**
   - `REPOCODEGRAPH_PUBLIC_MODE=true`
   - `REPOCODEGRAPH_TRUST_PROXY=true`
   - `REPOCODEGRAPH_GITHUB_TOKEN=<optional read-only PAT for 5,000 req/hr>`
   - `REPOCODEGRAPH_MAX_FILES=800` (optional tighter cap for free-tier RAM)
   - `REPOCODEGRAPH_ENABLE_REMOTE_MCP=true` (set `false` to disable remote `/mcp`)
   - `REPOCODEGRAPH_MCP_RATE_LIMIT_PER_MIN=20`

---

## 2. Render Free

1. Create a **New Web Service** in Render connected to the repository and select **Docker** as the runtime.
2. Set **Health Check Path** to `/api/healthz`.
3. Render provides `$PORT` automatically, and `Dockerfile` binds `0.0.0.0:${PORT:-8000}` with `--workers 1`.
4. Prewarmed showcase repos in `/opt/repocodegraph/seed_cache` are baked into the Docker image during `docker build` (`ARG PREWARM_SHOWCASE=true`) and hydrate `/data/cache` on boot even on ephemeral free-tier storage.
5. Configure `REPOCODEGRAPH_PUBLIC_MODE=true`, `REPOCODEGRAPH_TRUST_PROXY=true`, and optionally `REPOCODEGRAPH_GITHUB_TOKEN`.

---

## 3. Docker Compose + Caddy (Self-Hosted VPS)

Use [`docker-compose.yml`](../docker-compose.yml) and [`Caddyfile`](../Caddyfile) for automatic Let's Encrypt HTTPS on any Linux VPS:

```bash
cp .env.example .env
# Set REPOCODEGRAPH_DOMAIN=repocodegraph.yourdomain.com (or <IP>.nip.io) and optional REPOCODEGRAPH_GITHUB_TOKEN
```

Build, prewarm the persistent `repocodegraph_cache` volume, and start:

```bash
docker compose build
docker compose run --rm repocodegraph repocodegraph prewarm
docker compose up -d
```

Caddy terminates TLS on ports `80`/`443` and forwards `X-Real-IP {remote_host}` to `repocodegraph:8000`, which [`rate_limit.py`](../src/repocodegraph/api/rate_limit.py) trusts when `REPOCODEGRAPH_TRUST_PROXY=true`.

---

## 4. Oracle Cloud Always Free (ARM64)

For step-by-step OCI VCN ingress rules, Ubuntu `iptables` configuration, and ARM64 Docker setup on Ampere A1 (`VM.Standard.A1.Flex`), follow [docs/DEPLOY_ORACLE.md](DEPLOY_ORACLE.md).

---

## Production Checklist

- **`REPOCODEGRAPH_GITHUB_TOKEN`:** Set a read-only GitHub token (`public_repo` or fine-grained public-read) to raise GitHub API quota from `60` to `5,000` req/hr.
- **`--workers 1`:** Keep Uvicorn at `--workers 1` so `SnapshotCache._active_leases` and `SlidingWindowRateLimiter` stay accurate in-process.
- **`REPOCODEGRAPH_MAX_FILES`:** Tune down (for example `800`) on memory-constrained free-tier containers; default is `1500`.
- **`REPOCODEGRAPH_ENABLE_REMOTE_MCP`:** Instant kill-switch for `GET /mcp` and `POST /mcp` (returns HTTP `503` when `false`).
- **`/api/healthz`:** Point platform health checks to `/api/healthz` (returns `{"status": "ok", "public_mode": ..., "cached_snapshots": ...}`).
- **Legacy Env Compatibility:** Unset `REPOCODEGRAPH_*` variables automatically fall back to legacy `REPOGRAPH_*` values during zero-downtime migrations.
