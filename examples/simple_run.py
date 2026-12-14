"""Minimal end-to-end example using the actual market_maker package (not the
standalone simulator in backtest.py) against simulated market data.

No API keys or network access required. Run from the repo root:

    python examples/simple_run.py

It wires up the same components main.py uses (ConfigManager, PositionManager,
MarketDataService, OrderManager, RiskManager, MarketMakingStrategy), runs the
strategy for a short, fixed window in debug mode, and prints a final summary.
The simulated broker fills an order only when the simulated market crosses its
limit price, so expect far fewer fills than orders placed.
"""

import asyncio
import logging
import os
import sys

# Allow running this script directly (`python examples/simple_run.py`) without
# installing the package, by putting the repo root on sys.path.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from market_maker.config_manager import ConfigManager
from market_maker.market_data_service import MarketDataService
from market_maker.order_manager import OrderManager
from market_maker.position_manager import PositionManager
from market_maker.risk_manager import RiskManager
from market_maker.strategy import MarketMakingStrategy

RUN_SECONDS = 20


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    logger = logging.getLogger("MarketMaker")

    # ConfigManager falls back to its built-in defaults when config.json is
    # missing, and MARKET_MAKER_DEBUG=true forces the simulated data/trading
    # path regardless of what's in the config file.
    config_manager = ConfigManager()
    debug = True
    api_config = {**config_manager.get_api_config(), "debug": debug}
    symbols = config_manager.get_symbols()[:3]  # keep the demo output short

    position_manager = PositionManager(api_config)
    market_data_service = MarketDataService(api_config, symbols, debug=debug)
    # In debug mode the simulated broker watches these quotes to decide when orders fill.
    order_manager = OrderManager(api_config, position_manager, debug=debug, market_data=market_data_service)
    risk_manager = RiskManager(config_manager, position_manager)
    strategy = MarketMakingStrategy(
        config_manager, market_data_service, position_manager, order_manager, risk_manager
    )

    await strategy.initialize()
    market_data_task = asyncio.create_task(market_data_service.connect())

    logger.info(f"Running simulated market maker for {RUN_SECONDS}s on {symbols}...")

    end_time = asyncio.get_event_loop().time() + RUN_SECONDS
    while asyncio.get_event_loop().time() < end_time:
        await order_manager.update_order_status()
        risk_manager.update_pnl_limits(market_data_service)
        risk_manager.update_market_bias(market_data_service)
        await asyncio.sleep(1)

    market_data_service.stop()
    market_data_task.cancel()

    print("\n--- Final summary ---")
    for symbol in symbols:
        position = position_manager.get_position(symbol)
        price = market_data_service.get_current_price(symbol)
        print(f"{symbol}: position={position}, last price={price}")
    print(f"Total P&L: ${position_manager.get_total_pnl(market_data_service):.2f}")
    print(f"Open orders: {len(order_manager.get_active_orders())}")
    # The simulated broker only fills an order once the market crosses its
    # limit (ask <= buy limit, bid >= sell limit), so most quotes never fill.
    sim_orders = list(order_manager.client.orders.values())
    filled = [o for o in sim_orders if o.filled_qty > 0]
    print(f"Orders placed: {len(sim_orders)}, orders with fills: {len(filled)} "
          f"({sum(o.filled_qty < o.qty for o in filled)} only partially filled)")


if __name__ == "__main__":
    asyncio.run(main())
