import pytest

from types import SimpleNamespace

from market_maker.market_data_service import MarketDataService
from market_maker.order_manager import (
    AlpacaTradingClient,
    OrderManager,
    SimulatedTradingClient,
    TradingClientInterface,
)
from market_maker.position_manager import PositionManager


def _quote(bid, ask, bid_size=100, ask_size=100):
    return {"bid": bid, "ask": ask, "bid_size": bid_size, "ask_size": ask_size, "timestamp": 0.0}


@pytest.fixture
def order_manager():
    position_manager = PositionManager({"provider": "alpaca", "debug": True})
    client = SimulatedTradingClient(fill_delay=None)
    return OrderManager({}, position_manager, debug=True, client=client), position_manager


class _ScriptedBroker(TradingClientInterface):
    """Broker whose orders rest unfilled until the test fills them."""

    def __init__(self):
        self.orders = {}
        self.cancelled = []

    async def submit_order(self, order_request):
        order = SimpleNamespace(
            id=f"o{len(self.orders) + 1}", status="new", filled_qty="0", filled_avg_price=None, **order_request
        )
        self.orders[order.id] = order
        return order

    async def cancel_order(self, order_id):
        self.cancelled.append(order_id)
        order = self.orders[order_id]
        if order.status not in ("filled", "canceled"):
            order.status = "canceled"

    async def get_order(self, order_id):
        return self.orders.get(order_id)

    def fill(self, order_id, filled_qty, avg_price, status="partially_filled"):
        order = self.orders[order_id]
        order.filled_qty = str(filled_qty)  # Alpaca reports quantities as strings
        order.filled_avg_price = str(avg_price)
        order.status = status


@pytest.fixture
def scripted():
    position_manager = PositionManager({"provider": "alpaca", "debug": True})
    broker = _ScriptedBroker()
    return OrderManager({}, position_manager, client=broker), broker, position_manager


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
    await manager.client.on_quote("AAPL", _quote(99.90, 99.95))  # ask crosses the buy limit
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


async def test_partial_fills_are_applied_incrementally(scripted):
    manager, broker, positions = scripted
    order = await manager.place_limit_order("AAPL", "buy", 10, 100.0)

    broker.fill(order["id"], 4, 100.0)
    await manager.update_order_status()
    assert positions.get_position("AAPL") == 4
    assert order["id"] in manager.active_orders  # still working

    # Polling again with no new fills must not double count.
    await manager.update_order_status()
    assert positions.get_position("AAPL") == 4

    # 6 more shares at 101 -> broker's overall average is (4*100 + 6*101) / 10.
    broker.fill(order["id"], 10, (4 * 100.0 + 6 * 101.0) / 10, status="filled")
    await manager.update_order_status()

    assert positions.get_position("AAPL") == 10
    assert positions.avg_entry_prices["AAPL"] == pytest.approx((4 * 100.0 + 6 * 101.0) / 10)
    assert order["id"] not in manager.active_orders


async def test_sell_fills_reduce_position(scripted):
    manager, broker, positions = scripted
    positions.update_position("AAPL", 10, 100.0)

    order = await manager.place_limit_order("AAPL", "sell", 3, 105.0)
    broker.fill(order["id"], 3, 105.0, status="filled")
    await manager.update_order_status()

    assert positions.get_position("AAPL") == 7
    assert positions.realized_pnl == pytest.approx(3 * 5.0)


async def test_cancel_reconciles_fills_that_happened_before_cancel(scripted):
    manager, broker, positions = scripted
    order = await manager.place_limit_order("AAPL", "buy", 10, 100.0)

    # Order partially fills, then the strategy cancels it before the next status poll.
    broker.fill(order["id"], 3, 99.5)
    await manager.cancel_all_orders("AAPL")

    assert broker.cancelled == [order["id"]]
    assert manager.get_active_orders() == []
    assert positions.get_position("AAPL") == 3
    assert positions.avg_entry_prices["AAPL"] == pytest.approx(99.5)


async def test_simulated_fill_is_not_lost_when_cancelled_before_poll(order_manager):
    manager, positions = order_manager

    await manager.place_limit_order("AAPL", "buy", 5, 100.0)
    await manager.client.on_quote("AAPL", _quote(99.90, 99.95))
    await manager.cancel_all_orders("AAPL")

    assert positions.get_position("AAPL") == 5


async def test_canceled_order_without_fills_is_dropped(scripted):
    manager, broker, positions = scripted
    order = await manager.place_limit_order("AAPL", "buy", 10, 100.0)
    broker.orders[order["id"]].status = "canceled"

    await manager.update_order_status()

    assert manager.get_active_orders() == []
    assert positions.get_position("AAPL") == 0


class _StubMarketData:
    """Holds the latest quote per symbol, like MarketDataService.get_market_data."""

    def __init__(self, quotes=None):
        self.quotes = dict(quotes or {})

    def get_market_data(self, symbol):
        return self.quotes.get(symbol)


def _sim_client(quotes=None, fill_delay=None):
    return SimulatedTradingClient(market_data=_StubMarketData(quotes), fill_delay=fill_delay)


def _submit(client, side, qty, price, symbol="AAPL"):
    return client.submit_order(
        {"symbol": symbol, "qty": qty, "side": side, "type": "limit", "limit_price": price, "time_in_force": "day"}
    )


async def test_simulated_orders_rest_until_market_crosses():
    client = _sim_client({"AAPL": _quote(99.95, 100.05)})
    buy = await _submit(client, "buy", 5, 99.90)
    sell = await _submit(client, "sell", 5, 100.10)

    # Market moves around but never reaches either limit.
    for bid, ask in [(99.93, 100.03), (99.97, 100.07), (99.91, 100.01)]:
        await client.on_quote("AAPL", _quote(bid, ask))

    for order in (buy, sell):
        assert order.status == "new"
        assert order.filled_qty == 0
        assert order.filled_avg_price is None


async def test_simulated_buy_fills_at_limit_when_ask_drops_to_it():
    client = _sim_client({"AAPL": _quote(99.95, 100.05)})
    order = await _submit(client, "buy", 5, 99.90)

    await client.on_quote("AAPL", _quote(99.80, 99.90))  # ask == limit

    assert order.status == "filled"
    assert order.filled_qty == 5
    assert order.filled_avg_price == pytest.approx(99.90)  # resting order fills at its limit


async def test_simulated_sell_fills_at_limit_when_bid_rises_to_it():
    client = _sim_client({"AAPL": _quote(99.95, 100.05)})
    order = await _submit(client, "sell", 5, 100.10)

    await client.on_quote("AAPL", _quote(100.20, 100.30))  # bid gaps through the limit

    assert order.status == "filled"
    assert order.filled_avg_price == pytest.approx(100.10)


async def test_simulated_marketable_order_fills_on_submit_at_quote_price():
    client = _sim_client({"AAPL": _quote(99.95, 100.05)})

    buy = await _submit(client, "buy", 5, 100.50)
    sell = await _submit(client, "sell", 5, 99.00)

    assert (buy.status, buy.filled_avg_price) == ("filled", pytest.approx(100.05))
    assert (sell.status, sell.filled_avg_price) == ("filled", pytest.approx(99.95))


async def test_simulated_partial_fills_are_limited_by_quote_size():
    client = _sim_client({"AAPL": _quote(99.95, 100.05)})
    order = await _submit(client, "buy", 10, 99.90)

    crossing = _quote(99.80, 99.90, ask_size=4)
    await client.on_quote("AAPL", crossing)
    assert (order.status, order.filled_qty) == ("partially_filled", 4)

    # The same quote can't be consumed twice (e.g. once via callback, once via polling).
    await client.on_quote("AAPL", crossing)
    await client.get_order(order.id)
    assert order.filled_qty == 4

    await client.on_quote("AAPL", _quote(99.70, 99.85, ask_size=100))
    assert (order.status, order.filled_qty) == ("filled", 10)
    assert order.filled_avg_price == pytest.approx(99.90)


async def test_simulated_partial_fill_feeds_order_manager_incrementally():
    market_data = _StubMarketData({"AAPL": _quote(99.95, 100.05)})
    positions = PositionManager({"provider": "alpaca", "debug": True})
    manager = OrderManager({}, positions, client=SimulatedTradingClient(market_data=market_data, fill_delay=None))

    order = await manager.place_limit_order("AAPL", "buy", 10, 99.90)
    market_data.quotes["AAPL"] = _quote(99.80, 99.90, ask_size=3)
    await manager.update_order_status()  # polling picks up the crossing quote
    assert positions.get_position("AAPL") == 3
    assert order["id"] in manager.active_orders

    await manager.update_order_status()  # same quote again: no double count
    assert positions.get_position("AAPL") == 3

    # Cancel before the rest fills: the 3 shares stay, nothing more fills.
    await manager.cancel_all_orders("AAPL")
    await manager.client.on_quote("AAPL", _quote(99.00, 99.10))
    assert positions.get_position("AAPL") == 3
    assert manager.client.orders[order["id"]].status == "canceled"
    assert manager.client.orders[order["id"]].filled_qty == 3


async def test_simulated_fill_delay_keeps_order_off_the_book():
    client = _sim_client({"AAPL": _quote(99.95, 100.05)}, fill_delay=60)
    order = await _submit(client, "buy", 5, 100.50)  # marketable, but still in flight

    await client.on_quote("AAPL", _quote(99.80, 99.90))

    assert order.status == "new"
    assert order.filled_qty == 0


async def test_simulated_client_without_market_data_never_fills():
    client = SimulatedTradingClient(fill_delay=None)
    order = await _submit(client, "buy", 5, 1_000_000.0)

    assert (await client.get_order(order.id)).status == "new"


async def test_debug_order_manager_fills_from_market_data_service_quotes():
    market_data = MarketDataService({}, ["AAPL"], debug=True)
    positions = PositionManager({"provider": "alpaca", "debug": True})
    manager = OrderManager({}, positions, debug=True, market_data=market_data)
    manager.client.fill_delay = None

    await market_data._process_message("AAPL", _quote(99.95, 100.05))
    await manager.place_limit_order("AAPL", "buy", 5, 99.90)
    await manager.place_limit_order("AAPL", "sell", 5, 100.10)

    # Only the buy side gets crossed.
    await market_data._process_message("AAPL", _quote(99.85, 99.90))
    await manager.update_order_status()

    assert positions.get_position("AAPL") == 5
    assert [o["side"] for o in manager.get_active_orders()] == ["sell"]


async def test_alpaca_adapter_sends_limit_order_request():
    from alpaca.trading.enums import OrderSide, TimeInForce
    from alpaca.trading.requests import LimitOrderRequest

    class _FakeAlpacaClient:
        def __init__(self):
            self.submitted = []
            self.cancelled = []

        def submit_order(self, request):
            self.submitted.append(request)
            return SimpleNamespace(id="abc")

        def cancel_order_by_id(self, order_id):
            self.cancelled.append(order_id)

        def get_order_by_id(self, order_id):
            return SimpleNamespace(id=order_id, status="new")

    fake = _FakeAlpacaClient()
    position_manager = PositionManager({"provider": "alpaca", "debug": True})
    manager = OrderManager({}, position_manager, client=AlpacaTradingClient({}, client=fake))

    order = await manager.place_limit_order("AAPL", "sell", 3, 101.25)
    await manager.cancel_all_orders()

    (request,) = fake.submitted
    assert isinstance(request, LimitOrderRequest)
    assert request.symbol == "AAPL"
    assert request.side == OrderSide.SELL
    assert request.qty == 3
    assert request.limit_price == pytest.approx(101.25)
    assert request.time_in_force == TimeInForce.DAY
    assert fake.cancelled == [order["id"]]
