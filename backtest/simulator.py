"""
Backtest simulator with realistic cost modelling and out-of-sample reporting.

Design principles (from CLAUDE.md):
- Fees AND slippage are always applied — a strategy profitable only at zero
  cost is worthless.
- Train/test split: parameters must be tuned on the train slice only. The
  test slice is touched exactly once and reported as out-of-sample performance.
- If a strategy is profitable in-sample but not out-of-sample the result is
  labelled IS_OVERFIT and a loud warning is printed. Do not go live in that case.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from strategy.base import Strategy, TradingState


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class Trade:
    entry_price: float
    exit_price: float
    entry_time: datetime
    exit_time: datetime
    quantity: float
    pnl: float      # after fees and slippage
    pnl_pct: float  # (exit - entry) / entry


@dataclass
class BacktestResult:
    total_pnl: float
    win_rate: float
    expectancy: float        # mean PnL per closed trade
    sharpe_ratio: float      # annualised, per-trade approximation
    max_drawdown: float      # fraction, e.g. 0.15 = 15 %
    num_trades: int
    avg_daily_pnl: float
    train_pnl: float
    test_pnl: float
    is_overfit: bool         # profitable in-sample, not out-of-sample
    trades: list[Trade] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def print_report(self, label: str = "Backtest") -> None:
        print(f"\n{'=' * 60}")
        print(f"  {label}")
        print(f"{'=' * 60}")
        print(f"  Total PnL:        ${self.total_pnl:>10.2f}")
        print(f"  Train PnL:        ${self.train_pnl:>10.2f}")
        print(f"  Test PnL (OOS):   ${self.test_pnl:>10.2f}  ← out-of-sample")
        print(f"  Trades:           {self.num_trades:>10d}")
        print(f"  Win rate:         {self.win_rate * 100:>9.1f} %")
        print(f"  Expectancy:       ${self.expectancy:>10.4f} / trade")
        print(f"  Sharpe (approx):  {self.sharpe_ratio:>10.3f}")
        print(f"  Max drawdown:     {self.max_drawdown * 100:>9.2f} %")
        print(f"  Avg daily PnL:    ${self.avg_daily_pnl:>10.4f}")
        if self.warnings:
            print()
            for w in self.warnings:
                print(f"  *** WARNING: {w}")
        print(f"{'=' * 60}\n")


# ---------------------------------------------------------------------------
# Data fetching
# ---------------------------------------------------------------------------

def fetch_ohlcv(
    exchange_id: str = "binance",
    symbol: str = "BTC/USDT",
    timeframe: str = "1h",
    limit: int = 1000,
) -> pd.DataFrame:
    """
    Fetch OHLCV candles from a public exchange endpoint via ccxt.
    No API keys required — public market data only.
    """
    try:
        import ccxt
    except ImportError as exc:
        raise RuntimeError("ccxt not installed — run: pip install ccxt") from exc

    exchange_class = getattr(ccxt, exchange_id)
    exchange = exchange_class({"enableRateLimit": True})

    raw = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
    df = pd.DataFrame(raw, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms")
    df.set_index("timestamp", inplace=True)
    return df


# ---------------------------------------------------------------------------
# Simulation core
# ---------------------------------------------------------------------------

def _simulate_slice(
    strategy: Strategy,
    df: pd.DataFrame,
    fees: float,
    slippage: float,
    trade_size_usd: float,
) -> tuple[list[Trade], list[float]]:
    """
    Simulate strategy on a single DataFrame slice.

    Fee + slippage model:
    - Buy:  effective cost = price * (1 + slippage) * (1 + fees)
    - Sell: effective proceeds = price * (1 - slippage) * (1 - fees)

    Returns (trades, equity_curve) where equity_curve[0] = 0 and each
    subsequent entry is the cumulative PnL after the nth closed trade.
    """
    prices = df["close"].tolist()
    trades: list[Trade] = []
    equity: list[float] = [0.0]

    position: float = 0.0
    entry_price: float = 0.0
    entry_time = None

    for i in range(len(prices)):
        state = TradingState(
            prices=prices[: i + 1],
            position=position,
            entry_price=entry_price,
            timestamp=df.index[i],
        )
        sig = strategy.signal(state)
        price = prices[i]

        if sig == "buy" and position == 0:
            cost_basis = price * (1 + slippage) * (1 + fees)
            quantity = trade_size_usd / cost_basis
            position = quantity
            entry_price = cost_basis
            entry_time = df.index[i]

        elif sig == "sell" and position > 0:
            proceeds = price * (1 - slippage) * (1 - fees)
            pnl = (proceeds - entry_price) * position
            pnl_pct = (proceeds - entry_price) / max(entry_price, 1e-12)

            trades.append(
                Trade(
                    entry_price=entry_price,
                    exit_price=proceeds,
                    entry_time=entry_time,
                    exit_time=df.index[i],
                    quantity=position,
                    pnl=pnl,
                    pnl_pct=pnl_pct,
                )
            )
            equity.append(equity[-1] + pnl)
            position = 0.0
            entry_price = 0.0
            entry_time = None

    return trades, equity


def _compute_metrics(
    trades: list[Trade],
    equity: list[float],
    num_days: float,
) -> dict:
    if not trades:
        return dict(
            total_pnl=0.0,
            win_rate=0.0,
            expectancy=0.0,
            sharpe_ratio=0.0,
            max_drawdown=0.0,
            num_trades=0,
            avg_daily_pnl=0.0,
        )

    pnls = np.array([t.pnl for t in trades])
    pnl_pcts = np.array([t.pnl_pct for t in trades])

    total_pnl = float(pnls.sum())
    win_rate = float((pnls > 0).mean())
    expectancy = float(pnls.mean())

    # Sharpe on per-trade percentage returns, annualised assuming 252 trade days.
    # This is a rough approximation; real Sharpe needs daily returns.
    if len(pnl_pcts) > 1 and pnl_pcts.std() > 0:
        sharpe = float((pnl_pcts.mean() / pnl_pcts.std()) * np.sqrt(252))
    else:
        sharpe = 0.0

    # Max drawdown on the equity curve at trade-close resolution.
    eq = np.array(equity)
    running_max = np.maximum.accumulate(eq)
    drawdowns = (running_max - eq) / (np.abs(running_max) + 1e-10)
    max_dd = float(drawdowns.max()) if len(drawdowns) > 0 else 0.0

    avg_daily_pnl = total_pnl / max(num_days, 1.0)

    return dict(
        total_pnl=total_pnl,
        win_rate=win_rate,
        expectancy=expectancy,
        sharpe_ratio=sharpe,
        max_drawdown=max_dd,
        num_trades=len(trades),
        avg_daily_pnl=avg_daily_pnl,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def run_backtest(
    strategy: Strategy,
    df: pd.DataFrame,
    fees: float = 0.001,
    slippage: float = 0.0005,
    train_ratio: float = 0.7,
    trade_size_usd: float = 50.0,
    walk_forward: bool = False,
) -> BacktestResult:
    """
    Run a train/test backtest.

    The train slice is for inspection only; the test slice is the out-of-sample
    number that matters. If the strategy is profitable on train but not on test,
    is_overfit=True is set and a warning is emitted. Do not trade that live.

    walk_forward=True runs three sequential folds and reports the average
    out-of-sample result, giving a more robust read on generalisation.
    """
    warnings: list[str] = []

    if walk_forward:
        return _run_walk_forward(strategy, df, fees, slippage, train_ratio, trade_size_usd)

    n = len(df)
    split = int(n * train_ratio)

    df_train = df.iloc[:split]
    df_test = df.iloc[split:]

    if len(df_train) < strategy.min_history or len(df_test) < strategy.min_history:
        warnings.append("Insufficient data for reliable results — fetch more history.")

    def _days(frame: pd.DataFrame) -> float:
        if len(frame) < 2:
            return 1.0
        return max((frame.index[-1] - frame.index[0]).total_seconds() / 86400, 1.0)

    train_trades, train_eq = _simulate_slice(strategy, df_train, fees, slippage, trade_size_usd)
    test_trades, test_eq = _simulate_slice(strategy, df_test, fees, slippage, trade_size_usd)
    all_trades = train_trades + test_trades

    # Combine equity curves
    combined_eq = list(train_eq)
    for v in test_eq[1:]:
        combined_eq.append(combined_eq[-1] + (v - test_eq[0]))

    train_m = _compute_metrics(train_trades, train_eq, _days(df_train))
    test_m = _compute_metrics(test_trades, test_eq, _days(df_test))
    all_m = _compute_metrics(all_trades, combined_eq, _days(df))

    train_pnl = train_m["total_pnl"]
    test_pnl = test_m["total_pnl"]
    is_overfit = train_pnl > 0 and test_pnl <= 0

    if is_overfit:
        warnings.append(
            "Strategy is profitable IN-SAMPLE but NOT out-of-sample. "
            "This is likely overfitting — do NOT go live with these parameters."
        )
    if all_m["num_trades"] < 10:
        warnings.append(
            f"Only {all_m['num_trades']} trades total — results are not statistically meaningful."
        )
    if all_m["sharpe_ratio"] < 0.5 and all_m["num_trades"] >= 10:
        warnings.append(
            f"Sharpe ratio is {all_m['sharpe_ratio']:.2f} (low). "
            "Risk-adjusted returns are poor."
        )

    return BacktestResult(
        total_pnl=all_m["total_pnl"],
        win_rate=all_m["win_rate"],
        expectancy=all_m["expectancy"],
        sharpe_ratio=all_m["sharpe_ratio"],
        max_drawdown=all_m["max_drawdown"],
        num_trades=all_m["num_trades"],
        avg_daily_pnl=all_m["avg_daily_pnl"],
        train_pnl=train_pnl,
        test_pnl=test_pnl,
        is_overfit=is_overfit,
        trades=all_trades,
        warnings=warnings,
    )


def _run_walk_forward(
    strategy: Strategy,
    df: pd.DataFrame,
    fees: float,
    slippage: float,
    train_ratio: float,
    trade_size_usd: float,
    folds: int = 3,
) -> BacktestResult:
    """
    Walk-forward validation: expand the training window fold by fold and
    test on the next unseen slice. This gives a more honest generalisation
    estimate than a single split.
    """
    fold_size = len(df) // (folds + 1)
    fold_results: list[dict] = []
    all_test_trades: list[Trade] = []

    for i in range(1, folds + 1):
        train_end = fold_size * i
        test_end = fold_size * (i + 1)
        df_train = df.iloc[:train_end]
        df_test = df.iloc[train_end:test_end]
        if len(df_test) < strategy.min_history:
            continue
        test_trades, test_eq = _simulate_slice(strategy, df_test, fees, slippage, trade_size_usd)
        num_days = max((df_test.index[-1] - df_test.index[0]).total_seconds() / 86400, 1.0)
        fold_results.append(_compute_metrics(test_trades, test_eq, num_days))
        all_test_trades.extend(test_trades)

    if not fold_results:
        return BacktestResult(
            total_pnl=0.0, win_rate=0.0, expectancy=0.0, sharpe_ratio=0.0,
            max_drawdown=0.0, num_trades=0, avg_daily_pnl=0.0,
            train_pnl=0.0, test_pnl=0.0, is_overfit=False,
            warnings=["Walk-forward produced no results — fetch more data."],
        )

    avg_test_pnl = float(np.mean([r["total_pnl"] for r in fold_results]))
    avg_sharpe = float(np.mean([r["sharpe_ratio"] for r in fold_results]))
    avg_wr = float(np.mean([r["win_rate"] for r in fold_results]))
    avg_dd = float(np.max([r["max_drawdown"] for r in fold_results]))
    total_trades = sum(r["num_trades"] for r in fold_results)
    avg_daily = float(np.mean([r["avg_daily_pnl"] for r in fold_results]))

    warnings = ["Walk-forward results — train PnL not applicable (reported as 0)."]
    if avg_test_pnl <= 0:
        warnings.append("Average walk-forward out-of-sample PnL is negative. Do not trade live.")

    return BacktestResult(
        total_pnl=avg_test_pnl * folds,
        win_rate=avg_wr,
        expectancy=float(np.mean([t.pnl for t in all_test_trades])) if all_test_trades else 0.0,
        sharpe_ratio=avg_sharpe,
        max_drawdown=avg_dd,
        num_trades=total_trades,
        avg_daily_pnl=avg_daily,
        train_pnl=0.0,
        test_pnl=avg_test_pnl,
        is_overfit=False,
        trades=all_test_trades,
        warnings=warnings,
    )
