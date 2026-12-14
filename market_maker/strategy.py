import logging
from market_maker.config_manager import ConfigManager
from market_maker.position_manager import PositionManager
from market_maker.market_data_service import MarketDataService
from market_maker.order_manager import OrderManager
from market_maker.risk_manager import RiskManager
from datetime import datetime
import time

# Logger setup moved to main.py, so just use the existing logger
logger = logging.getLogger("MarketMaker")

class MarketMakingStrategy:
    """Implements the market making strategy logic"""
    
    def __init__(
        self, 
        config_manager: ConfigManager,
        market_data_service: MarketDataService,
        position_manager: PositionManager,
        order_manager: OrderManager,
        risk_manager: RiskManager,
        clock=None,
    ):
        # Zero-arg callable returning epoch seconds; backtests pass a replay clock.
        self._now = clock or (lambda: time.time())
        self.config_manager = config_manager
        self.market_data_service = market_data_service
        self.position_manager = position_manager
        self.order_manager = order_manager
        self.risk_manager = risk_manager
        
        self.symbols = config_manager.get_symbols()
        self.market_making_params = config_manager.get_market_making_params()
        
        self.last_order_refresh = {symbol: 0 for symbol in self.symbols}
    
    async def initialize(self):
        """Initialize the strategy"""
        self.market_data_service.register_callback(self.on_market_data_update)
        logger.info("Market making strategy initialized")
    
    async def on_market_data_update(self, symbol: str, data: dict):
        """Handle market data updates"""
        if symbol not in self.symbols:
            return
        if not getattr(self.risk_manager, "trading_allowed", True):
            return  # halted by a risk limit; don't requote
        
        current_time = int(self._now() * 1000)  # Milliseconds
        refresh_seconds = self.market_making_params["order_refresh_seconds"]
        
        if current_time - self.last_order_refresh.get(symbol, 0) > refresh_seconds * 1000:
            await self.refresh_orders(symbol)
            self.last_order_refresh[symbol] = current_time
    
    async def refresh_orders(self, symbol: str):
        market_data = self.market_data_service.get_market_data(symbol)
        if not market_data:
            logger.warning(f"No market data available for {symbol}")
            return

        max_age = self.market_making_params.get("max_quote_age_seconds")
        get_age = getattr(self.market_data_service, "get_quote_age", None)
        age = get_age(symbol) if get_age else None
        if max_age is not None and age is not None and age > max_age:
            logger.warning(f"Quote for {symbol} is {age:.0f}s old; not quoting")
            await self.order_manager.cancel_all_orders(symbol)
            return
        
        bid_price = market_data["bid"]
        ask_price = market_data["ask"]
        mid_price = (bid_price + ask_price) / 2
        spread = ask_price - bid_price
        
        spread_factor = self.market_making_params["spread_factor"]
        min_spread_bps = self.market_making_params["min_spread_bps"] / 10000
        
        min_half_spread = max(min_spread_bps * mid_price, 0.01)
        half_spread = max(spread * (1 - spread_factor) / 2, min_half_spread)
        
        buy_price = round(mid_price - half_spread, 2)
        sell_price = round(mid_price + half_spread, 2)
        
        base_order_size = self.market_making_params["order_size"]
        current_position = self.position_manager.get_position(symbol)
        
        try:
            market_bias = self.risk_manager.get_market_bias() or 0
        except AttributeError:
            market_bias = 0
            logger.warning("Market bias not implemented in RiskManager, using 0")
        
        await self.order_manager.cancel_all_orders(symbol)
        
        buy_size = base_order_size
        sell_size = base_order_size
        
        if current_position > 0:
            position_skew = min(abs(current_position) / (base_order_size * 10), 0.9)
            sell_size = int(base_order_size * (1 + position_skew))
            buy_size = int(base_order_size * (1 - position_skew))
        elif current_position < 0:
            position_skew = min(abs(current_position) / (base_order_size * 10), 0.9)
            buy_size = int(base_order_size * (1 + position_skew))
            sell_size = int(base_order_size * (1 - position_skew))
        
        if market_bias != 0:
            bias_skew = min(max(market_bias, -0.5), 0.5)
            if bias_skew < 0:
                sell_size = int(sell_size * (1 + abs(bias_skew)))
                buy_size = int(buy_size * (1 - abs(bias_skew)))
            else:
                buy_size = int(buy_size * (1 + bias_skew))
                sell_size = int(sell_size * (1 - bias_skew))
        
        buy_size = max(buy_size, 1)
        sell_size = max(sell_size, 1)
        
        # Pass market_data_service to check_position_limits
        buy_allowed, adjusted_buy_size = self.risk_manager.check_position_limits(symbol, buy_price, buy_size, self.market_data_service)
        sell_allowed, adjusted_sell_size = self.risk_manager.check_position_limits(symbol, sell_price, -sell_size, self.market_data_service)
        
        if buy_allowed and adjusted_buy_size > 0:
            await self.order_manager.place_limit_order(symbol, "buy", adjusted_buy_size, buy_price)
        else:
            logger.debug(f"Buy order for {symbol} not placed: allowed={buy_allowed}, size={adjusted_buy_size}")
        
        if sell_allowed and adjusted_sell_size < 0:
            await self.order_manager.place_limit_order(symbol, "sell", abs(adjusted_sell_size), sell_price)
        else:
            logger.debug(f"Sell order for {symbol} not placed: allowed={sell_allowed}, size={adjusted_sell_size}")
        
        logger.info(f"Orders refreshed for {symbol}: Buy {adjusted_buy_size if buy_allowed else 0} @ ${buy_price:.2f}, Sell {abs(adjusted_sell_size) if sell_allowed else 0} @ ${sell_price:.2f}")