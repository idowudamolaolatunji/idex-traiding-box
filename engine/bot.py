from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from datetime import datetime
from queue import Queue

from risk.manager import RiskConfig, RiskManager
from strategy.base import Strategy, TradingState
from .events import BotEvent


@dataclass
class BotConfig:
    exchange_id: str = "binance"
    symbol: str = "BTC/USDT"
    poll_interval: float = 5.0      # seconds between price polls
    dry_run: bool = True            # MUST default to True
    trade_size_usd: float = 50.0
    account_balance: float = 1000.0
    daily_loss_limit: float = 20.0
    max_position_usd: float = 50.0


class TradingBot:
    """
    Runs the trading loop in a background daemon thread.

    Thread safety: the bot NEVER touches tkinter widgets directly.
    All GUI communication is via event_queue (thread-safe Queue.put).
    The GUI drains this queue on the main thread via after().

    Safety invariants (enforced here, not just documented):
    - dry_run is forced True at construction if API keys are absent.
    - Any uncaught exception halts the tick and pauses 30 s; it never
      trades blindly after an error.
    - Risk checks run on every tick before the strategy is consulted.
    """

    def __init__(
        self,
        config: BotConfig,
        strategy: Strategy,
        event_queue: Queue,
    ) -> None:
        self._cfg = config
        self._strategy = strategy
        self._queue = event_queue
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._position: float = 0.0
        self._entry_price: float = 0.0
        self._price_history: list[float] = []
        self._trade_count: int = 0
        self._session_pnl: float = 0.0

        risk_cfg = RiskConfig(
            account_balance=config.account_balance,
            max_position_usd=config.max_position_usd,
            daily_loss_limit=config.daily_loss_limit,
        )
        self._risk = RiskManager(risk_cfg)
        self._exchange = self._build_exchange()

    # --- Lifecycle ---

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, daemon=True, name="bot-worker"
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    # --- Internal ---

    def _build_exchange(self):
        try:
            import ccxt
        except ImportError:
            self._emit("log", message="ERROR: ccxt not installed. Run: pip install ccxt")
            raise

        key = os.environ.get("EXCHANGE_API_KEY", "")
        secret = os.environ.get("EXCHANGE_API_SECRET", "")

        params: dict = {"enableRateLimit": True}

        if not self._cfg.dry_run:
            if key and secret:
                params["apiKey"] = key
                params["secret"] = secret
            else:
                # Keys absent — force dry-run; never place real orders silently
                self._cfg = BotConfig(
                    **{**self._cfg.__dict__, "dry_run": True}
                )
                self._emit(
                    "log",
                    message=(
                        "WARNING: Live mode requested but EXCHANGE_API_KEY / "
                        "EXCHANGE_API_SECRET not set. Switching to dry-run."
                    ),
                )

        exchange_class = getattr(ccxt, self._cfg.exchange_id)
        return exchange_class(params)

    def _emit(self, event_type: str, **kwargs) -> None:
        self._queue.put(BotEvent(type=event_type, data=kwargs))

    def _log(self, message: str) -> None:
        self._emit("log", message=message)

    def _run_loop(self) -> None:
        mode = "DRY RUN" if self._cfg.dry_run else "LIVE — REAL ORDERS"
        self._log(f"Bot started [{mode}]  strategy={self._strategy.name}  symbol={self._cfg.symbol}")

        while not self._stop_event.is_set():
            try:
                self._tick()
            except Exception as exc:
                self._log(f"ERROR in tick: {exc} — position unchanged, pausing 30 s")
                self._stop_event.wait(30)
                continue

            self._stop_event.wait(self._cfg.poll_interval)

        self._log("Bot stopped.")

    def _tick(self) -> None:
        self._risk.reset_if_new_day()

        ticker = self._exchange.fetch_ticker(self._cfg.symbol)
        price = float(ticker["last"])

        self._price_history.append(price)
        max_needed = self._strategy.min_history + 60
        if len(self._price_history) > max_needed:
            self._price_history = self._price_history[-max_needed:]

        self._emit(
            "price",
            price=price,
            symbol=self._cfg.symbol,
            timestamp=datetime.now().isoformat(),
        )

        if self._risk.is_killed:
            self._emit("status", message="Kill-switch active — no new trades today.")
            self._emit_pnl(price)
            return

        state = TradingState(
            prices=list(self._price_history),
            position=self._position,
            entry_price=self._entry_price,
        )
        sig = self._strategy.signal(state)
        self._emit("signal", signal=sig, price=price)

        if sig == "buy" and self._position == 0:
            ok, reason = self._risk.can_open_trade()
            if ok:
                self._open_position(price)
            else:
                self._log(f"Buy blocked: {reason}")

        elif sig == "sell" and self._position > 0:
            ok, reason = self._risk.can_close_trade()
            if ok:
                self._close_position(price)
            else:
                self._log(f"Sell blocked: {reason}")

        self._emit_pnl(price)

    def _emit_pnl(self, price: float) -> None:
        unrealized = (price - self._entry_price) * self._position if self._position > 0 else 0.0
        self._emit(
            "pnl",
            session_pnl=self._session_pnl,
            daily_pnl=self._risk.daily_pnl,
            trade_count=self._trade_count,
            position=self._position,
            entry_price=self._entry_price,
            unrealized=unrealized,
        )

    def _open_position(self, price: float) -> None:
        size = self._risk.position_size_units(price)
        if size <= 0:
            self._log("Position size is 0 — skipping buy.")
            return

        if self._cfg.dry_run:
            self._position = size
            self._entry_price = price
            self._risk.record_trade_opened()
            cost = size * price
            self._log(
                f"[DRY-RUN] BUY  {size:.6f} {self._cfg.symbol} "
                f"@ {price:.4f}  (${cost:.2f})"
            )
        else:
            try:
                import ccxt
                order = self._exchange.create_market_buy_order(self._cfg.symbol, size)
                self._position = size
                self._entry_price = float(order.get("average") or price)
                self._risk.record_trade_opened()
                self._log(f"[LIVE] BUY order {order.get('id', '?')} filled")
            except Exception as exc:
                self._log(f"BUY order failed: {exc} — position unchanged")

    def _close_position(self, price: float) -> None:
        size = self._position

        if self._cfg.dry_run:
            pnl = (price - self._entry_price) * size
            self._position = 0.0
            self._entry_price = 0.0
            self._session_pnl += pnl
            self._trade_count += 1
            self._risk.record_trade_closed(pnl)
            self._log(
                f"[DRY-RUN] SELL {size:.6f} @ {price:.4f} — "
                f"PnL ${pnl:+.2f}  session ${self._session_pnl:+.2f}"
            )
        else:
            try:
                order = self._exchange.create_market_sell_order(self._cfg.symbol, size)
                exit_price = float(order.get("average") or price)
                pnl = (exit_price - self._entry_price) * size
                self._position = 0.0
                self._entry_price = 0.0
                self._session_pnl += pnl
                self._trade_count += 1
                self._risk.record_trade_closed(pnl)
                self._log(f"[LIVE] SELL order {order.get('id', '?')} filled — PnL ${pnl:+.2f}")
            except Exception as exc:
                self._log(f"SELL order failed: {exc} — position unchanged")
