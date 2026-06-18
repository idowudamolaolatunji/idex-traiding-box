#!/usr/bin/env python3
"""
iDex Trading Bot — entry point.

Usage
-----
  python main.py                    # launch the desktop GUI (dry-run default)
  python main.py --backtest         # run CLI backtest and exit
  python main.py --backtest --walk-forward
  python main.py --backtest --exchange bybit --symbol ETH/USDT --timeframe 4h

NOT financial advice.  Real trading carries substantial risk of loss.
Most retail algorithmic bots lose money.  This is a research and learning tool.
"""

from __future__ import annotations

import argparse
import sys
import os

# Ensure project root is always importable regardless of cwd.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def launch_gui() -> None:
    try:
        from gui.dashboard import TradingDashboard
    except ImportError as exc:
        print(f"[ERROR] Cannot import GUI: {exc}")
        print("Install dependencies:  pip install -r requirements.txt")
        sys.exit(1)

    app = TradingDashboard()
    app.mainloop()


def run_cli_backtest(
    exchange: str,
    symbol: str,
    timeframe: str,
    limit: int,
    walk_forward: bool,
) -> None:
    try:
        from backtest.simulator import fetch_ohlcv, run_backtest
        from strategy.mean_reversion import MeanReversionStrategy
        from strategy.volatility_filtered import VolatilityFilteredStrategy
    except ImportError as exc:
        print(f"[ERROR] {exc}")
        print("Install dependencies:  pip install -r requirements.txt")
        sys.exit(1)

    print(f"\nFetching {limit} × {timeframe} candles for {symbol} from {exchange} …")
    try:
        df = fetch_ohlcv(exchange, symbol, timeframe, limit)
    except Exception as exc:
        print(f"[ERROR] Failed to fetch data: {exc}")
        sys.exit(1)

    print(f"Got {len(df)} bars  [{df.index[0]}  →  {df.index[-1]}]")

    strategies = [MeanReversionStrategy(), VolatilityFilteredStrategy()]
    for strategy in strategies:
        result = run_backtest(strategy, df, walk_forward=walk_forward)
        result.print_report(f"{strategy.name}  on  {symbol}  ({timeframe})")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="iDex Trading Bot — personal crypto trading research tool.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "NOT financial advice. Capital is at real risk when trading live.\n"
            "Most retail bots lose money. Use dry-run and backtest first."
        ),
    )
    parser.add_argument(
        "--backtest", action="store_true",
        help="Run CLI backtest for both strategies and exit.",
    )
    parser.add_argument("--exchange",    default="binance",   help="ccxt exchange id")
    parser.add_argument("--symbol",      default="BTC/USDT",  help="Trading pair")
    parser.add_argument("--timeframe",   default="1h",        help="OHLCV timeframe")
    parser.add_argument("--limit",       type=int, default=1000, help="Number of candles")
    parser.add_argument(
        "--walk-forward", action="store_true",
        help="Use walk-forward validation instead of single train/test split.",
    )

    args = parser.parse_args()

    if args.backtest:
        run_cli_backtest(
            exchange=args.exchange,
            symbol=args.symbol,
            timeframe=args.timeframe,
            limit=args.limit,
            walk_forward=args.walk_forward,
        )
    else:
        launch_gui()


if __name__ == "__main__":
    main()
