from typing import Literal

import numpy as np

from .base import Strategy, TradingState


class MeanReversionStrategy(Strategy):
    """
    Buy when price dips a threshold below its simple moving average; sell on bounce.

    Why this works (when it works): in range-bound markets overshoots are
    temporary and prices revert toward the mean. It fails badly in trending
    markets — validate with out-of-sample backtests before trusting it live.

    Parameters
    ----------
    window         : SMA lookback period (bars)
    buy_threshold  : fraction below SMA that triggers a buy (e.g. 0.98 = 2% below)
    sell_threshold : fraction above entry price that triggers a take-profit sell
    stop_loss      : fraction below entry price that triggers a stop-loss sell
    """

    def __init__(
        self,
        window: int = 20,
        buy_threshold: float = 0.98,
        sell_threshold: float = 1.01,
        stop_loss: float = 0.97,
    ) -> None:
        self.window = window
        self.buy_threshold = buy_threshold
        self.sell_threshold = sell_threshold
        self.stop_loss = stop_loss

    @property
    def name(self) -> str:
        return (
            f"MeanReversion(w={self.window}, "
            f"buy={self.buy_threshold}, sell={self.sell_threshold})"
        )

    @property
    def min_history(self) -> int:
        return self.window + 1

    def signal(self, state: TradingState) -> Literal["buy", "sell", "hold"]:
        if len(state.prices) < self.min_history:
            return "hold"

        price = state.prices[-1]
        sma = float(np.mean(state.prices[-self.window :]))

        if state.is_long:
            if state.entry_price > 0:
                if price >= state.entry_price * self.sell_threshold:
                    return "sell"
                if price <= state.entry_price * self.stop_loss:
                    return "sell"
            return "hold"

        # Flat — look for entry
        if price < sma * self.buy_threshold:
            return "buy"
        return "hold"
