# CLAUDE.md — Replay Lab (Crypto Bot Arena)

## What this project is
Replay Lab is a **simulated crypto exchange + bot competition platform**.
Users upload a trading bot (one Python file written for NautilusTrader, following our template). We run it in a sandbox against real recorded Coinbase market data, fill its orders on a simulated venue, then score it and give the user an analysis report and a leaderboard rank.

It is a learning project for quantitative research. Honest results matter more than features. A bot that looks too good is a bug (or an overfit) until proven otherwise.

## Before you start
Read `docs/ARCHITECTURE.md`, `docs/FLOWS.md` and `docs/design.md` before starting any milestone. Work one milestone at a time (see Milestones below) and stop for the user to review at the end of each.

## Golden rules (never break these)
1. **User code is untrusted.** It only ever runs inside a locked-down sandbox container: no network, non-root, read-only filesystem, CPU/memory/PID/time limits. Never `import` or `exec` user code in the API or worker process.
2. **No lookahead.** Bots only receive data with `ts <= now` via NautilusTrader's event handlers. We never hand bots raw data files.
3. **Deterministic runs.** Same bot version + same data window + same config + same seed = identical results.
4. **Pessimistic fills.** Simulated venue uses realistic fees, latency and fill rules. Never fill a limit order just because price touched it.
5. **Scores that resist overfitting.** Leaderboard rank comes from hidden backtest windows and forward tests on data recorded *after* the bot was submitted. It never comes from windows the user can see.
6. **Everything reproducible.** Store bot code hash, NautilusTrader version, config, seed, data window and results for every run.

## Architecture
**docs/ARCHITECTURE.md is the source of truth** for where things run, containers, the detailed tech stack and all flows (A–G). Read it before starting any milestone. Summary:
- **Local:** Docker Desktop, same Compose stack + `docker-compose.dev.yml` (sandbox uses `runc` locally, `runsc` on the VM).
- **GitHub:** repo + Actions CI/CD → Artifact Registry → deploy to VM over SSH.
- **Google Cloud VM** `replay-main` (`e2-standard-4`, Ubuntu 24.04, 200 GB data disk at `/data`): Compose services `caddy` (+ React build), `api`, `worker`, `postgres`, `collector`, `docker-proxy`; short-lived `bot-runner` sandbox containers under gVisor.
- **Cloud Storage:** nightly Postgres backups + archived market-data days.
- **Scale-up path (later, not now):** collector to its own small VM, Postgres to Cloud SQL, workers to more VMs.

## Market data decisions (final)
- Source: Coinbase Exchange public websocket (`wss://ws-feed.exchange.coinbase.com`, no auth), channels `matches` (every trade) + `ticker` (best bid/ask and sizes) for BTC-USD and ETH-USD. Binance.com was dropped: it blocks US IPs (HTTP 451) and the VM is in `us-west1`.
- Coinbase sends `ticker` only when a trade happens, so between trades the recorded book top can lag the real one.
- **All trades** recorded. **Top of book snapshotted every 1 s** (30 s was rejected: too coarse for realistic fills).
- Minute Parquet files (zstd), compacted to one file per symbol/kind/day after midnight UTC.
- **Storage cap:** `MARKET_DATA_CAP_GB` (default 50). When exceeded, archive the oldest **unpinned** day to Cloud Storage, delete locally, repeat until under 80% of the cap. Days used by backtest-suite windows are pinned and never deleted.
- Gaps (disconnects) are recorded in `data_gaps`; windows overlapping a gap are never used for scoring.
- Book-top history only exists from the day the collector starts. **Open question:** the history backfill from data.binance.vision is Binance data, which no longer matches the live source (Coinbase). Whether to backfill (and from where) is undecided.

## Tech stack
- **Backend:** Python 3.12, `uv`, FastAPI, SQLAlchemy 2 + Alembic, Pydantic v2, `psycopg`
- **Trading engine:** NautilusTrader, pinned to `nautilus_trader==1.231.0` in `bot-runner/Dockerfile` and the `pyproject.toml` dev group (bump both together)
- **Data:** Coinbase Exchange websocket for live recording; Polars + Parquet. History source is an open question (data.binance.vision no longer matches)
- **DB:** PostgreSQL 16 (also used as the job queue, see below)
- **Frontend:** React + TypeScript + Vite, Tailwind, TanStack Query, React Router, `lightweight-charts` (price/trades), Recharts (metrics)
- **Auth:** email + password (argon2) with JWT in httpOnly cookies; Google OAuth later
- **Tests:** pytest, Vitest; ruff, mypy, ESLint, Prettier

## Repo layout
```
replay-lab/
├── CLAUDE.md
├── docs/
│   ├── ARCHITECTURE.md    # source of truth: where things run, containers, stack, flows
│   ├── FLOWS.md           # Mermaid diagrams of every flow
│   ├── design.md          # UI spec
│   └── GETTING_STARTED.md # setup steps for the human
├── docker-compose.yml
├── docker-compose.dev.yml
├── Caddyfile
├── infra/                 # VM setup script, gVisor install, backup cron
├── api/
│   ├── main.py
│   ├── auth.py
│   ├── models.py          # SQLAlchemy models
│   ├── schemas.py         # Pydantic request/response
│   ├── routes/            # bots, runs, leaderboard, data, me
│   ├── validate.py        # static checks on uploaded bot files
│   └── alembic/
├── worker/
│   ├── main.py            # job loop
│   ├── queue.py           # Postgres SKIP LOCKED queue
│   ├── sandbox.py         # docker run with all limits
│   └── scoring.py         # metrics, robustness, final score
├── bot-runner/            # image that runs INSIDE the sandbox
│   ├── Dockerfile
│   ├── run_backtest.py    # builds Nautilus BacktestEngine, loads user bot, writes results JSON
│   └── venue.py           # SIM venue config: fees, latency, fill model, starting balance
├── collector/
│   ├── live.py            # Coinbase websocket -> Parquet (trades + top of book)
│   └── history.py         # download + normalize historical files
├── templates/
│   └── bot_template.py    # the file users copy
├── example_bots/          # random_baseline, momentum, mean_reversion, market_maker
├── web/                   # React app (see docs/design.md)
└── tests/
```

## Bot rules (what users must follow)
- Exactly **one `.py` file**, max 200 KB.
- Contains one class that subclasses `nautilus_trader.trading.strategy.Strategy` and one `StrategyConfig` subclass, named `BotStrategy` and `BotConfig` as in `templates/bot_template.py`.
- Instruments allowed: `BTCUSDT.SIM`, `ETHUSDT.SIM` (spot, our simulated venue).
- Starting balance: 100,000 USDT. No leverage, no shorting in v1.
- Allowed imports: Python stdlib (math, statistics, collections, dataclasses, datetime, decimal), `numpy`, `pandas`, `nautilus_trader`. Anything else is rejected.
- Max 2 open orders per instrument, max order rate 10/sec.
- The bot must not read files, open sockets or spawn processes. The sandbox enforces this anyway; static checks just give users friendly errors.

## Simulated venue (bot-runner/venue.py)
- Nautilus `BacktestEngine` with venue `SIM`, `OmsType.NETTING`, `AccountType.CASH`.
- Fees: 10 bps taker, 10 bps maker (configurable).
- Latency model: 50 ms base, plus 0–20 ms jitter drawn once per run from the seed (Nautilus latency is fixed per run).
- Fill model: market orders fill against book top + slippage when size exceeds top size; limit orders use Nautilus fill model with `prob_fill_on_limit = 0.5` (conservative), seeded.
- Data fed: trade ticks + quote ticks (top of book) from our Parquet files.

## Run modes
1. **Quick test** (on upload): a 10-minute window, visible to the user. Purpose: "does it run?"
2. **Backtest suite**: 20 fixed windows (mix of calm, trending, volatile), of which **10 are hidden**. The user only sees aggregate scores for the hidden ones.
3. **Forward test**: every hour, the worker runs each active bot on the newest hour of data recorded *after* its submission time and appends results. This is honest out-of-sample scoring without letting user code touch the network.
4. **Arena** (later): several bots trade against one shared simulated order book.

## Job queue (Postgres, no Redis)
Table `jobs(id, kind, payload jsonb, status, priority, attempts, run_after, locked_at, error)`.
Workers claim jobs with `SELECT ... FOR UPDATE SKIP LOCKED LIMIT 1`. Retries max 2. Jobs that run too long are killed and marked `timeout`.

## Sandbox (worker/sandbox.py)
`docker run --runtime=runsc --network=none --read-only --user 10001 --cpus=1 --memory=1g --pids-limit=128 --tmpfs /tmp:size=64m`
Mount the bot file and the needed Parquet files **read-only**. Mount one writable output dir. Wall-clock timeout per window (default 120 s). Capture stdout/stderr (truncated to 1 MB) for the user's error log.

## Database schema (initial)
- `users(id, email, password_hash, display_name, created_at)`
- `bots(id, user_id, name, created_at)`
- `bot_versions(id, bot_id, version, code_sha256, file_path, nautilus_version, status[uploaded|validating|invalid|active|retired], validation_errors jsonb, submitted_at)`
- `datasets(id, symbol, date, kind[trades|quotes], path, rows, first_ts, last_ts, size_bytes, location[local|archive], pinned bool)`
- `data_gaps(id, symbol, kind, start_ts, end_ts, reason)`
- `windows(id, name, symbol, start_ts, end_ts, regime, hidden bool)`
- `runs(id, bot_version_id, mode[quick|suite|forward|arena], window_id, seed, status, started_at, finished_at, error, log_path)`
- `run_metrics(run_id PK, total_return, sharpe, sortino, max_drawdown, turnover, fill_rate, fees_paid, n_trades, win_rate, exposure)`
- `equity_points(run_id, ts, equity)`: downsampled to max 2,000 points per run
- `fills(run_id, ts, instrument, side, price, qty, fee, liquidity[maker|taker])`
- `scores(bot_version_id PK, suite_score, forward_score, forward_hours, beat_random_pct, deflated_sharpe, final_score, updated_at)`
- `jobs(...)` (see above)

## Scoring (worker/scoring.py)
- Per-run metrics as above. Each metric needs a unit test with a hand-computed example.
- `beat_random_pct`: share of windows where the bot beat `random_baseline` (same windows, 50 seeds).
- `deflated_sharpe`: adjust for the number of versions the user has submitted.
- `final_score` = forward score once `forward_hours >= 72`; before that, suite score with a "provisional" badge.
- Flag suspicious results (e.g. Sharpe > 5, zero losing trades over 100+ trades) for review.

## API (FastAPI, prefix /api)
- `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `GET /me`
- `GET /template`: download the bot template
- `POST /bots` (multipart upload) → creates `bot_version`, enqueues validate + quick test
- `GET /bots`, `GET /bots/{id}`, `GET /bots/{id}/versions/{v}`
- `GET /runs/{id}` (metrics, equity, fills, log), `GET /runs/{id}/log`
- `GET /leaderboard?symbol=&period=`
- `GET /data/coverage`
- `WS /ws/runs/{id}`: status updates while a run is in progress

## Milestones (in order; tests pass before moving on)
- **M0 — Infra:** VM up, Docker + gVisor installed, Compose with caddy/api/postgres, HTTPS working on a domain, Alembic migrations run, nightly backup cron.
- **M1 — Data:** `collector/live.py` records trades + 1 s book-top snapshots 24/7 (deploy this early: every day it runs is more usable data); minute files + daily compaction; `datasets` and `data_gaps` tables; storage cap with archive-then-delete and pinning; `history.py` backfill (source is an open question, see Market data decisions).
- **M2 — Bot runner:** `bot-runner` image runs `example_bots/momentum.py` on a 10-min window and writes results JSON. Determinism test (run twice, identical).
- **M3 — Worker + sandbox:** Postgres queue, sandbox launch with all limits, results saved to DB. Security tests: a bot that tries network, file reads, fork bomb and infinite loop must fail safely.
- **M4 — API + auth + upload:** register/login, upload, static validation with friendly errors, quick test enqueued automatically.
- **M5 — Frontend core:** screens from docs/design.md: Landing, Auth, Upload, Bot Detail, Run Report.
- **M6 — Suite + leaderboard:** windows (with hidden ones), suite scoring, random baseline, leaderboard page.
- **M7 — Forward test:** hourly scheduler, forward scores, provisional → final badge.
- **M8 — Arena (stretch):** shared order book with multiple bots.

## Commands
```
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build   # local dev: http://localhost, Postgres on 127.0.0.1:5432
docker compose up -d --build                                                    # VM/production: real domain, HTTPS
docker compose exec api alembic upgrade head
uv run python -m collector.live --root /data/market
docker build -t replay-lab/bot-runner bot-runner
uv run python -m collector.history --symbols BTCUSDT,ETHUSDT --days 30
uv run pytest -q
cd web && npm install && npm run dev
```

**Fresh checkout:** `uv sync` (once `pyproject.toml` exists) and `cd web && npm ci` (once `web/` exists). Copy `.env.example` to `.env` for the Compose stack. No other setup.

**Dev server on a given port:** API `uv run uvicorn api.main:app --port <port>`; web `cd web && npm run dev -- --port <port> --strictPort`.

**Validation** (same as `factory/checks.sh`; each part runs once it exists):
```
uv sync --frozen && uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest -q
cd web && npm ci && npm run lint && npm run typecheck && npm test -- --run && npm run build
```
Tool configs must exclude `.worktrees/` (pytest `norecursedirs`, mypy `exclude`); ruff skips it via `.gitignore`.

## Software factory

`/factory run` builds every open GitHub issue labeled `factory` through
intake → spec → build → gate → review → approve, one PR per issue. State is in
`factory/jobs/` (gitignored); `factory/bin/job` is its only writer. Checks:
`factory/checks.sh`. Dashboard: `cd factory && python3 -m http.server`, then
open http://localhost:8000/dashboard.html.

Each job works in its own git worktree, a full checkout of the repo at
`.worktrees/<job-id>` (gitignored). A tool run from the repo root that doesn't
read `.gitignore` sees those copies too; exclude `.worktrees/` in its config.

Every agent runs on Opus except the routed reviewers (`factory/config.json`).
Commits and PRs carry no `Co-Authored-By` or "Generated with Claude Code" lines
(`.claude/settings.json` `attribution`). Issues are one PR-sized slice of a
milestone; add the `factory` label only once the issues it depends on are merged.

## Working conventions for Claude
- Write a failing test before changing worker, sandbox, scoring or venue code.
- Never weaken a sandbox flag to make something work; find another way and tell the user.
- Use integer nanosecond UTC timestamps internally; convert only for display.
- Keep migrations small; never edit an applied migration.
- When a result looks unusually good, stop and check for lookahead or fill bugs before continuing, and tell the user.
- The user is learning quant: explain quant and infra concepts briefly in comments and summaries.
- Don't build beyond the current milestone without asking.
