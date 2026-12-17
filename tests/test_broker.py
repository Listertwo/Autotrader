"""SimBroker: orders fill at the symbol's next open, moved against them by slippage."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from tests._helpers import *
from broker.base import Broker
from broker.sim import SimBroker
from models.order import Order, Fill

D1, D2, D3 = pd.Timestamp("2026-01-02"), pd.Timestamp("2026-01-05"), pd.Timestamp("2026-01-06")


def bar(open_price, close_price=None):
    """One day's bar for one symbol: only the fields SimBroker reads (plus Close for realism)."""
    return pd.Series({"Open": float(open_price), "Close": float(close_price if close_price is not None else open_price)})


def order(symbol, side, date=D1, strategy="S@1d", allocation=0.1, type="market"):
    return Order(symbol=symbol, side=side, strategy=strategy, date=date, allocation=allocation, type=type)


def close_to(a, b, tol=1e-9):
    return abs(a - b) < tol


# ------------------------------------------------------------- the interface
def test_simbroker_is_a_broker():
    assert isinstance(SimBroker(), Broker)


def test_broker_interface_cannot_be_instantiated():
    try:
        Broker()
        raise AssertionError("expected TypeError")
    except TypeError:
        pass


# ------------------------------------------------------------- when and at what price
def test_order_fills_at_the_next_bars_open():
    b = SimBroker()
    b.submit(order("AAA", "buy", date=D1))
    fills = b.process(D2, {"AAA": bar(101, 105)})
    assert len(fills) == 1
    f = fills[0]
    assert isinstance(f, Fill)
    assert f.date == D2 and f.price == 101.0          # the open, not the close
    assert f.order.symbol == "AAA" and f.order.side == "buy"
    assert b.pending == []


def test_never_fills_on_the_bar_that_created_it():
    b = SimBroker()
    b.submit(order("AAA", "buy", date=D2))
    assert b.process(D2, {"AAA": bar(101)}) == []      # same bar: no fill
    assert len(b.pending) == 1
    assert len(b.process(D3, {"AAA": bar(102)})) == 1  # next bar: fills


def test_slippage_moves_fills_against_the_order():
    b = SimBroker(slippage_bps=10)
    b.submit(order("AAA", "buy"))
    b.submit(order("BBB", "sell"))
    fills = {f.order.symbol: f for f in b.process(D2, {"AAA": bar(100), "BBB": bar(50)})}
    assert close_to(fills["AAA"].price, 100 * 1.001)    # buy pays more
    assert close_to(fills["BBB"].price, 50 * 0.999)     # sell receives less


def test_zero_slippage_fills_exactly_at_the_open():
    b = SimBroker()
    assert b.fill_price(123.45, "buy") == 123.45
    assert b.fill_price(123.45, "sell") == 123.45


def test_fill_price_helper():
    b = SimBroker(slippage_bps=25)
    assert close_to(b.fill_price(200.0, "buy"), 200.5)
    assert close_to(b.fill_price(200.0, "sell"), 199.5)


# ------------------------------------------------------------- missing bars
def test_waits_for_the_symbols_own_next_bar():
    """No bar for BBB today: its order stays pending; AAA's fills."""
    b = SimBroker()
    b.submit(order("AAA", "buy"))
    b.submit(order("BBB", "buy"))
    fills = b.process(D2, {"AAA": bar(100)})
    assert [f.order.symbol for f in fills] == ["AAA"]
    assert [o.symbol for o in b.pending] == ["BBB"]
    fills = b.process(D3, {"AAA": bar(101), "BBB": bar(50)})
    assert [f.order.symbol for f in fills] == ["BBB"]
    assert fills[0].date == D3 and fills[0].price == 50.0
    assert b.pending == []


# ------------------------------------------------------------- ordering
def test_sells_fill_before_buys():
    b = SimBroker()
    b.submit(order("AAA", "buy"))
    b.submit(order("BBB", "sell"))
    b.submit(order("CCC", "buy"))
    b.submit(order("DDD", "sell"))
    fills = b.process(D2, {s: bar(10) for s in ("AAA", "BBB", "CCC", "DDD")})
    assert [(f.order.side, f.order.symbol) for f in fills] == [
        ("sell", "BBB"), ("sell", "DDD"), ("buy", "AAA"), ("buy", "CCC")]


def test_buys_keep_their_submission_order():
    """The loop submits buys in config-priority order; the broker must not reorder them."""
    b = SimBroker()
    for symbol in ("ZZZ", "AAA", "MMM"):
        b.submit(order(symbol, "buy"))
    fills = b.process(D2, {s: bar(10) for s in ("AAA", "MMM", "ZZZ")})
    assert [f.order.symbol for f in fills] == ["ZZZ", "AAA", "MMM"]


def test_sell_and_buy_for_one_symbol_both_fill_sell_first():
    b = SimBroker()
    b.submit(order("AAA", "buy"))
    b.submit(order("AAA", "sell"))
    fills = b.process(D2, {"AAA": bar(10)})
    assert [f.order.side for f in fills] == ["sell", "buy"]


def test_fill_keeps_the_original_order():
    b = SimBroker()
    o = order("AAA", "buy", strategy="RsiStrategy(14,30,70)@1d", allocation=0.07)
    b.submit(o)
    f = b.process(D2, {"AAA": bar(10)})[0]
    assert f.order is o
    assert f.order.strategy == "RsiStrategy(14,30,70)@1d" and f.order.allocation == 0.07


# ------------------------------------------------------------- pending and cancelling
def test_pending_is_a_copy():
    b = SimBroker()
    b.submit(order("AAA", "buy"))
    b.pending.clear()                                  # changing the returned list...
    assert len(b.pending) == 1                         # ...doesn't change the broker


def test_cancel_all_returns_and_clears_pending():
    b = SimBroker()
    first, second = order("AAA", "buy"), order("BBB", "sell")
    b.submit(first)
    b.submit(second)
    cancelled = b.cancel_all()
    assert cancelled == [first, second]
    assert b.pending == []
    assert b.process(D2, {"AAA": bar(10), "BBB": bar(10)}) == []   # nothing left to fill


def test_cancel_all_with_nothing_pending():
    assert SimBroker().cancel_all() == []


def test_process_with_nothing_pending():
    assert SimBroker().process(D2, {"AAA": bar(10)}) == []


# ------------------------------------------------------------- rejected orders
def test_unknown_side_is_rejected():
    b = SimBroker()
    for side in ("hold", "BUY", ""):
        try:
            b.submit(order("AAA", side))
            raise AssertionError(f"expected ValueError for side {side!r}")
        except ValueError:
            pass
    assert b.pending == []


def test_non_market_orders_are_rejected():
    b = SimBroker()
    for kind in ("limit", "stop"):
        try:
            b.submit(order("AAA", "buy", type=kind))
            raise AssertionError(f"expected ValueError for type {kind!r}")
        except ValueError:
            pass
    assert b.pending == []


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "Broker") else 0)
