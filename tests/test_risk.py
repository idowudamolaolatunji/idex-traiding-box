"""Unit tests for the risk layer."""

import pytest
from risk.manager import RiskConfig, RiskManager


def make_risk(
    balance=1000.0,
    pos_frac=0.10,
    max_pos=100.0,
    daily_limit=20.0,
    max_open=1,
) -> RiskManager:
    cfg = RiskConfig(
        account_balance=balance,
        position_fraction=pos_frac,
        max_position_usd=max_pos,
        daily_loss_limit=daily_limit,
        max_open_positions=max_open,
    )
    return RiskManager(cfg)


class TestRiskManager:
    def test_can_open_initially(self):
        rm = make_risk()
        ok, reason = rm.can_open_trade()
        assert ok
        assert reason == ""

    def test_cannot_close_when_flat(self):
        rm = make_risk()
        ok, reason = rm.can_close_trade()
        assert not ok
        assert reason != ""

    # --- Kill-switch ---

    def test_kill_switch_fires_when_limit_breached(self):
        rm = make_risk(daily_limit=20.0)
        rm.record_trade_opened()
        rm.record_trade_closed(-25.0)   # exceeds $20 limit
        assert rm.is_killed

    def test_kill_switch_fires_at_exact_limit(self):
        rm = make_risk(daily_limit=20.0)
        rm.record_trade_opened()
        rm.record_trade_closed(-20.0)   # equals limit → triggered
        assert rm.is_killed

    def test_kill_switch_does_not_fire_below_limit(self):
        rm = make_risk(daily_limit=20.0)
        rm.record_trade_opened()
        rm.record_trade_closed(-15.0)
        assert not rm.is_killed

    def test_killed_blocks_new_trades(self):
        rm = make_risk(daily_limit=10.0)
        rm.record_trade_opened()
        rm.record_trade_closed(-15.0)
        ok, reason = rm.can_open_trade()
        assert not ok
        assert len(reason) > 0

    def test_kill_switch_accumulates_across_trades(self):
        rm = make_risk(daily_limit=20.0)
        rm.record_trade_opened()
        rm.record_trade_closed(-12.0)   # daily = -12, not killed
        assert not rm.is_killed
        rm.record_trade_opened()
        rm.record_trade_closed(-10.0)   # daily = -22, now killed
        assert rm.is_killed

    # --- Sizing ---

    def test_position_size_fraction_based(self):
        rm = make_risk(balance=1000.0, pos_frac=0.10, max_pos=500.0)
        assert abs(rm.position_size_usd() - 100.0) < 0.01

    def test_position_size_capped_by_max(self):
        rm = make_risk(balance=10_000.0, pos_frac=0.50, max_pos=100.0)
        assert rm.position_size_usd() <= 100.0

    def test_position_size_units(self):
        rm = make_risk(balance=1000.0, pos_frac=0.10, max_pos=500.0)
        units = rm.position_size_units(price=50_000.0)
        assert abs(units - 100.0 / 50_000.0) < 1e-8

    def test_position_size_units_zero_price(self):
        rm = make_risk()
        assert rm.position_size_units(0.0) == 0.0

    # --- Open position cap ---

    def test_max_one_open_position(self):
        rm = make_risk(max_open=1)
        rm.record_trade_opened()
        ok, _ = rm.can_open_trade()
        assert not ok

    def test_can_reopen_after_close(self):
        rm = make_risk(max_open=1)
        rm.record_trade_opened()
        rm.record_trade_closed(5.0)
        ok, _ = rm.can_open_trade()
        assert ok

    # --- Daily PnL tracking ---

    def test_daily_pnl_accumulates(self):
        rm = make_risk()
        rm.record_trade_opened()
        rm.record_trade_closed(10.0)
        rm.record_trade_opened()
        rm.record_trade_closed(-3.0)
        assert abs(rm.daily_pnl - 7.0) < 1e-9

    def test_summary_keys_present(self):
        rm = make_risk()
        keys = rm.summary()
        for k in ("daily_pnl", "is_killed", "open_positions",
                   "daily_loss_limit", "position_size_usd"):
            assert k in keys
