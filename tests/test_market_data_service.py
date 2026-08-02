from market_maker.market_data_service import (
    AlpacaMarketDataSource,
    MarketDataService,
    SimulatedMarketDataSource,
)


def test_debug_mode_uses_simulated_data_source():
    service = MarketDataService({"key": "x", "secret": "y"}, ["AAPL"], debug=True)

    assert isinstance(service.data_source, SimulatedMarketDataSource)


def test_live_mode_uses_alpaca_data_source():
    service = MarketDataService({"key": "x", "secret": "y"}, ["AAPL"], debug=False)

    assert isinstance(service.data_source, AlpacaMarketDataSource)


def test_spy_is_always_added_to_the_symbol_list():
    service = MarketDataService({}, ["AAPL", "MSFT"], debug=True)

    assert "SPY" in service.symbols


def test_spy_is_not_duplicated_if_already_present():
    service = MarketDataService({}, ["AAPL", "SPY"], debug=True)

    assert service.symbols.count("SPY") == 1


async def test_process_message_stores_data_and_notifies_callbacks():
    service = MarketDataService({}, ["AAPL"], debug=True)
    received = []

    async def callback(symbol, quote):
        received.append((symbol, quote))

    service.register_callback(callback)
    await service._process_message("AAPL", {"bid": 100.0, "ask": 101.0})

    assert service.get_market_data("AAPL") == {"bid": 100.0, "ask": 101.0}
    assert service.get_current_price("AAPL") == 100.5
    assert service.get_current_spread("AAPL") == 1.0
    assert received == [("AAPL", {"bid": 100.0, "ask": 101.0})]


def test_get_current_price_returns_none_without_data():
    service = MarketDataService({}, ["AAPL"], debug=True)

    assert service.get_current_price("AAPL") is None
    assert service.get_current_spread("AAPL") is None
