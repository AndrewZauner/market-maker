import pytest

from market_maker.order_manager import OrderManager
from market_maker.position_manager import PositionManager


@pytest.fixture
def order_manager():
    position_manager = PositionManager({"provider": "alpaca", "debug": True})
    return OrderManager({}, position_manager, debug=True), position_manager


async def test_place_limit_order_returns_order_details(order_manager):
    manager, _ = order_manager

    order = await manager.place_limit_order("AAPL", "buy", 10, 100.0)

    assert order["symbol"] == "AAPL"
    assert order["side"] == "buy"
    assert order["quantity"] == 10
    assert order["price"] == 100.0
    assert order["id"] in manager.active_orders


async def test_update_order_status_applies_fill_to_position(order_manager):
    manager, position_manager = order_manager

    order = await manager.place_limit_order("AAPL", "buy", 10, 100.0)
    await manager.update_order_status()

    assert order["id"] not in manager.active_orders
    assert position_manager.get_position("AAPL") == 10


async def test_get_active_orders_filters_by_symbol(order_manager):
    manager, _ = order_manager

    await manager.place_limit_order("AAPL", "buy", 5, 100.0)
    await manager.place_limit_order("MSFT", "sell", 3, 200.0)

    assert len(manager.get_active_orders()) == 2
    aapl_orders = manager.get_active_orders("AAPL")
    assert len(aapl_orders) == 1
    assert aapl_orders[0]["symbol"] == "AAPL"


async def test_cancel_all_orders_clears_matching_orders(order_manager):
    manager, _ = order_manager

    await manager.place_limit_order("AAPL", "buy", 5, 100.0)
    await manager.place_limit_order("MSFT", "sell", 3, 200.0)

    await manager.cancel_all_orders("AAPL")

    remaining_symbols = {o["symbol"] for o in manager.get_active_orders()}
    assert remaining_symbols == {"MSFT"}

    await manager.cancel_all_orders()
    assert manager.get_active_orders() == []
