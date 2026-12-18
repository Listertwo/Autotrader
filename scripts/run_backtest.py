"""
Strategy lab: backtest several strategies together on one shared portfolio.

Run from the project root:   python scripts/run_backtest.py
Options:
    --offline   use synthetic data instead of yfinance (checks the script works without internet)
    --trades    also print every trade

Edit the SETTINGS block to change strategies, symbols, period or costs.
List order is cash priority: earlier strategies, then earlier symbols, get first claim on cash.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root, so "backtest.x" imports work

from backtest.engine import BacktestEngine
from models.assignment import Assignment
from strategies.crossover import SmaCrossoverStrategy
from strategies.momentum import RsiStrategy

# ------------------------------------------------------------------ SETTINGS
ASSIGNMENTS = [
    Assignment(SmaCrossoverStrategy(fast=10, slow=30), ["GOOG"]),
    Assignment(RsiStrategy(), ["MSFT"]),
]
PERIOD = "5y"
INTERVAL = "1d"
ENGINE = dict(initial_cash=10_000, commission=0.0, slippage_bps=5)
# ---------------------------------------------------------------------------


def setup():
    """(assignments, engine, period, interval, config): from --config FILE if given, else the SETTINGS block (config None)."""
    if "--config" in sys.argv:
        from utils.config_loader import load_config, assignments_from
        config = load_config(sys.argv[sys.argv.index("--config") + 1])
        return assignments_from(config), BacktestEngine.from_config(config), config.data.period, config.data.interval, config
    return ASSIGNMENTS, BacktestEngine(**ENGINE), PERIOD, INTERVAL, None


def load_data(symbols: list[str], period: str, interval: str):
    if "--offline" in sys.argv:
        from tests._helpers import make_universe
        return make_universe(symbols, bars=1250)
    from data.downloader import get_data
    return get_data(symbols, period=period, interval=interval)


def main():
    assignments, engine, period, interval, config = setup()
    symbols = [symbol for a in assignments for symbol in a.symbols]
    data = load_data(symbols, period, interval)

    results = engine.run(assignments, data)

    print(results)
    if "--trades" in sys.argv:
        results.print_trades()

    if "--no-save" not in sys.argv:
        from storage.run_store import RunStore
        store = RunStore()
        run_id = store.save_run(results, source="config" if config else "script", config=config)
        print(f"Saved as run {run_id} in {store.path}")


if __name__ == "__main__":
    main()
