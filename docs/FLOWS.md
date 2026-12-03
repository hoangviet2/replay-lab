# Replay Lab — Flows (diagrams)

Mermaid diagrams of every flow. Full details: `ARCHITECTURE.md` section 5.

## 1. Where everything runs
```mermaid
flowchart TB
  laptop["Your laptop<br/>Code, Docker Desktop"] -->|git push| gh["GitHub<br/>Repo + Actions CI/CD"]
  gh -->|build + push images| ar["Artifact Registry<br/>Docker images"]
  ar -->|docker compose pull| vm

  subgraph vm["Google Cloud VM · Docker Compose"]
    caddy["Caddy + React<br/>HTTPS, web app"] --> api["FastAPI<br/>Auth, uploads, results"]
    api <--> pg[("PostgreSQL<br/>Data + job queue")]
    worker["Worker<br/>Jobs, scheduler"] <--> pg
    worker -->|via docker-proxy| sandbox["Bot sandboxes<br/>gVisor, one per run"]
    collector["Collector<br/>Coinbase to Parquet"] --> parquet[("/data/market<br/>Parquet files")]
    parquet -->|read-only| sandbox
  end

  coinbase["Coinbase Exchange<br/>Live trades, book top"] --> collector
  pg -->|nightly pg_dump| gcs[("Cloud Storage<br/>Backups, archived data")]
  collector -->|archive before delete| gcs
  users["Users' browsers"] --> caddy
```

## 2. User journey (Flow A)
```mermaid
flowchart TB
  a["Sign up / log in"] --> b["Download bot template"]
  b --> c["Upload one .py file"]
  c --> d{"Validate rules +<br/>10-min quick test"}
  d -->|fail| e["Error report<br/>line-numbered"] --> c
  d -->|pass| f["Backtest suite<br/>20 windows, 10 hidden"]
  f --> g["Forward test<br/>hourly, new data only"]
  g --> h{"72 forward hours?"}
  h -->|no| i["Provisional score"] --> g
  h -->|yes| j["Final score + leaderboard rank"]
```

## 3. Running a bot (Flow B + E)
```mermaid
flowchart TB
  up["FastAPI<br/>saves bot, adds job"] --> q[("PostgreSQL job queue")]
  sched["Hourly scheduler<br/>forward test jobs"] --> q
  q --> w["Worker claims job<br/>FOR UPDATE SKIP LOCKED"]
  w --> chk{"Static checks<br/>(validate jobs)"}
  chk -->|fail| inv["Status: invalid"]
  chk -->|pass| sb["Sandbox: bot-runner<br/>NautilusTrader BacktestEngine<br/>no network, read-only"]
  sb --> res["results.json<br/>orders, fills, equity, logs"]
  res --> score["Worker scores run<br/>metrics to PostgreSQL"]
  score --> notify["LISTEN/NOTIFY"] --> ws["Browser update via websocket"]
```

## 4. Market data + storage cap (Flow C + D)
```mermaid
flowchart TB
  bn["Coinbase websocket<br/>matches, ticker"] --> col["Collector<br/>all trades, 1 s book top"]
  col --> min["Minute Parquet files<br/>every 60 s, zstd"]
  min --> day["Daily compaction<br/>one file per symbol/kind/day"]
  day --> ds[("datasets + data_gaps tables")]
  day --> chk{"Every 10 min:<br/>size > 50 GB cap?"}
  chk -->|no| ok["Keep"]
  chk -->|yes| pick["Pick oldest unpinned day"]
  pick --> arc["Upload to Cloud Storage<br/>Archive class, verify"]
  arc --> del["Delete locally<br/>location = archive"]
  del --> chk2{"Under 80% of cap?"}
  chk2 -->|no| pick
  chk2 -->|yes| ok
```

## 5. Deploy (Flow F)
```mermaid
flowchart LR
  push["git push main"] --> ci["GitHub Actions<br/>ruff, mypy, pytest, Vitest"]
  ci --> build["Build images<br/>push to Artifact Registry"]
  build --> ssh["SSH to VM<br/>compose pull + up -d"]
  ssh --> mig["alembic upgrade head"]
  mig --> health{"GET /api/health OK?"}
  health -->|yes| done["Live"]
  health -->|no| rb["Roll back to previous tag"]
```
