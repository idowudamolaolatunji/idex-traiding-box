from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal


@dataclass
class TradingState:
    """Snapshot of market and position state passed to every strategy signal() call."""
    prices: list[float]   # recent close prices, oldest first, newest last
    position: float       # units currently held (0 = flat)
    entry_price: float    # effective cost basis per unit; 0.0 when flat
    timestamp: datetime = field(default_factory=datetime.now)

    @property
    def is_long(self) -> bool:
        return self.position > 0


class Strategy(ABC):
    """
    Base class for all trading strategies.

    Strategies must be pure: no I/O, no network calls, fully deterministic
    given the same state. This keeps them unit-testable and backtest-safe.
    """

    @abstractmethod
    def signal(self, state: TradingState) -> Literal["buy", "sell", "hold"]:
        """Return a trading signal given current market state."""
        ...

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable strategy identifier."""
        ...

    @property
    @abstractmethod
    def min_history(self) -> int:
        """Minimum number of price bars required before this strategy can signal."""
        ...

    def __str__(self) -> str:
        return self.name
