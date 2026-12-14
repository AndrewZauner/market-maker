import asyncio
import logging
import os
from market_maker.config_manager import ConfigManager
from market_maker.position_manager import PositionManager
from market_maker.market_data_service import MarketDataService
from market_maker.order_manager import OrderManager
from market_maker.risk_manager import RiskManager
from market_maker.strategy import MarketMakingStrategy
from time import time

# Custom formatter to include mode
class ModeFormatter(logging.Formatter):
    def __init__(self, fmt, debug_mode):
        super().__init__(fmt)
        self.debug_mode = debug_mode

    def format(self, record):
        record.mode = "DEBUG" if self.debug_mode else "LIVE"
        return super().format(record)

# Setup logging with mode
def setup_logging(debug_mode):
    formatter = ModeFormatter(
        fmt='%(asctime)s - %(mode)s - %(name)s - %(levelname)s - %(message)s',
        debug_mode=debug_mode
    )
    logging.basicConfig(
        level=logging.INFO,
        handlers=[
            logging.FileHandler("logs/market_maker.log"),  # Relative path for Windows
            logging.StreamHandler()
        ]
    )
    for handler in logging.getLogger().handlers:
        handler.setFormatter(formatter)

logger = logging.getLogger("MarketMaker")


async def cancel_stale_orders(order_manager, market_data_service, max_quote_age: float):
    """Cancel resting orders for any symbol whose quotes have stopped arriving.

    The strategy only requotes when a new quote comes in, so if the feed dies
    (disconnect, halted symbol) orders would otherwise rest at old prices.
    """
    symbols = {o["symbol"] for o in order_manager.get_active_orders()}
    for symbol in sorted(symbols):
        age = market_data_service.get_quote_age(symbol)
        if age is None or age > max_quote_age:
            logger.warning(f"No fresh quote for {symbol} ({'never' if age is None else f'{age:.0f}s ago'}); cancelling its orders")
            await order_manager.cancel_all_orders(symbol)


async def run_risk_checks(order_manager, risk_manager, market_data_service,
                          max_quote_age: float = None) -> bool:
    """One pass of fill/risk bookkeeping. Returns whether trading is allowed.

    If a risk limit has halted trading, every resting order is cancelled so
    nothing keeps filling after the stop.
    """
    await order_manager.update_order_status()
    risk_manager.check_daily_reset()
    trading_allowed = risk_manager.update_pnl_limits(market_data_service)
    risk_manager.update_market_bias(market_data_service)

    if not trading_allowed and order_manager.get_active_orders():
        logger.warning("Trading halted by risk limits: cancelling all open orders")
        await order_manager.cancel_all_orders()
    elif max_quote_age is not None:
        await cancel_stale_orders(order_manager, market_data_service, max_quote_age)
    return trading_allowed


async def shutdown(order_manager, market_data_service, market_data_task=None):
    """Cancel every order the bot placed and stop market data."""
    logger.info("Shutting down: cancelling all open orders")
    try:
        await order_manager.cancel_all_orders()
    except Exception as e:
        logger.error(f"Error cancelling orders during shutdown: {e}")
    market_data_service.stop()
    if market_data_task is not None:
        market_data_task.cancel()


async def main():
    config_manager = ConfigManager()
    debug = config_manager.get_debug_mode()
    setup_logging(debug)

    api_config = config_manager.get_api_config()
    symbols = config_manager.get_symbols()

    position_manager = PositionManager({**api_config, "debug": debug})
    market_data_service = MarketDataService(api_config, symbols, debug=debug)
    # In debug mode the simulated broker watches these quotes to decide when orders fill.
    order_manager = OrderManager(api_config, position_manager, debug=debug, market_data=market_data_service)

    risk_manager = RiskManager(config_manager, position_manager)
    strategy = MarketMakingStrategy(config_manager, market_data_service, position_manager, order_manager, risk_manager)

    await strategy.initialize()
    market_data_task = asyncio.create_task(market_data_service.connect())

    logger.info(f"Market maker started{' in debug mode' if debug else ''}")
    last_log_time = time()
    log_interval = 60
    max_quote_age = config_manager.get_market_making_params()["max_quote_age_seconds"]

    try:
        while True:
            try:
                await run_risk_checks(order_manager, risk_manager, market_data_service, max_quote_age)

                current_time = time()
                if current_time - last_log_time >= log_interval:
                    positions = {symbol: position_manager.get_position(symbol) for symbol in symbols}
                    logger.info(f"Current Positions: {positions}")
                    active_orders = order_manager.get_active_orders()
                    buys = [o for o in active_orders if o["side"] == "buy"]
                    sells = [o for o in active_orders if o["side"] == "sell"]
                    logger.info(f"Recent Buys: {len(buys)} orders - {buys}")
                    logger.info(f"Recent Sells: {len(sells)} orders - {sells}")
                    pnl = position_manager.get_total_pnl(market_data_service)
                    logger.info(f"Current P&L: ${pnl:.2f}")
                    last_log_time = current_time

                await asyncio.sleep(1)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"Error in main loop: {e}")
                await asyncio.sleep(5)
    finally:
        # Runs on Ctrl+C (asyncio.run cancels this task) or any fatal error,
        # so quotes are never left resting at the broker unattended.
        await shutdown(order_manager, market_data_service, market_data_task)


if __name__ == "__main__":
    os.makedirs("logs", exist_ok=True)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass