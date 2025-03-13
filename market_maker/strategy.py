from market_maker.config_manager import ConfigManager
from market_maker.position_manager import PositionManager
from market_maker.market_data_service import MarketDataService
from market_maker.order_manager import OrderManager
from market_maker.risk_manager import RiskManager
from datetime import time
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



class MarketMakingStrategy:
    """Implements the market making strategy logic"""
    
    def __init__(
        self, 
        config_manager: ConfigManager,
        market_data_service: MarketDataService,
        position_manager: PositionManager,
        order_manager: OrderManager,
        risk_manager: RiskManager
    ):
        self.config_manager = config_manager
        self.market_data_service = market_data_service
        self.position_manager = position_manager
        self.order_manager = order_manager
        self.risk_manager = risk_manager
        
        self.symbols = config_manager.get_symbols()
        self.market_making_params = config_manager.get_market_making_params()
        
        self.last_order_refresh = {}  # symbol -> timestamp
        for symbol in self.symbols:
            self.last_order_refresh[symbol] = 0
    
    async def initialize(self):
        """Initialize the strategy"""
        # Register for market data updates
        self.market_data_service.register_callback(self.on_market_data_update)
        
        logger.info("Market making strategy initialized")
    
    async def on_market_data_update(self, symbol: str, data: dict):
        """Handle market data updates"""
        # Only process for our trading symbols
        if symbol not in self.symbols:
            return
        
        current_time = time.time()
        refresh_seconds = self.market_making_params["order_refresh_seconds"]
        
        # Check if it's time to refresh orders
        if current_time - self.last_order_refresh.get(symbol, 0) > refresh_seconds:
            await self.refresh_orders(symbol)
            self.last_order_refresh[symbol] = current_time
    
    async def refresh_orders(self, symbol: str):
        """Refresh orders for a symbol"""
        # Get current market data
        market_data = self.market_data_service.get_market_data(symbol)
        if not market_data:
            logger.warning(f"No market data available for {symbol}")
            return
        
        # Get bid/ask prices
        bid_price = market_data["bid"]
        ask_price = market_data["ask"]
        mid_price = (bid_price + ask_price) / 2
        spread = ask_price - bid_price
        
        # Calculate our order prices with some spread improvement
        spread_factor = self.market_making_params["spread_factor"]
        min_spread_bps = self.market_making_params["min_spread_bps"] / 10000  # Convert to decimal
        
        # Ensure minimum spread
        min_half_spread = max(min_spread_bps * mid_price, 0.01)  # At least 1 cent
        
        # Calculate our prices, improving on the current spread by spread_factor
        half_spread = max(spread * (1 - spread_factor) / 2, min_half_spread)
        
        # Our buy price slightly higher than market bid
        buy_price = round(mid_price - half_spread, 2)
        # Our sell price slightly lower than market ask
        sell_price = round(mid_price + half_spread, 2)
        
        # Get order size
        base_order_size = self.market_making_params["order_size"]
        
        # Get current position
        current_position = self.position_manager.get_position(symbol)
        
        # Apply market bias adjustment
        market_bias = self.risk_manager.get_market_bias()
        
        # Cancel existing orders for this symbol
        await self.order_manager.cancel_all_orders(symbol)
        
        # Adjust order sizes based on current inventory and market bias
        bias_skew = market_bias
        
        # Default to equal buy/sell sizes
        buy_size = base_order_size
        sell_size = base_order_size
        
        # If we have long position, increase sell size
        if current_position > 0:
            position_skew = min(abs(current_position) / (base_order_size * 10), 0.9)  # Cap at 90%
            sell_size = int(base_order_size * (1 + position_skew))
            buy_size = int(base_order_size * (1 - position_skew))
        # If we have short position, increase buy size
        elif current_position < 0:
            position_skew = min(abs(current_position) / (base_order_size * 10), 0.9)  # Cap at 90%
            buy_size = int(base_order_size * (1 + position_skew))
            sell_size = int(base_order_size * (1 - position_skew))
        
        # Apply market bias adjustment
        if bias_skew != 0:
            bias_skew = min(max(bias_skew, -0.5), 0.5)  # Limit to ±50%
            
            # Adjust order sizes based on market bias
            if bias_skew < 0:  # Bias toward short
                sell_size = int(sell_size * (1 + abs(bias_skew)))
                buy_size = int(buy_size * (1 - abs(bias_skew)))
            else:  # Bias toward long
                buy_size = int(buy_size * (1 + bias_skew))
                sell_size = int(sell_size * (1 - bias_skew))
        
        # Ensure minimum sizes
        buy_size = max(buy_size, 1)
        sell_size = max(sell_size, 1)
        
        # Check risk limits for buy order
        buy_allowed, adjusted_buy_size = self.risk_manager.check_position_limits(symbol, buy_price, buy_size)
        
        # Check risk limits for sell order
        sell_allowed, adjusted_sell_size = self.risk_manager.check_position_limits(symbol, sell_price, -sell_size)
        
        # Place buy order if allowed
        if buy_allowed and adjusted_buy_size > 0:
            await self.order_manager.place_limit_order(symbol, "buy", adjusted_buy_size, buy_price)
        
        # Place sell order if allowed
        if sell_allowed and adjusted_sell_size < 0:
            await self.order_manager.place_limit_order(symbol, "sell", abs(adjusted_sell_size), sell_price)
        
        logger.info(f"Orders refreshed for {symbol}: Buy {adjusted_buy_size if buy_allowed else 0} @ ${buy_price:.2f}, Sell {abs(adjusted_sell_size) if sell_allowed else 0} @ ${sell_price:.2f}")