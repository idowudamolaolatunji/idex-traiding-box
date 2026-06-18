# iDex Trading Bot

A single-user desktop crypto trading bot for research and learning.
**NOT financial advice. Capital is at real risk when trading live.**

---

## Install

```bash
pip install -r requirements.txt
```

Python 3.10+ required. Tested on Windows/macOS/Linux.

---

## Run the GUI

```bash
python main.py
```

The bot launches in **dry-run (paper-trading) mode** and will not place real
orders until you:

1. Untick the **Dry Run** checkbox, AND
2. Have `EXCHANGE_API_KEY` and `EXCHANGE_API_SECRET` set in your environment.

If either condition is missing the bot refuses real orders and logs a warning.

---

## Run a backtest

```bash
# Default: BTC/USDT 1h, 1000 candles, both strategies, train/test split
python main.py --backtest

# Custom symbol + walk-forward validation
python main.py --backtest --symbol ETH/USDT --timeframe 4h --limit 2000 --walk-forward

# Different exchange
python main.py --backtest --exchange bybit --symbol BTC/USDT
```

The backtest fetches public OHLCV data (no API key needed), applies realistic
maker/taker fees (0.1 %) and slippage (0.05 %), splits data 70 % / 30 %
train/test, and reports:

- Total PnL, train PnL, **out-of-sample test PnL**
- Win rate, expectancy, Sharpe ratio, max drawdown
- Average daily PnL

A loud `*** WARNING` is printed if the strategy is profitable in-sample but
not out-of-sample — that is the overfit signal. Do not trade those parameters
live.

---

## Going live safely

1. **Start with months of dry-run.** Validate that the strategy's paper-trade
   results match the backtest OOS slice before risking real money.
2. Use **trade-only API keys** with withdrawals disabled. Never grant withdrawal
   permission to a bot.
3. Set environment variables (do not hard-code or paste them into config files):
   ```bash
   export EXCHANGE_API_KEY=your_key_here
   export EXCHANGE_API_SECRET=your_secret_here
   ```
4. Untick **Dry Run** in the GUI. The bot will warn you if keys are missing.
5. Start with the smallest position size your exchange allows.
6. Monitor the **Max daily loss** setting — the bot halts all trading for the
   day when that threshold is hit.

---

## Project structure

```
strategy/   — pluggable strategies (MeanReversion, VolatilityFiltered)
risk/       — position sizing, daily kill-switch, exposure limits
engine/     — background trading loop; talks to GUI via thread-safe queue
backtest/   — OHLCV simulator with fees, slippage, train/test split, metrics
gui/        — tkinter dashboard (display only, no trading logic)
tests/      — unit tests for strategies, risk, and backtest
main.py     — entry point (GUI or CLI backtest)
```

---

## Running the tests

```bash
pytest tests/ -v
```

All tests use synthetic data and run offline.

---

## Honest expectations

**Read this before risking any money.**

- A reliable $3/day from a simple mean-reversion bot is **unlikely**. The
  strategy earns nothing in trending markets (which crypto often is).
- Fees and slippage are real costs that erode small-move strategies fast.
  The backtest applies them; many online examples do not.
- Out-of-sample performance is almost always worse than in-sample. If the
  backtest shows an overfit warning, that strategy is not ready for live use.
- Most retail algorithmic traders lose money. This project is for learning
  how trading bots work — not for generating income.
- Past backtest results do not predict future performance.
- This software is provided as-is with no warranty. You alone are responsible
  for any trading losses.

---

## Strategies

### MeanReversion
Buys when price dips a configurable threshold below a simple moving average;
sells on a take-profit or stop-loss trigger. Works in range-bound markets,
fails in trending ones.

### VolatilityFiltered (MeanReversion + vol band)
Same as above, but only opens new positions when recent return volatility is
inside a sane band — avoids entering dead markets (fees eat micro-moves) or
chaotic markets (mean reversion invalid). **Does not block exits**, so
stop-losses still fire normally.

Neither strategy has a proven edge on all market regimes. Use the backtest
to check whether either strategy had a positive out-of-sample result on your
specific exchange, symbol, and time period — and treat even that with scepticism.
