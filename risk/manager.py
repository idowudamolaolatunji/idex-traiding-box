from dataclasses import dataclass
from datetime import date


@dataclass
class RiskConfig:
    account_balance: float          # USD — used for fraction-based sizing
    position_fraction: float = 0.10 # max fraction of balance per trade
    max_position_usd: float = 100.0  # hard USD cap per trade
    daily_loss_limit: float = 20.0   # halt all trading once day PnL < -limit
    max_open_positions: int = 1      # single-position bot


class RiskManager:
    """
    Enforces all risk controls. Called on EVERY tick before the strategy.
    Never bypassed — not even when the strategy has high confidence.

    Design: position sizing, daily kill-switch, and open-position cap are
    orthogonal checks, all of which must pass before a trade is opened.
    """

    def __init__(self, config: RiskConfig) -> None:
        self._cfg = config
        self._daily_pnl: float = 0.0
        self._open_positions: int = 0
        self._day: date = date.today()
        self._killed: bool = False

    # --- State ---

    @property
    def daily_pnl(self) -> float:
        return self._daily_pnl

    @property
    def is_killed(self) -> bool:
        """True when the daily loss limit has been breached for today."""
        return self._killed

    @property
    def open_positions(self) -> int:
        return self._open_positions

    # --- Day reset ---

    def reset_if_new_day(self) -> None:
        """Call at the start of every tick; resets counters on a calendar day roll."""
        today = date.today()
        if today != self._day:
            self._daily_pnl = 0.0
            self._killed = False
            self._day = today

    # --- Trade gates ---

    def can_open_trade(self) -> tuple[bool, str]:
        """Returns (allowed, reason). Call before opening any position."""
        self.reset_if_new_day()
        if self._killed:
            return False, "Daily loss limit breached — trading halted for today"
        if self._open_positions >= self._cfg.max_open_positions:
            return False, f"Max open positions ({self._cfg.max_open_positions}) already reached"
        return True, ""

    def can_close_trade(self) -> tuple[bool, str]:
        """Returns (allowed, reason). Call before closing a position."""
        if self._open_positions <= 0:
            return False, "No open position to close"
        return True, ""

    # --- Sizing ---

    def position_size_usd(self) -> float:
        """USD to allocate to the next trade (respects both fraction and hard cap)."""
        fraction_sized = self._cfg.account_balance * self._cfg.position_fraction
        return min(fraction_sized, self._cfg.max_position_usd)

    def position_size_units(self, price: float) -> float:
        """Asset units to buy given current price."""
        if price <= 0:
            return 0.0
        return self.position_size_usd() / price

    # --- Recording ---

    def record_trade_opened(self) -> None:
        self._open_positions += 1

    def record_trade_closed(self, pnl: float) -> None:
        """Record a closed trade's PnL and trigger kill-switch if limit is breached."""
        self._open_positions = max(0, self._open_positions - 1)
        self._daily_pnl += pnl
        if self._daily_pnl <= -self._cfg.daily_loss_limit:
            self._killed = True

    def summary(self) -> dict:
        return {
            "daily_pnl": self._daily_pnl,
            "is_killed": self._killed,
            "open_positions": self._open_positions,
            "daily_loss_limit": self._cfg.daily_loss_limit,
            "position_size_usd": self.position_size_usd(),
        }
