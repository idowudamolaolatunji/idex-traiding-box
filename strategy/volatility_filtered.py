from typing import Literal

import numpy as np

from .base import Strategy, TradingState
from .mean_reversion import MeanReversionStrategy


class VolatilityFilteredStrategy(Strategy):
    """
    MeanReversion that skips entries when recent volatility is outside a sane band.

    Why: dead markets (vol too low) produce micro-moves that fees consume entirely.
    Chaotic / strongly trending markets (vol too high) invalidate the mean-reversion
    premise. The vol filter sits between entry candidates; exits are never blocked
    so stop-losses and take-profits still fire normally.

    Parameters
    ----------
    window, buy_threshold, sell_threshold, stop_loss : same as MeanReversionStrategy
    vol_window : bars used to compute rolling returns std-dev
    min_vol    : skip entry if std-dev of returns < this (dead market)
    max_vol    : skip entry if std-dev of returns > this (chaotic/trending)
    """

    def __init__(
        self,
        window: int = 20,
        buy_threshold: float = 0.98,
        sell_threshold: float = 1.01,
        stop_loss: float = 0.97,
        vol_window: int = 10,
        min_vol: float = 0.002,
        max_vol: float = 0.05,
    ) -> None:
        self._base = MeanReversionStrategy(window, buy_threshold, sell_threshold, stop_loss)
        self.vol_window = vol_window
        self.min_vol = min_vol
        self.max_vol = max_vol

    @property
    def name(self) -> str:
        return (
            f"VolFiltered(w={self._base.window}, "
            f"vol=[{self.min_vol:.3f},{self.max_vol:.3f}])"
        )

    @property
    def min_history(self) -> int:
        return max(self._base.min_history, self.vol_window + 1)

    def _recent_volatility(self, prices: list[float]) -> float:
        arr = np.array(prices[-self.vol_window :])
        returns = np.diff(arr) / (arr[:-1] + 1e-12)
        return float(np.std(returns))

    def signal(self, state: TradingState) -> Literal["buy", "sell", "hold"]:
        if len(state.prices) < self.min_history:
            return "hold"

        # Always honour exits so stop-losses and take-profits still fire.
        if state.is_long:
            return self._base.signal(state)

        # For new entries only: check volatility is in the sane band.
        vol = self._recent_volatility(state.prices)
        if vol < self.min_vol or vol > self.max_vol:
            return "hold"

        return self._base.signal(state)
