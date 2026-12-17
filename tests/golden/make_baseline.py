"""
Regenerate the golden-master baseline (tests/golden/baseline.json).

Run this ONLY when a change is meant to alter backtest numbers (a new fill rule, a sizing change),
and say so in the commit message. A refactor must leave the baseline untouched:
that is the whole point of tests/test_golden.py.

    python tests/golden/make_baseline.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from tests._helpers import make_prices
from tests.test_golden import SCENARIOS, BASELINE, run_scenario, prices_to_json


def build_inputs():
    """Synthetic prices, stored in the baseline so the test never depends on the random generator."""
    aaa = make_prices(seed=11, bars=500, daily_vol=0.015)
    bbb = make_prices(seed=12, bars=500, daily_vol=0.012).drop(index=make_prices(seed=12, bars=500).index[[100, 101, 250]])  # missing days
    ccc = make_prices(seed=13, bars=500, daily_vol=0.020, drift=-0.0002)
    ddd = make_prices(seed=14, bars=460, daily_vol=0.010, start="2025-03-03")                                        # starts later
    eee = make_prices(seed=15, bars=500, daily_vol=0.025)                                                            # volatile: fills part of a slice
    return {"AAA": aaa, "BBB": bbb, "CCC": ccc, "DDD": ddd, "EEE": eee}


if __name__ == "__main__":
    data = build_inputs()
    baseline = {"prices": {s: prices_to_json(df) for s, df in data.items()}, "scenarios": {}}
    for name in SCENARIOS:
        baseline["scenarios"][name] = run_scenario(name, data)
    with open(BASELINE, "w") as f:
        json.dump(baseline, f, indent=1)
    print(f"wrote {BASELINE}: " + ", ".join(f"{n} ({len(s['trades'])} trades)" for n, s in baseline["scenarios"].items()))
