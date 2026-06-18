"""Backtest smoke tests using synthetic data — no network required."""

from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from backtest.simulator import (
    BacktestResult,
    Trade,
    _compute_metrics,
    _simulate_slice,
    run_backtest,
)
from strategy.mean_reversion import MeanReversionStrategy
from strategy.volatility_filtered import VolatilityFilteredStrategy


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_ohlcv(n: int = 200, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    prices = [100.0]
    for _ in range(n - 1):
        prices.append(prices[-1] * (1 + rng.normal(0, 0.01)))

    base = datetime(2024, 1, 1)
    idx = pd.DatetimeIndex([base + timedelta(hours=i) for i in range(n)])
    return pd.DataFrame(
        {
            "open":   prices,
            "high":   [p * 1.002 for p in prices],
            "low":    [p * 0.998 for p in prices],
            "close":  prices,
            "volume": [1000.0] * n,
        },
        index=idx,
    )


# ---------------------------------------------------------------------------
# _compute_metrics unit tests
# ---------------------------------------------------------------------------

class TestComputeMetrics:
    def test_empty_trades_returns_zeros(self):
        m = _compute_metrics([], [0.0], num_days=10.0)
        assert m["total_pnl"] == 0.0
        assert m["num_trades"] == 0

    def test_all_winning_trades(self):
        trades = [
            Trade(100, 105, datetime.now(), datetime.now(), 1.0, 5.0, 0.05)
            for _ in range(10)
        ]
        m = _compute_metrics(trades, [0.0] + [i * 5.0 for i in range(1, 11)], 10.0)
        assert m["win_rate"] == 1.0
        assert m["total_pnl"] == pytest.approx(50.0)

    def test_mixed_trades_win_rate(self):
        wins  = [Trade(100, 105, datetime.now(), datetime.now(), 1.0,  5.0,  0.05)] * 3
        losses = [Trade(100, 95,  datetime.now(), datetime.now(), 1.0, -5.0, -0.05)] * 2
        trades = wins + losses
        equity = [0, 5, 10, 15, 10, 5]
        m = _compute_metrics(trades, equity, 10.0)
        assert abs(m["win_rate"] - 0.6) < 1e-9
        assert m["total_pnl"] == pytest.approx(5.0)

    def test_avg_daily_pnl(self):
        trades = [Trade(100, 110, datetime.now(), datetime.now(), 1.0, 10.0, 0.10)]
        m = _compute_metrics(trades, [0.0, 10.0], num_days=5.0)
        assert m["avg_daily_pnl"] == pytest.approx(2.0)


# ---------------------------------------------------------------------------
# _simulate_slice unit tests
# ---------------------------------------------------------------------------

class TestSimulateSlice:
    def test_no_trades_on_insufficient_history(self):
        strategy = MeanReversionStrategy(window=10)
        df = make_ohlcv(5)
        trades, equity = _simulate_slice(strategy, df, fees=0.001, slippage=0.0005, trade_size_usd=50)
        assert trades == []
        assert equity == [0.0]

    def test_fees_applied_on_every_trade(self):
        # Zero-fee vs with-fee: pnl should differ for the same price series.
        strategy = MeanReversionStrategy(window=10, buy_threshold=0.98, sell_threshold=1.01)
        df = make_ohlcv(200)

        t_no_fee, e_no_fee = _simulate_slice(strategy, df, fees=0.0, slippage=0.0, trade_size_usd=50)
        t_fee,    e_fee    = _simulate_slice(strategy, df, fees=0.001, slippage=0.0005, trade_size_usd=50)

        if len(t_no_fee) > 0 and len(t_fee) > 0:
            pnl_no_fee = sum(t.pnl for t in t_no_fee)
            pnl_fee    = sum(t.pnl for t in t_fee)
            assert pnl_fee <= pnl_no_fee + 1e-6   # fees must reduce (or not increase) PnL

    def test_equity_curve_length(self):
        strategy = MeanReversionStrategy(window=10)
        df = make_ohlcv(200)
        trades, equity = _simulate_slice(strategy, df, fees=0.001, slippage=0.0005, trade_size_usd=50)
        assert len(equity) == len(trades) + 1


# ---------------------------------------------------------------------------
# run_backtest integration tests
# ---------------------------------------------------------------------------

class TestRunBacktest:
    def test_smoke_mean_reversion(self):
        strategy = MeanReversionStrategy(window=10)
        df = make_ohlcv(200)
        result = run_backtest(strategy, df)
        assert isinstance(result, BacktestResult)
        assert isinstance(result.total_pnl, float)
        assert 0.0 <= result.win_rate <= 1.0
        assert result.num_trades >= 0

    def test_smoke_volatility_filtered(self):
        strategy = VolatilityFilteredStrategy(window=10)
        df = make_ohlcv(200)
        result = run_backtest(strategy, df)
        assert isinstance(result, BacktestResult)

    def test_fees_reduce_total_pnl(self):
        strategy = MeanReversionStrategy(window=10)
        df = make_ohlcv(200)
        r_no_fee = run_backtest(strategy, df, fees=0.0,   slippage=0.0)
        r_with_fee = run_backtest(strategy, df, fees=0.001, slippage=0.0005)
        if r_no_fee.num_trades > 0:
            assert r_with_fee.total_pnl <= r_no_fee.total_pnl + 1e-6

    def test_train_test_fields_present(self):
        strategy = MeanReversionStrategy(window=10)
        df = make_ohlcv(200)
        result = run_backtest(strategy, df, train_ratio=0.7)
        assert hasattr(result, "train_pnl")
        assert hasattr(result, "test_pnl")
        assert hasattr(result, "is_overfit")

    def test_overfit_flag_logic(self):
        strategy = MeanReversionStrategy(window=10)
        df = make_ohlcv(200)
        result = run_backtest(strategy, df)
        if result.train_pnl > 0 and result.test_pnl <= 0:
            assert result.is_overfit
        elif result.train_pnl <= 0:
            assert not result.is_overfit

    def test_warnings_list_is_always_present(self):
        strategy = MeanReversionStrategy(window=10)
        df = make_ohlcv(200)
        result = run_backtest(strategy, df)
        assert isinstance(result.warnings, list)

    def test_walk_forward_runs(self):
        strategy = MeanReversionStrategy(window=10)
        df = make_ohlcv(400)
        result = run_backtest(strategy, df, walk_forward=True)
        assert isinstance(result, BacktestResult)
