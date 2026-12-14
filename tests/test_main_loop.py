"""Tests for the risk/stale-quote/shutdown helpers in market_maker.runtime."""

import pytest

from market_maker.runtime import cancel_stale_orders, run_risk_checks, shutdown
from market_maker.order_manager import OrderManager, SimulatedTradingClient
from market_maker.position_manager import PositionManager
from market_maker.risk_manager import RiskManager


RISK_PARAMS = {
    "max_position_size": 100000,
    "max_position_per_symbol": 100000,
    "max_daily_loss": 100,
    "max_daily_profit": 1000,
    "max_inventory_skew": 1,
}
MM_PARAMS = {"market_bias_threshold": 0.005, "max_bias_adjustment": 0.2}


class _FakeConfigManager:
    def get_risk_parameters(self):
        return RISK_PARAMS

    def get_market_making_params(self):
        return MM_PARAMS


class _StubMarketData:
    def __init__(self, prices):
        self.prices = prices
        self.stopped = False

        self.ages = {}

    def get_current_price(self, symbol):
        return self.prices.get(symbol)

    def get_quote_age(self, symbol):
        return self.ages.get(symbol)

    def stop(self):
        self.stopped = True


async def _place_resting_order(orders, symbol, side, qty, price):
    """Place an order on the simulated broker; with no quotes it rests unfilled."""
    details = await orders.place_limit_order(symbol, side, qty, price)
    assert orders.client.orders[details["id"]].status == "new"
    return details


@pytest.fixture
def setup():
    positions = PositionManager({"provider": "alpaca", "debug": True})
    orders = OrderManager({}, positions, client=SimulatedTradingClient(fill_delay=None))
    risk = RiskManager(_FakeConfigManager(), positions)
    return orders, positions, risk


async def test_risk_halt_cancels_resting_orders(setup):
    orders, positions, risk = setup
    positions.update_position("AAPL", 100, 100.0)
    await _place_resting_order(orders, "MSFT", "buy", 1, 50.0)

    market_data = _StubMarketData({"AAPL": 98.0, "MSFT": 50.0})  # -$200 unrealized > $100 limit

    allowed = await run_risk_checks(orders, risk, market_data)

    assert allowed is False
    assert orders.get_active_orders() == []


async def test_risk_checks_leave_orders_alone_while_trading_allowed(setup):
    orders, positions, risk = setup
    order_id = (await _place_resting_order(orders, "MSFT", "buy", 1, 50.0))["id"]

    allowed = await run_risk_checks(orders, risk, _StubMarketData({"MSFT": 50.0}))

    assert allowed is True
    assert [o["id"] for o in orders.get_active_orders()] == [order_id]


async def test_shutdown_cancels_orders_and_stops_market_data(setup):
    orders, _, _ = setup
    await _place_resting_order(orders, "MSFT", "buy", 1, 50.0)
    market_data = _StubMarketData({})

    await shutdown(orders, market_data)

    assert orders.get_active_orders() == []
    assert market_data.stopped is True


async def test_stale_quotes_cancel_that_symbols_orders_only(setup):
    orders, _, _ = setup
    await _place_resting_order(orders, "AAPL", "buy", 1, 100.0)
    msft_id = (await _place_resting_order(orders, "MSFT", "buy", 1, 50.0))["id"]
    market_data = _StubMarketData({"AAPL": 100.0, "MSFT": 50.0})
    market_data.ages = {"AAPL": 30.0, "MSFT": 2.0}

    await cancel_stale_orders(orders, market_data, max_quote_age=15)

    assert [o["id"] for o in orders.get_active_orders()] == [msft_id]


async def test_orders_for_symbol_with_no_quotes_are_cancelled(setup):
    orders, _, _ = setup
    await _place_resting_order(orders, "AAPL", "buy", 1, 100.0)

    await cancel_stale_orders(orders, _StubMarketData({}), max_quote_age=15)

    assert orders.get_active_orders() == []


async def test_risk_checks_run_stale_quote_guard(setup):
    orders, _, risk = setup
    await _place_resting_order(orders, "MSFT", "buy", 1, 50.0)
    market_data = _StubMarketData({"MSFT": 50.0})
    market_data.ages = {"MSFT": 60.0}

    allowed = await run_risk_checks(orders, risk, market_data, max_quote_age=15)

    assert allowed is True
    assert orders.get_active_orders() == []
