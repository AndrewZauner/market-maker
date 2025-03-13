from market_maker.config_manager import ConfigManager
from market_maker.position_manager import PositionManager
from market_maker.market_data_service import MarketDataService
from market_maker.order_manager import OrderManager
from market_maker.risk_manager import RiskManager
from market_maker.strategy import MarketMakingStrategy
import asyncio
import logging

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler("market_maker.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger("MarketMaker")


async def main():
    """Main function to run the market maker"""
    try:
        # Initialize components
        config_manager = ConfigManager()
        logger.info("Initializing market maker...")
        
        # Get configuration
        api_config = config_manager.get_api_config()
        symbols = config_manager.get_symbols()
        
        # Initialize components
        position_manager = PositionManager(api_config)
        order_manager = OrderManager(api_config, position_manager)
        market_data_service = MarketDataService(api_config, symbols)
        risk_manager = RiskManager(config_manager, position_manager)
        
        # Initialize strategy
        strategy = MarketMakingStrategy(
            config_manager,
            market_data_service,
            position_manager,
            order_manager,
            risk_manager
        )
        
        await strategy.initialize()
        
        # Start websocket connection for market data in a separate task
        market_data_task = asyncio.create_task(market_data_service.connect())
        
        # Main loop
        logger.info("Market maker started")
        
        while True:
            try:
                # Update order status
                await order_manager.update_order_status()
                
                # Update risk metrics
                trading_allowed = risk_manager.update_pnl_limits(market_data_service)
                
                # Check for daily reset
                risk_manager.check_daily_reset()
                
                # Update market bias (market conditions)
                risk_manager.update_market_bias(market_data_service)
                
                # Sleep to avoid CPU usage
                await asyncio.sleep(1)
                
            except Exception as e:
                logger.error(f"Error in main loop: {e}")
                await asyncio.sleep(5)
    
    except KeyboardInterrupt:
        logger.info("Market maker stopping...")
    except Exception as e:
        logger.error(f"Fatal error: {e}")
    finally:
        # Clean up
        if 'market_data_service' in locals():
            market_data_service.stop()
        
        if 'market_data_task' in locals():
            market_data_task.cancel()
        
        logger.info("Market maker stopped")


if __name__ == "__main__":
    asyncio.run(main())