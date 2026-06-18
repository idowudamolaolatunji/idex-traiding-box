"""
Desktop trading dashboard (tkinter).

Layout:
  Top bar    — controls + Restart button
  Left col   — live readouts (with bot status), scoreboard, activity log
  Right col  — live matplotlib price chart (scroll-to-zoom, toolbar)
  Bottom bar — live clock / date

Thread safety: worker thread NEVER touches widgets — queue only.
"""

from __future__ import annotations

import os
import tkinter as tk
from datetime import datetime
from queue import Empty, Queue
from tkinter import ttk
from typing import TYPE_CHECKING

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure

if TYPE_CHECKING:
    from engine.bot import TradingBot


# ---------------------------------------------------------------------------
# Colour palette (Catppuccin Mocha-ish)
# ---------------------------------------------------------------------------
BG      = "#1e1e2e"
BG2     = "#181825"
FG      = "#cdd6f4"
ACCENT  = "#89b4fa"
GREEN   = "#a6e3a1"
RED     = "#f38ba8"
ORANGE  = "#fab387"
SUBTEXT = "#a6adc8"
YELLOW  = "#f9e2af"


class TradingDashboard(tk.Tk):
    """Main application window. Contains zero trading logic."""

    POLL_MS          = 150   # event-queue drain interval (ms)
    SYMBOL_DEBOUNCE  = 1500  # wait this long after last keystroke before reloading (ms)
    FOLLOW_WINDOW    = 100   # ticks visible in auto-follow mode

    def __init__(self) -> None:
        super().__init__()
        self.title("iDex Trading Bot — DRY RUN")
        self.configure(bg=BG)
        self.geometry("1280x840")
        self.minsize(960, 640)

        self._bot: TradingBot | None = None
        self._event_queue: Queue = Queue()
        self._price_history: list[float] = []
        self._running: bool = False

        # chart state
        self._price_line = None
        self._sma_line   = None
        self._user_zoomed: bool = False      # True while user has a custom zoom active
        self._suppressing_xlim: bool = False # suppress xlim_changed during our own set_xlim

        # pending after() IDs
        self._after_id: str = ""
        self._clock_after_id: str = ""
        self._symbol_reload_id: str = ""

        self._build_layout()

        # Symbol-change watcher — set up after layout so _symbol_var exists
        self._symbol_var.trace_add("write", self._on_symbol_trace)

        self._after_id = self.after(self.POLL_MS, self._drain_queue)
        self._tick_clock()

    # -----------------------------------------------------------------------
    # Layout builders
    # -----------------------------------------------------------------------

    def _build_layout(self) -> None:
        ctrl = tk.Frame(self, bg=BG2, pady=5, padx=8)
        ctrl.pack(side=tk.TOP, fill=tk.X)
        self._build_controls(ctrl)

        # Status bar — pack BOTTOM before body so it doesn't get squeezed
        self._build_status_bar()

        body = tk.Frame(self, bg=BG)
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        left = tk.Frame(body, bg=BG, width=260)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=6, pady=6)
        left.pack_propagate(False)

        right = tk.Frame(body, bg=BG)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=4, pady=6)

        self._build_readouts(left)
        self._build_scoreboard(left)
        self._build_log(left)
        self._build_chart(right)

    def _lbl(self, parent: tk.Widget, text: str, size: int = 10,
              color: str = FG, **kw) -> tk.Label:
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color,
                        font=("Consolas", size), **kw)

    def _entry(self, parent: tk.Widget, var: tk.Variable, width: int = 8) -> tk.Entry:
        return tk.Entry(parent, textvariable=var, width=width,
                        bg="#313244", fg=FG, insertbackground=FG,
                        relief=tk.FLAT, font=("Consolas", 9))

    def _build_controls(self, parent: tk.Frame) -> None:
        cols = [
            ("Exchange:", "exchange_var", "binance", 10,
             ["binance", "bybit", "kraken", "coinbasepro", "kucoin"]),
            ("Symbol:", "symbol_var", "BTC/USDT", 12, None),
            ("Size $:", "size_var", "50", 7, None),
            ("Max loss $:", "loss_var", "20", 7, None),
        ]

        c = 0
        for label, attr, default, width, choices in cols:
            self._lbl(parent, label, 9).grid(row=0, column=c, sticky="e", padx=(6, 2))
            c += 1
            var = tk.StringVar(value=default)
            setattr(self, f"_{attr}", var)
            if choices:
                w = ttk.Combobox(parent, textvariable=var, width=width,
                                 values=choices, font=("Consolas", 9))
            else:
                w = self._entry(parent, var, width)
            w.grid(row=0, column=c, padx=(0, 6))
            c += 1

        self._lbl(parent, "Strategy:", 9).grid(row=0, column=c, sticky="e", padx=(0, 2))
        c += 1
        self._strategy_var = tk.StringVar(value="MeanReversion")
        ttk.Combobox(
            parent, textvariable=self._strategy_var, width=18,
            values=["MeanReversion", "VolatilityFiltered"],
            font=("Consolas", 9),
        ).grid(row=0, column=c, padx=(0, 10))
        c += 1

        self._dryrun_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            parent, text="Dry Run", variable=self._dryrun_var,
            bg=BG2, fg=GREEN, selectcolor=BG2, activebackground=BG2,
            font=("Consolas", 9, "bold"), command=self._on_dryrun_toggle,
        ).grid(row=0, column=c, padx=6)
        c += 1

        self._start_btn = tk.Button(
            parent, text="▶  Start", font=("Consolas", 9, "bold"),
            bg=GREEN, fg=BG, width=9, relief=tk.FLAT, command=self._on_start,
        )
        self._start_btn.grid(row=0, column=c, padx=4)
        c += 1

        self._stop_btn = tk.Button(
            parent, text="■  Stop", font=("Consolas", 9, "bold"),
            bg=RED, fg=BG, width=9, relief=tk.FLAT, state=tk.DISABLED,
            command=self._on_stop,
        )
        self._stop_btn.grid(row=0, column=c, padx=4)
        c += 1

        # Restart button — right side of the control bar
        self._restart_btn = tk.Button(
            parent, text="↺  Restart", font=("Consolas", 9, "bold"),
            bg=ORANGE, fg=BG, width=9, relief=tk.FLAT,
            command=self._on_restart,
        )
        self._restart_btn.grid(row=0, column=c, padx=4)

    def _build_readouts(self, parent: tk.Frame) -> None:
        frame = tk.LabelFrame(parent, text="Live Readouts", bg=BG,
                               fg=ACCENT, font=("Consolas", 9, "bold"))
        frame.pack(fill=tk.X, pady=(0, 5))

        self._bot_status_lbl = self._lbl(frame, "Status:  ● STOPPED",  10, RED,    anchor="w")
        self._price_lbl      = self._lbl(frame, "Price:       —",       11, FG,     anchor="w")
        self._pos_lbl        = self._lbl(frame, "Position:    flat",    10, FG,     anchor="w")
        self._signal_lbl     = self._lbl(frame, "Signal:      —",       10, FG,     anchor="w")
        self._pnl_lbl        = self._lbl(frame, "Day PnL:     —",       10, FG,     anchor="w")
        self._trades_lbl     = self._lbl(frame, "Trades:      0",       10, FG,     anchor="w")
        self._mode_lbl       = self._lbl(frame, "Mode:  DRY RUN",       10, GREEN,  anchor="w")

        for w in (self._bot_status_lbl, self._price_lbl, self._pos_lbl,
                  self._signal_lbl, self._pnl_lbl, self._trades_lbl, self._mode_lbl):
            w.pack(fill=tk.X, padx=8, pady=1)
        self._mode_lbl.pack(fill=tk.X, padx=8, pady=(1, 5))

    def _build_scoreboard(self, parent: tk.Frame) -> None:
        frame = tk.LabelFrame(parent, text="Paper-Trading Scoreboard",
                               bg=BG, fg=ACCENT, font=("Consolas", 9, "bold"))
        frame.pack(fill=tk.X, pady=(0, 5))
        self._score_lbl = self._lbl(
            frame, "Session PnL: $0.00\nTrades:      0\nMode:  DRY RUN",
            10, FG, justify="left", anchor="w",
        )
        self._score_lbl.pack(fill=tk.X, padx=8, pady=4)

    def _build_log(self, parent: tk.Frame) -> None:
        frame = tk.LabelFrame(parent, text="Activity Log", bg=BG,
                               fg=ACCENT, font=("Consolas", 9, "bold"))
        frame.pack(fill=tk.BOTH, expand=True)

        sb = ttk.Scrollbar(frame)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        self._log_text = tk.Text(
            frame, bg=BG2, fg=FG, font=("Consolas", 8),
            wrap=tk.WORD, state=tk.DISABLED,
            yscrollcommand=sb.set,
        )
        self._log_text.pack(fill=tk.BOTH, expand=True, padx=2, pady=2)
        sb.config(command=self._log_text.yview)

    def _build_chart(self, parent: tk.Frame) -> None:
        # Toolbar frame packed at BOTTOM first so the canvas fills the rest
        toolbar_frame = tk.Frame(parent, bg=BG2)
        toolbar_frame.pack(side=tk.BOTTOM, fill=tk.X)

        self._fig = Figure(figsize=(7, 5), dpi=100, facecolor=BG)
        self._ax = self._fig.add_subplot(111)
        self._ax.set_facecolor(BG2)
        self._ax.tick_params(colors=FG, labelsize=7)
        for spine in self._ax.spines.values():
            spine.set_edgecolor("#45475a")
        self._ax.set_title("Waiting for data…", color=ACCENT, fontsize=9)
        self._ax.callbacks.connect("xlim_changed", self._on_xlim_changed)

        canvas = FigureCanvasTkAgg(self._fig, master=parent)
        canvas.get_tk_widget().pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self._chart_canvas = canvas

        # Scroll-to-zoom (works regardless of toolbar mode)
        canvas.mpl_connect("scroll_event", self._on_chart_scroll)
        # Double-click anywhere on chart resets zoom to auto
        canvas.mpl_connect("button_press_event", self._on_chart_click)

        # Navigation toolbar (zoom / pan / home / save)
        self._toolbar = NavigationToolbar2Tk(canvas, toolbar_frame, pack_toolbar=False)
        self._toolbar.config(background=BG2)
        self._toolbar.update()
        for child in self._toolbar.winfo_children():
            try:
                child.config(background=BG2)
            except Exception:
                pass
        self._toolbar.pack(side=tk.LEFT, fill=tk.X)

        # Wrap Home so clicking it also clears the user-zoom flag
        _orig_home = self._toolbar.home
        def _home_and_reset(*args):
            self._user_zoomed = False
            _orig_home(*args)
        self._toolbar.home = _home_and_reset

    def _build_status_bar(self) -> None:
        bar = tk.Frame(self, bg=BG2, height=22)
        bar.pack(side=tk.BOTTOM, fill=tk.X)

        self._clock_lbl = tk.Label(
            bar, text="", bg=BG2, fg=SUBTEXT,
            font=("Consolas", 9), anchor="e",
        )
        self._clock_lbl.pack(side=tk.RIGHT, padx=12)

        # Left side: small hint
        tk.Label(
            bar,
            text="Scroll to zoom · Double-click or Home to reset · Pan away = pauses follow · Pan back to latest = resumes",
            bg=BG2, fg="#45475a", font=("Consolas", 8), anchor="w",
        ).pack(side=tk.LEFT, padx=8)

    # -----------------------------------------------------------------------
    # Clock
    # -----------------------------------------------------------------------

    def _tick_clock(self) -> None:
        now = datetime.now()
        self._clock_lbl.config(
            text=now.strftime("%A  %d %b %Y    %H:%M:%S")
        )
        self._clock_after_id = self.after(1000, self._tick_clock)

    # -----------------------------------------------------------------------
    # Queue drain — runs on main thread only
    # -----------------------------------------------------------------------

    def _drain_queue(self) -> None:
        try:
            while True:
                event = self._event_queue.get_nowait()
                self._handle_event(event)
        except Empty:
            pass
        finally:
            self._after_id = self.after(self.POLL_MS, self._drain_queue)

    def _handle_event(self, event) -> None:
        t = event.type
        d = event.data

        if t == "price":
            price = float(d["price"])
            self._price_lbl.config(text=f"Price:   {price:>14,.4f}")
            self._price_history.append(price)
            if len(self._price_history) > 300:
                self._price_history = self._price_history[-300:]
            self._update_chart()

        elif t == "signal":
            sig = str(d.get("signal", "hold")).upper()
            color = {"BUY": GREEN, "SELL": RED}.get(sig, FG)
            self._signal_lbl.config(text=f"Signal:  {sig:>14}", fg=color)

        elif t == "pnl":
            day_pnl  = float(d.get("daily_pnl", 0.0))
            sess_pnl = float(d.get("session_pnl", 0.0))
            pos      = float(d.get("position", 0.0))
            entry    = float(d.get("entry_price", 0.0))
            trades   = int(d.get("trade_count", 0))

            pnl_color = GREEN if day_pnl >= 0 else RED
            self._pnl_lbl.config(text=f"Day PnL: ${day_pnl:>+9.2f}", fg=pnl_color)
            self._trades_lbl.config(text=f"Trades:  {trades:>12d}")

            pos_text = f"{pos:.6f} @ {entry:.4f}" if pos > 0 else "flat"
            self._pos_lbl.config(text=f"Position: {pos_text}")

            s_color = GREEN if sess_pnl >= 0 else RED
            mode_str = "DRY RUN" if self._dryrun_var.get() else "LIVE"
            self._score_lbl.config(
                text=f"Session PnL: ${sess_pnl:>+8.2f}\nTrades:      {trades:>9d}\nMode:  {mode_str}",
                fg=s_color,
            )

        elif t in ("log", "status"):
            self._append_log(str(d.get("message", "")))

    # -----------------------------------------------------------------------
    # Chart
    # -----------------------------------------------------------------------

    def _update_chart(self) -> None:
        if len(self._price_history) < 2:
            return

        xs = list(range(len(self._price_history)))
        ys = self._price_history

        if self._price_line is None:
            # First draw — initialize axes and line objects
            self._ax.clear()
            self._ax.set_facecolor(BG2)
            self._ax.tick_params(colors=FG, labelsize=7)
            for spine in self._ax.spines.values():
                spine.set_edgecolor("#45475a")
            # ax.clear() destroys callbacks — reconnect before anything sets xlim
            self._ax.callbacks.connect("xlim_changed", self._on_xlim_changed)
            self._price_line, = self._ax.plot(xs, ys, color=ACCENT, linewidth=1, label="Price")
            self._sma_line,   = self._ax.plot([], [],  color=ORANGE, linewidth=1,
                                               linestyle="--", label="SMA20")
            self._ax.legend(fontsize=7, facecolor=BG2, labelcolor=FG, framealpha=0.6)
        else:
            # Subsequent draws — update data in-place so zoom persists
            self._price_line.set_data(xs, ys)

        if len(ys) >= 20:
            window = 20
            sma = [
                sum(ys[max(0, i - window) : i]) / min(i, window)
                for i in range(1, len(ys) + 1)
            ]
            self._sma_line.set_data(xs, sma)
            self._sma_line.set_visible(True)
        else:
            self._sma_line.set_visible(False)

        # Auto-follow: slide a FOLLOW_WINDOW-wide view to always show the latest tick.
        # Suppressed while user holds a custom pan/zoom position.
        if not self._user_zoomed:
            n = len(ys)
            x_right = n - 1
            x_left  = max(0, n - self.FOLLOW_WINDOW)
            y_slice = ys[x_left:]
            lo, hi  = min(y_slice), max(y_slice)
            pad     = (hi - lo) * 0.08 if hi != lo else 1.0
            self._suppressing_xlim = True
            self._ax.set_xlim(x_left - 0.5, x_right + 0.5)
            self._ax.set_ylim(lo - pad, hi + pad)
            self._suppressing_xlim = False

        sym_str = self._symbol_var.get() if hasattr(self, "_symbol_var") else ""
        self._ax.set_title(
            f"{sym_str}  ({len(ys)} ticks)",
            color=ACCENT, fontsize=9,
        )
        self._chart_canvas.draw_idle()

    def _clear_chart(self) -> None:
        """Reset chart state when switching symbols."""
        self._price_history.clear()
        self._price_line = None
        self._sma_line   = None
        self._user_zoomed = False
        self._suppressing_xlim = False
        self._ax.clear()
        self._ax.set_facecolor(BG2)
        self._ax.tick_params(colors=FG, labelsize=7)
        for spine in self._ax.spines.values():
            spine.set_edgecolor("#45475a")
        sym = self._symbol_var.get() if hasattr(self, "_symbol_var") else ""
        self._ax.set_title(f"⟳  Loading {sym}…", color=ORANGE, fontsize=9)
        # ax.clear() destroys all callbacks — reconnect
        self._ax.callbacks.connect("xlim_changed", self._on_xlim_changed)
        self._chart_canvas.draw_idle()

    def _on_chart_scroll(self, event) -> None:
        """Scroll-wheel zoom centred on the cursor position."""
        if event.inaxes != self._ax:
            return
        scale = 0.85 if event.button == "up" else 1.18
        xlim = self._ax.get_xlim()
        ylim = self._ax.get_ylim()
        cx = event.xdata if event.xdata is not None else (xlim[0] + xlim[1]) / 2
        cy = event.ydata if event.ydata is not None else (ylim[0] + ylim[1]) / 2
        self._suppressing_xlim = True
        new_xlim = [cx + (x - cx) * scale for x in xlim]
        self._ax.set_xlim(new_xlim)
        self._ax.set_ylim([cy + (y - cy) * scale for y in ylim])
        self._suppressing_xlim = False
        # Resume auto-follow if zoomed out enough to show the latest tick
        n = len(self._price_history)
        self._user_zoomed = n > 0 and new_xlim[1] < n - 2
        self._chart_canvas.draw_idle()

    def _on_chart_click(self, event) -> None:
        """Double-click resets zoom to auto."""
        if event.dblclick and event.inaxes == self._ax:
            self._user_zoomed = False
            self._chart_canvas.draw_idle()

    def _on_xlim_changed(self, ax) -> None:
        """Called whenever xlim changes — detects pan-tool drags.

        If the user pans to reveal the latest tick, auto-follow resumes.
        If they pan away from it, auto-follow pauses.
        Suppressed during our own programmatic set_xlim calls.
        """
        if self._suppressing_xlim:
            return
        n = len(self._price_history)
        if n < 2:
            return
        xlim = self._ax.get_xlim()
        # Threshold: latest tick index is n-1; give 2 ticks of tolerance
        self._user_zoomed = xlim[1] < n - 2

    # -----------------------------------------------------------------------
    # Log helper
    # -----------------------------------------------------------------------

    def _append_log(self, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self._log_text.config(state=tk.NORMAL)
        self._log_text.insert(tk.END, f"[{ts}] {message}\n")
        self._log_text.see(tk.END)
        self._log_text.config(state=tk.DISABLED)

    # -----------------------------------------------------------------------
    # Controls
    # -----------------------------------------------------------------------

    def _on_dryrun_toggle(self) -> None:
        if self._dryrun_var.get():
            self._mode_lbl.config(text="Mode:  DRY RUN", fg=GREEN)
            self.title("iDex Trading Bot — DRY RUN")
        else:
            has_keys = bool(
                os.environ.get("EXCHANGE_API_KEY")
                and os.environ.get("EXCHANGE_API_SECRET")
            )
            if not has_keys:
                self._append_log(
                    "WARNING: Live mode selected but API keys not found. "
                    "Set EXCHANGE_API_KEY and EXCHANGE_API_SECRET before starting."
                )
            self._mode_lbl.config(text="Mode:  LIVE  ⚠ REAL MONEY", fg=RED)
            self.title("iDex Trading Bot — LIVE")

    def _on_symbol_trace(self, *_) -> None:
        """Debounce symbol changes; restart bot after user stops typing."""
        if self._symbol_reload_id:
            self.after_cancel(self._symbol_reload_id)
        self._symbol_reload_id = self.after(self.SYMBOL_DEBOUNCE, self._on_symbol_changed)

    def _on_symbol_changed(self) -> None:
        """Called ~1.5 s after the user finishes typing a new symbol."""
        self._symbol_reload_id = ""
        if not self._running:
            return
        new_sym = self._symbol_var.get().strip().upper()
        self._append_log(f"Symbol changed → {new_sym}  Reloading…")
        self._clear_chart()
        self._on_stop()
        self.after(400, self._on_start)

    def _on_start(self) -> None:
        if self._running:
            return

        try:
            import ccxt  # noqa: F401
        except ImportError:
            self._append_log("ERROR: ccxt not installed. Run: pip install -r requirements.txt")
            return

        try:
            size_usd   = float(self._size_var.get())
            loss_limit = float(self._loss_var.get())
        except ValueError:
            self._append_log("ERROR: Trade size and max daily loss must be numbers.")
            return

        dry_run = self._dryrun_var.get()
        if not dry_run:
            has_keys = bool(
                os.environ.get("EXCHANGE_API_KEY")
                and os.environ.get("EXCHANGE_API_SECRET")
            )
            if not has_keys:
                self._append_log(
                    "Refusing LIVE mode: API keys not set. Reverting to dry-run."
                )
                self._dryrun_var.set(True)
                self._on_dryrun_toggle()
                dry_run = True

        from strategy.mean_reversion import MeanReversionStrategy
        from strategy.volatility_filtered import VolatilityFilteredStrategy
        from engine.bot import BotConfig, TradingBot

        strat_name = self._strategy_var.get()
        strategy = (
            VolatilityFilteredStrategy()
            if strat_name == "VolatilityFiltered"
            else MeanReversionStrategy()
        )

        config = BotConfig(
            exchange_id=self._exchange_var.get(),
            symbol=self._symbol_var.get().strip().upper(),
            dry_run=dry_run,
            trade_size_usd=size_usd,
            account_balance=size_usd * 10,
            daily_loss_limit=loss_limit,
            max_position_usd=size_usd,
        )

        self._bot = TradingBot(config, strategy, self._event_queue)
        self._bot.start()
        self._running = True
        self._start_btn.config(state=tk.DISABLED)
        self._stop_btn.config(state=tk.NORMAL)
        self._bot_status_lbl.config(text="Status:  ● RUNNING", fg=GREEN)
        self._append_log(
            f"Started {strat_name} on {config.symbol} "
            f"({'DRY RUN' if dry_run else 'LIVE'}) "
            f"size=${size_usd}  loss_limit=${loss_limit}"
        )

    def _on_stop(self) -> None:
        if self._bot:
            self._bot.stop()
            self._bot = None
        self._running = False
        self._start_btn.config(state=tk.NORMAL)
        self._stop_btn.config(state=tk.DISABLED)
        self._bot_status_lbl.config(text="Status:  ● STOPPED", fg=RED)
        self._append_log("Bot stopped.")

    def _on_restart(self) -> None:
        self._append_log("Restarting bot…")
        self._clear_chart()
        self._on_stop()
        self.after(400, self._on_start)

    def destroy(self) -> None:
        self._on_stop()
        for aid in (self._after_id, self._clock_after_id, self._symbol_reload_id):
            if aid:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
        super().destroy()
