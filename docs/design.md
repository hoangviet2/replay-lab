# Replay Lab — UI Design Brief (Crypto Bot Arena)

## Product
Replay Lab is a web platform where people upload crypto trading bots and see how good they really are. Bots trade on a simulated exchange fed with real Coinbase market data (BTC, ETH). Each bot gets an analysis report and a leaderboard rank. The platform is built to separate real skill from luck: hidden test windows, forward tests on new data, and comparison with a random bot.

**Users:** students and developers learning quantitative trading. Technical and curious, but not experts. The UI should teach: every metric has a plain-language explanation, and the app warns when a result looks suspicious.

**Feel:** a calm, precise research instrument crossed with a competitive leaderboard. Not a flashy retail trading app, no casino vibes. Data-dense but readable. Dark theme by default, with a light theme too.

## Visual direction
- **Theme:** near-black blue-grey background, slightly lighter panel surfaces, thin 1px borders, no heavy shadows.
- **Color:** one accent color (teal or electric blue) for actions and links. Profit/buy = green, loss/sell = red, always paired with ▲/▼ or +/− for accessibility. Amber for warnings, grey for inactive.
- **Type:** Inter (or similar) for UI; monospaced tabular figures for all numbers, prices and timestamps. Code blocks in a monospace font with syntax highlighting.
- **Density:** compact table rows (32px), 8px spacing grid.
- **Motion:** minimal; smooth chart updates only.

## Navigation
Top bar: logo · **Leaderboard** · **My Bots** · **Docs** · **Upload bot** (primary button) · user menu. On small screens, nav collapses into a menu; key pages work on mobile (Leaderboard, Bot Detail, Run Report).

## Screens

### 1. Landing (logged out)
Hero: "Test your trading bot on real crypto markets. Find out if it's skill or luck." Two CTAs: **Upload a bot** and **View leaderboard**. Below: a live mini-leaderboard (top 5), a 3-step "How it works" (Write bot → Upload → Get scored), and a code snippet preview of the bot template.

### 2. Sign up / Log in
Simple centered card: email, password, display name (sign up). Link to switch modes.

### 3. Upload bot
- Left: drag-and-drop zone for one `.py` file, bot name field, and a **Download template** link.
- Right: "Bot rules" checklist (one file, allowed imports, BTCUSDT/ETHUSDT, 100k USDT start, no network).
- After upload, show a **validation stepper**: Uploaded → Checking rules → Quick test (10-min window) → Active. Each step shows a spinner, a ✓ or a ✗.
- Error state: a red panel listing each problem in plain language with a line number ("Line 12: `import requests` is not allowed. Bots can't use the internet.").

### 4. My Bots
Cards or a table: bot name, current version, status pill (Validating / Active / Invalid / Retired), final score, rank, forward-test hours, last updated. Button to upload a new version.

### 5. Bot Detail
- Header: bot name, owner, version selector, status pill, **final score** big number with a "Provisional" badge until 72h of forward testing are done.
- Score breakdown cards: Suite score · Forward score · Beat-random % · Deflated Sharpe, each with an ⓘ tooltip.
- **Forward test chart:** cumulative equity over hours since submission, vs. buy-and-hold and the random baseline.
- **Backtest suite table:** one row per window: regime tag (Calm / Trending / Volatile), return, Sharpe, max drawdown, trades. Hidden windows show as "Hidden window #3" with metrics but no dates.
- Versions tab: history of uploads with score changes.
- Code tab: the uploaded code (read-only, visible only to the owner).

### 6. Run Report (one run on one window)
- Price chart with buy ▲ / sell ▼ markers; hover shows fill price, fee, maker/taker, latency.
- Equity + drawdown charts, synced to the price chart's cursor.
- Metrics grid: return, Sharpe, Sortino, max drawdown, win rate, trades, fill rate, fees, exposure.
- Fills table (sortable).
- Log tab: the bot's stdout/stderr in a monospace block.
- **Suspicion banner** (amber) when results look too good: "Sharpe 7.1 with zero losing trades — this is unusual. Check for bugs before trusting it."

### 7. Leaderboard
- Filters: symbol (All / BTC / ETH), period (7d / 30d / All time), "Final scores only" toggle.
- Table: rank, bot name, owner, final score, forward return, Sharpe, max drawdown, beat-random %, forward hours, a sparkline of forward equity. Provisional entries are greyed with a badge.
- Top 3 rows get a subtle highlight.

### 8. Docs
Single-page docs with a left table of contents: Quickstart, Bot template walkthrough, Rules, How scoring works (hidden windows, forward tests, random baseline, deflated Sharpe in plain words), Glossary of metrics, FAQ.

## Key components
- Status pill (Validating / Active / Invalid / Retired / Provisional)
- Metric card with ⓘ tooltip and delta vs. random baseline
- Validation stepper
- Upload dropzone
- Error list with line numbers
- Suspicion banner
- Leaderboard row with sparkline
- Regime tag chips
- Code viewer

## States to design
- Empty: no bots yet (CTA to upload); leaderboard empty
- Loading: run queued / running with progress
- Errors: validation failed; run crashed (collapsible traceback); run timed out
- Provisional vs. final score

## Deliverables wanted
1. Leaderboard (dark)
2. Upload bot: mid-validation state and error state
3. Bot Detail with forward-test chart
4. Run Report with price chart and markers
5. Landing page
6. Component sheet, in dark and light
