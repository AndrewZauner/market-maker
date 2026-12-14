import pytest

from market_maker.strategy import MarketMakingStrategy


MM_PARAMS = {
    "spread_factor": 0.2,
    "order_size": 2,
    "order_refresh_seconds": 10,
    "min_spread_bps": 5,
    "market_bias_threshold": 0.005,
    "max_bias_adjustment": 0.2,
}


class _FakeConfigManager:
    def __init__(self, symbols):
        self._symbols = symbols

    def get_symbols(self):
        return self._symbols

    def get_market_making_params(self):
        return MM_PARAMS


class _FakeMarketDataService:
    def __init__(self, bid, ask):
        self._data = {"bid": bid, "ask": ask}
        self.callback = None

    def get_market_data(self, symbol):
        return self._data

    def register_callback(self, callback):
        self.callback = callback


class _FakePositionManager:
    def __init__(self, position=0):
        self._position = position

    def get_position(self, symbol):
        return self._position


class _FakeRiskManager:
    """Always allows the requested quantity, unchanged."""

    def get_market_bias(self):
        return 0

    def check_position_limits(self, symbol, price, quantity, market_data_service=None):
        return True, quantity


class _RecordingOrderManager:
    def __init__(self):
        self.placed = []
        self.cancelled = []

    async def cancel_all_orders(self, symbol=None):
        self.cancelled.append(symbol)

    async def place_limit_order(self, symbol, side, quantity, price):
        self.placed.append((symbol, side, quantity, price))


def make_strategy(bid=99.0, ask=101.0, position=0):
    config_manager = _FakeConfigManager(["AAPL"])
    market_data_service = _FakeMarketDataService(bid, ask)
    position_manager = _FakePositionManager(position)
    order_manager = _RecordingOrderManager()
    risk_manager = _FakeRiskManager()

    strategy = MarketMakingStrategy(
        config_manager, market_data_service, position_manager, order_manager, risk_manager
    )
    return strategy, order_manager


async def test_initialize_registers_market_data_callback():
    strategy, _ = make_strategy()

    await strategy.initialize()

    assert strategy.market_data_service.callback == strategy.on_market_data_update


async def test_refresh_orders_quotes_symmetric_spread_around_mid():
    # mid=100, spread=2, spread_factor=0.2 -> half_spread = max(2*0.8/2, min_half_spread) = 0.8
    strategy, order_manager = make_strategy(bid=99.0, ask=101.0, position=0)

    await strategy.refresh_orders("AAPL")

    assert order_manager.cancelled == ["AAPL"]
    assert ("AAPL", "buy", 2, 99.2) in order_manager.placed
    assert ("AAPL", "sell", 2, 100.8) in order_manager.placed


async def test_refresh_orders_skews_size_toward_flattening_a_long_position():
    # current_position=10, base_order_size=2 -> position_skew = min(10/(2*10), 0.9) = 0.5
    strategy, order_manager = make_strategy(bid=99.0, ask=101.0, position=10)

    await strategy.refresh_orders("AAPL")

    buy_order = next(o for o in order_manager.placed if o[1] == "buy")
    sell_order = next(o for o in order_manager.placed if o[1] == "sell")
    assert buy_order[2] == 1  # buy size reduced
    assert sell_order[2] == 3  # sell size increased to unwind the long


async def test_refresh_orders_skips_missing_market_data():
    strategy, order_manager = make_strategy()
    strategy.market_data_service._data = None

    await strategy.refresh_orders("AAPL")

    assert order_manager.placed == []
    assert order_manager.cancelled == []


async def test_market_data_update_does_not_requote_when_trading_halted():
    strategy, order_manager = make_strategy()
    strategy.risk_manager.trading_allowed = False

    await strategy.on_market_data_update("AAPL", {"bid": 99.0, "ask": 101.0})

    assert order_manager.placed == []
    assert order_manager.cancelled == []


async def test_refresh_orders_does_not_quote_on_stale_data(monkeypatch):
    monkeypatch.setitem(MM_PARAMS, "max_quote_age_seconds", 15)
    strategy, order_manager = make_strategy()
    strategy.market_data_service.get_quote_age = lambda symbol: 20.0

    await strategy.refresh_orders("AAPL")

    assert order_manager.placed == []
    assert order_manager.cancelled == ["AAPL"]
