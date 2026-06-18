"""Unit tests for strategy layer. All tests are deterministic given a price series."""

import random
import pytest
from strategy.base import TradingState
from strategy.mean_reversion import MeanReversionStrategy
from strategy.volatility_filtered import VolatilityFilteredStrategy


def state(prices, position=0.0, entry_price=0.0):
    return TradingState(prices=prices, position=position, entry_price=entry_price)


# ---------------------------------------------------------------------------
# MeanReversionStrategy
# ---------------------------------------------------------------------------

class TestMeanReversion:
    def test_hold_before_enough_history(self):
        s = MeanReversionStrategy(window=20)
        assert s.signal(state([100.0] * 5)) == "hold"

    def test_buy_on_dip_below_sma(self):
        # window=5, SMA of [100,100,100,100,96] = 99.2
        # buy_threshold=0.98 → 99.2 * 0.98 = 97.216 → price 96 < 97.216 → buy
        s = MeanReversionStrategy(window=5, buy_threshold=0.98)
        prices = [100.0] * 5 + [96.0]
        assert s.signal(state(prices)) == "buy"

    def test_hold_when_price_not_low_enough(self):
        # price == SMA — not below threshold
        s = MeanReversionStrategy(window=5, buy_threshold=0.98)
        prices = [100.0] * 6
        assert s.signal(state(prices)) == "hold"

    def test_no_buy_when_already_long(self):
        s = MeanReversionStrategy(window=5, buy_threshold=0.98)
        prices = [100.0] * 5 + [96.0]
        # position is open — should return hold or sell, never buy
        sig = s.signal(state(prices, position=0.5, entry_price=97.0))
        assert sig != "buy"

    def test_sell_on_take_profit(self):
        # entry=99, sell_threshold=1.01 → target=99.99; price=100.0 ≥ 99.99
        s = MeanReversionStrategy(window=5, sell_threshold=1.01)
        prices = [100.0] * 6
        assert s.signal(state(prices, position=1.0, entry_price=99.0)) == "sell"

    def test_sell_on_stop_loss(self):
        # entry=100, stop_loss=0.97 → floor=97.0; price=96.0 ≤ 97.0
        s = MeanReversionStrategy(window=5, stop_loss=0.97)
        prices = [100.0] * 5 + [96.0]
        assert s.signal(state(prices, position=1.0, entry_price=100.0)) == "sell"

    def test_hold_while_in_position_no_exit_triggered(self):
        # entry=100, sell_threshold=1.05 (need 5% gain), stop_loss=0.95 (5% drop)
        # price=100 → no trigger
        s = MeanReversionStrategy(window=5, sell_threshold=1.05, stop_loss=0.95)
        prices = [100.0] * 6
        assert s.signal(state(prices, position=1.0, entry_price=100.0)) == "hold"

    def test_min_history_equals_window_plus_one(self):
        s = MeanReversionStrategy(window=15)
        assert s.min_history == 16

    def test_name_contains_window(self):
        s = MeanReversionStrategy(window=30)
        assert "30" in s.name


# ---------------------------------------------------------------------------
# VolatilityFilteredStrategy
# ---------------------------------------------------------------------------

class TestVolatilityFiltered:
    def test_hold_before_enough_history(self):
        s = VolatilityFilteredStrategy(window=5, vol_window=10)
        assert s.signal(state([100.0] * 5)) == "hold"

    def test_hold_in_dead_flat_market(self):
        # std(returns) ≈ 0 < min_vol=0.01 → skip entry
        s = VolatilityFilteredStrategy(
            window=5, vol_window=5, min_vol=0.01, max_vol=0.05
        )
        prices = [100.0] * 20
        assert s.signal(state(prices)) == "hold"

    def test_hold_in_chaotic_high_vol_market(self):
        # Alternating 100/80 produces massive vol > max_vol=0.01
        s = VolatilityFilteredStrategy(
            window=5, vol_window=5, min_vol=0.001, max_vol=0.01
        )
        prices = [100.0 if i % 2 == 0 else 80.0 for i in range(20)]
        assert s.signal(state(prices)) == "hold"

    def test_exits_still_fire_when_vol_out_of_band(self):
        # Even with flat (zero-vol) prices an existing position should still exit
        s = VolatilityFilteredStrategy(
            window=5, vol_window=5, min_vol=0.01, max_vol=0.05,
            sell_threshold=1.01,
        )
        # price=100 on entry 99 → take profit fires
        prices = [100.0] * 20
        sig = s.signal(state(prices, position=1.0, entry_price=99.0))
        assert sig == "sell"

    def test_min_history_covers_both_windows(self):
        s = VolatilityFilteredStrategy(window=10, vol_window=15)
        assert s.min_history >= 15 + 1
        assert s.min_history >= 10 + 1

    def test_name_contains_vol_bounds(self):
        s = VolatilityFilteredStrategy(min_vol=0.002, max_vol=0.05)
        assert "0.002" in s.name
        assert "0.05" in s.name
