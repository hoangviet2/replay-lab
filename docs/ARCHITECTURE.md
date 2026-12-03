# Replay Lab — Architecture (final v1)

Crypto bot competition platform. Users upload NautilusTrader bots; we run them in a sandbox on recorded Coinbase data, score them, and rank them.

---

## 1. Where everything runs

| Where | What runs there | Why |
|---|---|---|
| **Your laptop (local)** | Code editing, Claude Code, Docker Desktop running the *same* Compose stack with dev overrides, Vite dev server, a small sample dataset | Fast development; nothing costs money |
| **GitHub (cloud)** | Git repo, GitHub Actions CI: lint, tests, build Docker images, deploy | Every push is tested; deploys are one command |
| **Google Cloud: Compute Engine VM** `replay-main` | All long-running services as Docker containers (Compose) + short-lived sandbox containers | One machine is simple and cheap for v1 |
| **Google Cloud: Cloud Storage** bucket `replay-lab-archive` | Nightly Postgres backups; market-data days archived before the cap deletes them | Cheap durable storage off the VM |
| **Google Cloud: Artifact Registry** | Built Docker images (`api`, `worker`, `collector`, `bot-runner`, `caddy-web`) | The VM pulls images instead of building them |
| **Google Cloud: Cloud Logging / Monitoring** (Ops Agent on VM) | VM CPU/RAM/disk metrics, container logs, alerts (disk > 85%, collector gap, VM down) | Know when something breaks |
| **External: Coinbase Exchange** | Public websocket feed `wss://ws-feed.exchange.coinbase.com` (channels `matches` + `ticker`, no auth) | Live market data source (Binance.com blocks US IPs) |
| **External: domain registrar / Cloud DNS** | `replaylab.yourdomain.com` → VM static IP | HTTPS with a real domain |

Secrets (DB password, JWT secret) live in a `.env` file on the VM (`chmod 600`, never in git). Optional upgrade: Google Secret Manager.

---

## 2. The VM

- **Machine:** Compute Engine `e2-standard-4` (4 vCPU, 16 GB RAM), region close to you (e.g. `us-west1`).
- **OS:** Ubuntu 24.04 LTS.
- **Disks:** 30 GB boot disk + **200 GB pd-balanced data disk** mounted at `/data`:
  - `/data/postgres`: database files
  - `/data/market`: Parquet market data (`{symbol}/{kind}/{date}/`)
  - `/data/bots`: uploaded bot files (read-only after upload)
  - `/data/runs`: per-run outputs and logs
- **Static external IP**, firewall: 22 (SSH, your IP only), 80, 443.
- **Installed on host:** Docker Engine + Compose v2, gVisor (`runsc`) registered as a Docker runtime, Google Ops Agent.
- **Rough cost:** on the order of $100–130/month for VM + disk (check the GCP pricing calculator; Spot/committed-use discounts or a smaller machine cut this a lot). Stop the VM when not in use during early development.

---

## 3. Containers

### Long-running (Docker Compose, `restart: always`)

| Container | Image / base | Job | Ports |
|---|---|---|---|
| `caddy` | `caddy:2` + React build copied in (multi-stage) | HTTPS (auto Let's Encrypt), serves the React app, proxies `/api` and `/ws` to `api` | 80, 443 (public) |
| `api` | `python:3.12-slim` + uv | FastAPI app: auth, uploads, results, leaderboard, websockets | 8000 (internal) |
| `worker` | `python:3.12-slim` + uv + Docker SDK | Claims jobs from Postgres, launches sandbox containers, computes scores; built-in scheduler (hourly forward tests, nightly backups) | none |
| `postgres` | `postgres:16` | All app data + job queue | 5432 (internal only) |
| `collector` | `python:3.12-slim` + uv | Records Coinbase data 24/7, writes Parquet, enforces the storage cap | none |
| `docker-proxy` | `tecnativa/docker-socket-proxy` | Gives `worker` only the Docker API calls it needs (create/start/wait/remove containers) instead of the full Docker socket | internal |

### Short-lived (one per bot run, created by `worker`)

| Container | Image | Runtime | Limits |
|---|---|---|---|
| `bot-run-{run_id}` | `bot-runner` (Python 3.12 + pinned NautilusTrader + numpy/pandas) | `runsc` (gVisor) on VM; `runc` in local dev | `--network=none --read-only --user 10001 --cpus=1 --memory=1g --pids-limit=128 --tmpfs /tmp:size=64m`, 120 s wall-clock per window; mounts: bot file (ro), needed Parquet days (ro), one output dir (rw) |

Worker concurrency: 3 sandbox runs at a time (leaves CPU for API, Postgres and collector).

---

## 4. Tech stack (detailed)

### Backend (Python 3.12, managed with `uv`)
| Purpose | Library |
|---|---|
| Web API | FastAPI, Uvicorn |
| Validation / settings | Pydantic v2, pydantic-settings |
| Database | SQLAlchemy 2 (async), psycopg 3, Alembic migrations |
| Auth | argon2-cffi (password hashing), PyJWT (tokens in httpOnly cookies) |
| Uploads | python-multipart; static checks with Python `ast` |
| Worker → Docker | docker (Python SDK) via `docker-proxy` |
| Scheduling | APScheduler (inside `worker`) |
| Logging | structlog (JSON logs → Cloud Logging) |

### Trading + data
| Purpose | Library |
|---|---|
| Bot engine / simulated venue | NautilusTrader (exact version pinned in `bot-runner`) |
| Live data | `websockets` (asyncio) → Coinbase Exchange channels `matches` and `ticker` |
| Storage format | Parquet written by Polars, zstd compression |
| Data processing | Polars (fast), pandas/numpy (allowed inside bots) |
| Metrics / stats | numpy, scipy (deflated Sharpe, bootstrap) |

### Frontend
| Purpose | Library |
|---|---|
| Framework | React + TypeScript, built with Vite |
| Styling | Tailwind CSS |
| Data fetching / cache | TanStack Query |
| Routing | React Router |
| Price charts + trade markers | lightweight-charts |
| Metric charts (equity, histograms, heatmaps) | Recharts |
| Code viewer | Shiki (syntax highlighting) |
| Forms / validation | React Hook Form + Zod |

### Testing + quality
pytest, hypothesis (property tests for scoring and venue), Vitest (frontend units), Playwright (end-to-end: sign up → upload → see report), ruff, mypy, ESLint, Prettier.

### Infra + delivery
Docker Engine, Docker Compose v2, gVisor, Caddy 2, GitHub Actions, Google Artifact Registry, Compute Engine, Cloud Storage, Ops Agent (Logging + Monitoring).

---

## 5. Flows

### Flow A — User journey
1. Visit site → sign up / log in.
2. Download the bot template; write the bot locally (can test it locally with the same `bot-runner` image).
3. Upload `.py` → validation stepper: **Uploaded → Checking rules → Quick test → Active** (or **Invalid** with line-numbered errors).
4. Bot Detail shows suite results within minutes; forward-test results grow every hour.
5. After 72 forward hours, the score turns from *Provisional* to *Final* and the bot is ranked on the Leaderboard.
6. Upload a new version anytime (score history kept; deflated Sharpe accounts for many versions).

### Flow B — Running a bot (technical)
1. `api` receives the upload → saves to `/data/bots/{bot_id}/{version}.py`, stores SHA-256 → inserts `bot_versions` (status `validating`) → inserts `jobs(kind='validate')`.
2. `worker` claims the job (`SELECT … FOR UPDATE SKIP LOCKED`) → runs static checks (`ast`: allowed imports, one Strategy class, file size).
3. Pass → enqueue `quick_test` → worker starts a `bot-runner` sandbox on a 10-min window.
4. Inside the sandbox: `run_backtest.py` loads the Parquet files into a NautilusTrader `BacktestEngine` with venue `SIM` (fees, latency, conservative fill model), loads the user's Strategy, runs it, writes `results.json` (orders, fills, equity, logs).
5. Worker reads `results.json` → computes metrics → writes `runs`, `run_metrics`, `fills`, `equity_points` → removes the container.
6. Quick test OK → status `active` → enqueue 20 `suite` jobs (10 hidden windows).
7. `api` pushes status updates to the browser over `/ws/runs/{id}` (via Postgres `LISTEN/NOTIFY`).

### Flow C — Market data
1. `collector` keeps one websocket open to the Coinbase Exchange feed for BTC-USD + ETH-USD (`matches`, `ticker`). Files are stored under the Coinbase product id (`/data/market/BTC-USD/...`).
2. **Trades:** every trade kept. **Top of book:** latest value held in memory, snapshotted every **1 s**. Coinbase sends `ticker` only on a trade, so between trades the book top can lag.
3. Every 60 s: buffers flushed to a minute Parquet file (zstd).
4. After midnight UTC: the day's minute files are compacted into one file per symbol/kind/day → row counts and gaps recorded in `datasets`.
5. On disconnect: auto-reconnect with backoff; the collector appends the gap (one line per symbol/kind) to `/data/market/gaps.jsonl`. The sync from that file into `data_gaps` comes with compaction (step 4); from there the gap is shown in the UI coverage calendar. Windows that overlap a gap are never used for scoring.
6. **History backfill (one-time) is an open question:** the planned source, data.binance.vision, is Binance data and no longer matches the live source (Coinbase). Whether to backfill, and from where, is undecided. Book-top history isn't backfilled, so scoring windows only use days the collector recorded. **Start the collector as early as possible.**

### Flow D — Storage cap and retention
- Settings: `MARKET_DATA_CAP_GB` (default 50), `CAP_LOW_WATERMARK` (0.8).
- Every 10 min the collector measures `/data/market`. If size > cap:
  1. Pick the oldest day that is **not pinned** (pinned = used by a backtest-suite window).
  2. Upload it to Cloud Storage (Archive class), verify the upload, delete it locally, update `datasets` (`location='archive'`).
  3. Repeat until size < 80% of the cap.
- If only pinned data remains above the cap → alert, never delete pinned days.

### Flow E — Forward test (hourly)
1. Worker scheduler, at minute 5 of each hour: for every `active` bot version, enqueue `forward` for the last complete hour (only hours after the version's `submitted_at`, and only if that hour has no data gap).
2. Results append to `runs`; `scores.forward_score` and `forward_hours` are updated.
3. Leaderboard is a Postgres materialized view refreshed after each forward batch.

### Flow F — Deploy
1. `git push` to `main` → GitHub Actions: ruff, mypy, pytest, Vitest, build images → push to Artifact Registry.
2. Action SSHes to the VM → `docker compose pull && docker compose up -d` → `docker compose exec api alembic upgrade head`.
3. Health check `GET /api/health`; on failure, roll back to the previous image tag.

### Flow G — Backups
- Nightly 03:00 UTC: a root cron job runs `infra/backup.sh` (the worker scheduler may call it later): `pg_dump` → gzip → Cloud Storage (`backups/postgres/`), keep 30 days (bucket lifecycle rule).
- Restore drill once a month: restore the latest dump into a local Postgres container.

---

## 6. Local development

- `docker compose -f docker-compose.yml -f docker-compose.dev.yml up`
- Dev overrides: hot reload for `api`/`worker`, Vite dev server on :5173 instead of the built web app, sandbox runtime `runc` (gVisor needs Linux; same flags otherwise), collector off by default (use a sample dataset in `./sample-data`).
- Same `bot-runner` image locally and on the VM, so a bot that runs locally runs the same way in production.
