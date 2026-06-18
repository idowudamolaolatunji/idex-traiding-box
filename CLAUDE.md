# CLAUDE.md — Personal Trading Bot

Project guide for Claude Code. Read this before making any changes.

## What this project is
A **single-user desktop trading bot** for one person (the owner) running on
their own machine with their own exchange account. It is NOT a SaaS, has no
users, no accounts, no server. It trades small size on a crypto exchange via
the `ccxt` library, with a tkinter desktop dashboard (live price, chart,
positions, activity log, start/stop).

## Non-negotiable principles
1. **Safety first.** The bot MUST default to dry-run (paper) mode. Real orders
   are only possible when the user explicitly disables dry-run AND provides API
   keys via environment variables (EXCHANGE_API_KEY, EXCHANGE_API_SECRET).
   Never hardcode keys. Never log secrets. Recommend trade-only API keys with
   withdrawals disabled.
2. **No financial advice.** Code and comments state plainly that this is a
   learning tool and that capital is at real risk. Never imply guaranteed
   returns or a reliable income figure.
3. **Honesty over hype.** "Smarter" means *not fooling ourselves*, not adding
   complexity. Every strategy change must be justified by OUT-OF-SAMPLE
   results, not in-sample curve-fitting.
4. **No LLM in the trading loop.** Decisions are rule-based and deterministic.
   LLMs are too slow, costly, and non-deterministic for execution.
5. **Risk control is mandatory**, not optional: position sizing, a hard
   daily-loss kill-switch, and max-position limits must always be active.

## What "better / smarter / bigger math" actually means here
Do NOT chase exotic indicators hoping for magic — that path overfits and loses
money live. Real improvements, in priority order:
- **Realistic cost modeling** — every backtest includes maker/taker fees AND
  slippage. A strategy that only profits at zero fees is worthless.
- **Out-of-sample & walk-forward testing** — split data into train/test; never
  report results from the same data the parameters were tuned on.
- **Overfitting guards** — fewer parameters is better; flag any strategy with
  many tunables or that only works on one narrow time period.
- **Risk-adjusted metrics** — report Sharpe, max drawdown, win rate, and
  expectancy, not just total PnL.
- **Robustness** — strategy should survive small parameter changes and
  different market regimes (trending vs choppy).
Only AFTER the above hold should new signals be considered (volatility
filters, funding-rate awareness, multi-timeframe confirmation, regime
detection). Each must earn its place with out-of-sample evidence.

## Architecture (target structure)
- strategy/ — pluggable strategies, each implements signal(state) -> buy|sell|hold.
  Pure and unit-testable; no I/O inside.
- engine/   — runs the loop in a background thread, talks to GUI via a
  thread-safe queue. NEVER touch tkinter widgets from the worker thread.
- gui/      — tkinter dashboard. Display only; no trading logic.
- backtest/ — historical simulator with fees, slippage, train/test split, and
  metrics reporting (Sharpe, drawdown, expectancy, win rate).
- risk/     — position sizing, daily-loss kill-switch, exposure limits.

## GUI layout (gui/dashboard.py)
- **Top bar**: Exchange, Symbol, Size $, Max loss $, Strategy picker, Dry Run
  checkbox, Start ▶, Stop ■, Restart ↺ (right side — stops then starts).
- **Left column**: Live Readouts (bot status ●, price, position, signal, day
  PnL, trade count, mode), Paper-Trading Scoreboard, Activity Log.
- **Right column**: Live matplotlib chart with SMA20 overlay.
  - Scroll wheel zooms in/out centred on cursor.
  - Double-click resets zoom to auto.
  - NavigationToolbar at chart bottom (zoom / pan / home / save). Home also
    resets the user-zoom flag.
  - Chart updates data in-place so zoom is preserved between ticks.
- **Bottom status bar**: live clock (day, date, time updated every second) and
  a short hint about zoom controls.
- **Symbol change**: editing the Symbol field while the bot is running triggers
  a 1.5 s debounced reload — clears chart data, stops bot, restarts on new
  symbol, and shows "⟳ Loading…" in the chart title during the transition.

## Tech constraints
- Python 3.10+. Libraries: ccxt, matplotlib, pandas, numpy. tkinter is stdlib.
- Avoid heavy/unnecessary dependencies.
- GUI updates ONLY on the main thread via a queue drained by after().
- All blocking network calls live in the worker thread, never the GUI thread.
- On any error, the bot HOLDS or STOPS — it never blindly trades.
- Chart line objects are updated in-place (set_data) — do NOT call ax.clear()
  on every tick; that destroys zoom state.

## Coding standards
- Type hints on public functions. Docstrings explain *why*, not just *what*.
- Small, testable functions. Strategies and risk logic have unit tests.

## Definition of done for any change
- [ ] Dry-run still the default; live mode still gated behind env keys.
- [ ] Backtest run with fees + slippage; out-of-sample results reported.
- [ ] Risk limits (daily loss, max position) still enforced.
- [ ] No secrets in code or logs.
- [ ] Honest comments — no implied guarantees of profit.
- [ ] Chart zoom state survives between ticks (no ax.clear() on update).
- [ ] Bot status indicator (● RUNNING / ● STOPPED) stays in sync.