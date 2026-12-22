from __future__ import annotations

import dataclasses
import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pandas as pd

from models.trade import Trade

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "autotrade.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    mode          TEXT NOT NULL,          -- backtest | paper | live
    source        TEXT NOT NULL,          -- config | script | ui
    status        TEXT NOT NULL,          -- finished | running | halted
    halt_reason   TEXT,
    config        TEXT,                   -- JSON snapshot of the settings used
    strategies    TEXT,                   -- JSON list of strategy labels
    initial_cash  REAL NOT NULL,
    final_equity  REAL,
    first_bar     TEXT,
    last_bar      TEXT,
    metrics       TEXT                    -- JSON: RunResults.summary()
);
CREATE TABLE IF NOT EXISTS orders (
    run_id    INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    id        INTEGER NOT NULL,           -- order number within the run
    date      TEXT NOT NULL,              -- bar whose close produced it
    symbol    TEXT NOT NULL,
    side      TEXT NOT NULL,
    strategy  TEXT NOT NULL,
    type      TEXT NOT NULL,
    status    TEXT NOT NULL,              -- filled | rejected | cancelled
    reason    TEXT,
    PRIMARY KEY (run_id, id)
);
CREATE TABLE IF NOT EXISTS fills (
    run_id    INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    order_id  INTEGER NOT NULL,
    date      TEXT NOT NULL,
    price     REAL NOT NULL,
    shares    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS trades (
    run_id          INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    strategy        TEXT NOT NULL,
    symbol          TEXT NOT NULL,
    entry_date      TEXT NOT NULL,
    exit_date       TEXT NOT NULL,
    entry_price     REAL NOT NULL,
    exit_price      REAL NOT NULL,
    shares          REAL NOT NULL,
    commission      REAL NOT NULL,
    profit          REAL NOT NULL,
    return_pct      REAL NOT NULL,
    holding_period  INTEGER NOT NULL,
    closed_by       TEXT NOT NULL         -- signal | end of data
);
CREATE TABLE IF NOT EXISTS snapshots (
    run_id        INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    date          TEXT NOT NULL,
    cash          REAL NOT NULL,
    market_value  REAL NOT NULL,
    equity        REAL NOT NULL,
    positions     TEXT NOT NULL,          -- JSON: {symbol: {shares, entry_price, entry_date, strategy}}
    PRIMARY KEY (run_id, date)
);
CREATE TABLE IF NOT EXISTS risk_events (
    run_id  INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    date    TEXT,
    "limit" TEXT NOT NULL,
    what    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS benchmark (
    run_id  INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    date    TEXT NOT NULL,
    equity  REAL NOT NULL,                -- buy-and-hold of the run's symbols, same starting cash
    PRIMARY KEY (run_id, date)
);
CREATE TABLE IF NOT EXISTS pnl_curves (
    run_id    INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    strategy  TEXT NOT NULL,
    symbol    TEXT NOT NULL,
    date      TEXT NOT NULL,
    pnl       REAL NOT NULL,              -- profit so far: closed trades plus the open position
    PRIMARY KEY (run_id, strategy, symbol, date)
);
CREATE INDEX IF NOT EXISTS trades_by_run ON trades(run_id);
CREATE INDEX IF NOT EXISTS fills_by_run ON fills(run_id);
CREATE INDEX IF NOT EXISTS events_by_run ON risk_events(run_id);
"""


def _when(ts) -> str | None:
    """A timestamp as ISO text (2026-01-02T00:00:00), or None."""
    return None if ts is None else pd.Timestamp(ts).isoformat()


def _json(value) -> str:
    """JSON for anything the bot stores: dataclasses, timestamps and numpy numbers included."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = dataclasses.asdict(value)
    return json.dumps(value, default=str)


def _open_positions(positions: dict) -> dict:
    """Only the positions actually held, with the fields worth keeping."""
    return {
        symbol: {"shares": p["shares"], "entry_price": p.get("entry_price"),
                 "entry_date": _when(p.get("entry_date")), "strategy": p.get("strategy")}
        for symbol, p in positions.items() if p.get("shares", 0) > 0
    }


class RunStore:
    def __init__(self, path: str | Path = DEFAULT_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript(SCHEMA)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(runs)")}
            if "metrics" not in columns:                 # a database made before M3: add the column
                db.execute("ALTER TABLE runs ADD COLUMN metrics TEXT")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    # ------------------------------------------------------------- saving
    def save_run(self, results, *, mode: str = "backtest", source: str = "script", config=None,
                 started_at: datetime | None = None) -> int:
        """Write one finished run and everything in it, in a single transaction. Returns the new run's id."""
        history = results.history
        sell_fills = {(o.symbol, f.date) for f in results.fills
                      for o in [results.orders[f.order_id - 1]] if o.side == "sell"}

        db = self._connect()
        try:
            with db:                                    # commits on success, rolls back on any error
                run_id = db.execute(
                    """INSERT INTO runs (started_at, finished_at, mode, source, status, config, strategies,
                                         initial_cash, final_equity, first_bar, last_bar, metrics)
                       VALUES (?, ?, ?, ?, 'finished', ?, ?, ?, ?, ?, ?, ?)""",
                    (_when(started_at or datetime.now()), _when(datetime.now()), mode, source,
                     _json(config) if config is not None else None,
                     _json(sorted(set(results.by_strategy) | set(results.budgets))),
                     results.initial_cash,
                     history[-1].equity if history else results.final_cash,
                     _when(history[0].date) if history else None,
                     _when(history[-1].date) if history else None,
                     _json(results.summary())),
                ).lastrowid

                db.executemany(
                    "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [(run_id, o.id, _when(o.date), o.symbol, o.side, o.strategy, o.type, o.status, o.reason)
                     for o in results.orders])
                db.executemany(
                    "INSERT INTO fills VALUES (?, ?, ?, ?, ?)",
                    [(run_id, f.order_id, _when(f.date), f.price, f.shares) for f in results.fills])
                db.executemany(
                    "INSERT INTO trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [(run_id, t.strategy, t.symbol, _when(t.entry_date), _when(t.exit_date), t.entry_price,
                      t.exit_price, t.shares, t.commission, t.profit, t.return_pct, t.holding_period,
                      "signal" if (t.symbol, t.exit_date) in sell_fills else "end of data")
                     for t in results.stats.trades])
                db.executemany(
                    "INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?)",
                    [(run_id, _when(s.date), s.cash, s.market_value, s.equity, _json(_open_positions(s.positions)))
                     for s in history])
                db.executemany(
                    "INSERT INTO risk_events VALUES (?, ?, ?, ?)",
                    [(run_id, _when(d), limit, what) for d, limit, what in results.risk_events])
                if results.benchmark is not None:
                    db.executemany(
                        "INSERT INTO benchmark VALUES (?, ?, ?)",
                        [(run_id, _when(d), float(v)) for d, v in results.benchmark.equity.items()])
                db.executemany(
                    "INSERT INTO pnl_curves VALUES (?, ?, ?, ?, ?)",
                    [(run_id, label, symbol, _when(d), float(v))
                     for (label, symbol), curve in results.symbol_pnl_curves.items() for d, v in curve.items()])
        finally:
            db.close()
        return run_id

    # ------------------------------------------------------------- reading
    def list_runs(self) -> list[dict]:
        """Every run, newest first, without its trades or snapshots."""
        db = self._connect()
        try:
            rows = db.execute("SELECT * FROM runs ORDER BY id DESC").fetchall()
        finally:
            db.close()
        return [self._run_dict(r) for r in rows]

    def load_run(self, run_id: int) -> dict:
        db = self._connect()
        try:
            row = db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        finally:
            db.close()
        if row is None:
            raise KeyError(f"no run with id {run_id}")
        return self._run_dict(row)

    def load_trades(self, run_id: int) -> list[Trade]:
        rows = self._rows("SELECT * FROM trades WHERE run_id = ? ORDER BY rowid", run_id)
        return [Trade(strategy=r["strategy"], symbol=r["symbol"],
                      entry_date=pd.Timestamp(r["entry_date"]), exit_date=pd.Timestamp(r["exit_date"]),
                      entry_price=r["entry_price"], exit_price=r["exit_price"], shares=r["shares"],
                      commission=r["commission"], profit=r["profit"], return_pct=r["return_pct"],
                      holding_period=r["holding_period"])
                for r in rows]

    def load_equity(self, run_id: int) -> pd.Series:
        rows = self._rows("SELECT date, equity FROM snapshots WHERE run_id = ? ORDER BY date", run_id)
        return pd.Series([r["equity"] for r in rows], index=pd.DatetimeIndex([r["date"] for r in rows]),
                         dtype=float, name="equity")

    def load_benchmark(self, run_id: int) -> pd.Series:
        rows = self._rows("SELECT date, equity FROM benchmark WHERE run_id = ? ORDER BY date", run_id)
        return pd.Series([r["equity"] for r in rows], index=pd.DatetimeIndex([r["date"] for r in rows]),
                         dtype=float, name="benchmark")

    def load_pnl_curves(self, run_id: int) -> dict[tuple[str, str], pd.Series]:
        """{(strategy, symbol): profit curve}, in the order they were saved. Empty for runs saved before M3's curves."""
        rows = self._rows("SELECT strategy, symbol, date, pnl FROM pnl_curves WHERE run_id = ? ORDER BY rowid", run_id)
        grouped: dict[tuple[str, str], tuple[list, list]] = {}
        for r in rows:
            dates, values = grouped.setdefault((r["strategy"], r["symbol"]), ([], []))
            dates.append(r["date"])
            values.append(r["pnl"])
        return {key: pd.Series(values, index=pd.DatetimeIndex(dates), dtype=float, name=f"{key[0]} {key[1]}")
                for key, (dates, values) in grouped.items()}
    
    def load_orders(self, run_id: int) -> list[dict]:
        return [dict(r) for r in self._rows("SELECT * FROM orders WHERE run_id = ? ORDER BY id", run_id)]

    def load_fills(self, run_id: int) -> list[dict]:
        return [dict(r) for r in self._rows("SELECT * FROM fills WHERE run_id = ? ORDER BY rowid", run_id)]

    def load_risk_events(self, run_id: int) -> list[dict]:
        return [dict(r) for r in self._rows("SELECT * FROM risk_events WHERE run_id = ? ORDER BY rowid", run_id)]

    def delete_run(self, run_id: int) -> None:
        """Remove a run and everything that belongs to it."""
        db = self._connect()
        try:
            with db:
                db.execute("DELETE FROM runs WHERE id = ?", (run_id,))
        finally:
            db.close()

    # ------------------------------------------------------------- helpers
    def _rows(self, sql: str, run_id: int) -> list[sqlite3.Row]:
        db = self._connect()
        try:
            return db.execute(sql, (run_id,)).fetchall()
        finally:
            db.close()

    @staticmethod
    def _run_dict(row: sqlite3.Row) -> dict:
        run = dict(row)
        run["config"] = json.loads(run["config"]) if run["config"] else None
        run["strategies"] = json.loads(run["strategies"]) if run["strategies"] else []
        run["metrics"] = json.loads(run["metrics"]) if run["metrics"] else {}
        return run
