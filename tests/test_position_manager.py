import pytest

from market_maker.position_manager import PositionManager


@pytest.fixture
def position_manager():
    # debug=True skips the real Alpaca API connection in __init__.
    return PositionManager({"provider": "alpaca", "debug": True})


def test_opening_a_long_position(position_manager):
    position_manager.update_position("AAPL", 10, 100.0)

    assert position_manager.get_position("AAPL") == 10
    assert position_manager.avg_entry_prices["AAPL"] == pytest.approx(100.0)
    assert position_manager.realized_pnl == pytest.approx(0.0)


def test_adding_to_a_long_position_averages_price(position_manager):
    position_manager.update_position("AAPL", 10, 100.0)
    position_manager.update_position("AAPL", 5, 130.0)

    assert position_manager.get_position("AAPL") == 15
    assert position_manager.avg_entry_prices["AAPL"] == pytest.approx((10 * 100.0 + 5 * 130.0) / 15)


def test_partial_sell_realizes_pnl_and_keeps_avg_price(position_manager):
    position_manager.update_position("AAPL", 10, 100.0)

    position_manager.update_position("AAPL", -4, 120.0)

    assert position_manager.get_position("AAPL") == 6
    assert position_manager.avg_entry_prices["AAPL"] == pytest.approx(100.0)
    assert position_manager.realized_pnl == pytest.approx(4 * (120.0 - 100.0))


def test_closing_a_long_position_clears_avg_price(position_manager):
    position_manager.update_position("AAPL", 10, 100.0)

    position_manager.update_position("AAPL", -10, 110.0)

    assert position_manager.get_position("AAPL") == 0
    assert "AAPL" not in position_manager.avg_entry_prices
    assert position_manager.realized_pnl == pytest.approx(10 * (110.0 - 100.0))


def test_opening_and_covering_a_short_position(position_manager):
    position_manager.update_position("TSLA", -10, 200.0)
    assert position_manager.get_position("TSLA") == -10
    assert position_manager.avg_entry_prices["TSLA"] == pytest.approx(200.0)

    position_manager.update_position("TSLA", 4, 190.0)

    assert position_manager.get_position("TSLA") == -6
    assert position_manager.realized_pnl == pytest.approx(4 * (200.0 - 190.0))


def test_unrealized_pnl_for_long_and_short(position_manager):
    position_manager.update_position("AAPL", 10, 100.0)
    position_manager.update_position("TSLA", -10, 200.0)

    assert position_manager.get_unrealized_pnl("AAPL", 110.0) == pytest.approx(10 * (110.0 - 100.0))
    assert position_manager.get_unrealized_pnl("TSLA", 190.0) == pytest.approx(10 * (200.0 - 190.0))
    assert position_manager.get_unrealized_pnl("MSFT", 50.0) == 0.0


def test_exposure_bias(position_manager):
    assert position_manager.get_exposure_bias() == 0.0

    position_manager.update_position("AAPL", 10, 100.0)
    assert position_manager.get_exposure_bias() == pytest.approx(1.0)

    position_manager.update_position("TSLA", -10, 100.0)
    assert position_manager.get_exposure_bias() == pytest.approx(0.0)


class _StubMarketData:
    def __init__(self, prices):
        self._prices = prices

    def get_current_price(self, symbol):
        return self._prices.get(symbol)


def test_get_total_pnl_combines_realized_and_unrealized(position_manager):
    position_manager.update_position("AAPL", 10, 100.0)
    position_manager.update_position("AAPL", -5, 120.0)  # realizes 5 * 20 = 100

    market_data = _StubMarketData({"AAPL": 130.0})

    total_pnl = position_manager.get_total_pnl(market_data)

    expected_realized = 5 * (120.0 - 100.0)
    expected_unrealized = 5 * (130.0 - 100.0)
    assert total_pnl == pytest.approx(expected_realized + expected_unrealized)


def test_flipping_long_to_short_realizes_only_closed_shares(position_manager):
    position_manager.update_position("AAPL", 5, 100.0)

    position_manager.update_position("AAPL", -8, 110.0)

    assert position_manager.get_position("AAPL") == -3
    # Only the 5 long shares were closed; the extra 3 open a new short.
    assert position_manager.realized_pnl == pytest.approx(5 * (110.0 - 100.0))
    assert position_manager.avg_entry_prices["AAPL"] == pytest.approx(110.0)
    assert position_manager.long_exposure == pytest.approx(0.0)
    assert position_manager.short_exposure == pytest.approx(3 * 110.0)


def test_flipping_short_to_long_realizes_only_closed_shares(position_manager):
    position_manager.update_position("TSLA", -4, 200.0)

    position_manager.update_position("TSLA", 10, 190.0)

    assert position_manager.get_position("TSLA") == 6
    assert position_manager.realized_pnl == pytest.approx(4 * (200.0 - 190.0))
    assert position_manager.avg_entry_prices["TSLA"] == pytest.approx(190.0)


def test_exposure_is_summed_across_symbols(position_manager):
    position_manager.update_position("AAPL", 10, 100.0)
    position_manager.update_position("MSFT", 5, 200.0)
    position_manager.update_position("TSLA", -2, 250.0)
    position_manager.update_position("NVDA", -4, 50.0)

    assert position_manager.long_exposure == pytest.approx(10 * 100.0 + 5 * 200.0)
    assert position_manager.short_exposure == pytest.approx(2 * 250.0 + 4 * 50.0)

    position_manager.update_position("AAPL", -10, 105.0)  # close AAPL

    assert position_manager.long_exposure == pytest.approx(5 * 200.0)
    assert position_manager.short_exposure == pytest.approx(2 * 250.0 + 4 * 50.0)
