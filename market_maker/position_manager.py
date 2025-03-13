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


class PositionManager:
    """Manages and tracks positions"""
    
    def __init__(self, api_config: dict):
        self.api_config = api_config
        self.positions = {}  # Symbol -> position size (shares)
        self.avg_entry_prices = {}  # Symbol -> average entry price
        self.realized_pnl = 0.0
        self.initial_cash = 0.0
        self.current_cash = 0.0
        
        # Initialize API connection
        self._init_api_connection()
    
    def _init_api_connection(self):
        """Initialize connection to broker API"""
        provider = self.api_config["provider"].lower()
        
        if provider == "alpaca":
            try:
                from alpaca.trading.client import TradingClient
                from alpaca.trading.requests import GetAssetsRequest
                from alpaca.trading.enums import AssetClass
                
                # Initialize Alpaca trading client
                self.client = TradingClient(
                    api_key=self.api_config["key"],
                    secret_key=self.api_config["secret"],
                    paper=self.api_config.get("paper_trading", True)
                )
                
                # Get account information
                account = self.client.get_account()
                self.initial_cash = float(account.cash)
                self.current_cash = self.initial_cash
                logger.info(f"Account connected. Cash balance: ${self.initial_cash}")
                
                # Get current positions
                positions = self.client.get_all_positions()
                for position in positions:
                    symbol = position.symbol
                    qty = int(position.qty)
                    avg_price = float(position.avg_entry_price)
                    self.positions[symbol] = qty
                    self.avg_entry_prices[symbol] = avg_price
                    logger.info(f"Existing position: {symbol}, {qty} shares, avg price: ${avg_price}")
                
            except ImportError:
                logger.error("Alpaca SDK not installed. Run 'pip install alpaca-py'")
            except Exception as e:
                logger.error(f"Error connecting to Alpaca API: {e}")
        else:
            logger.error(f"Unsupported API provider: {provider}")
    
    def update_position(self, symbol: str, quantity: int, price: float):
        """Update position after a trade"""
        current_position = self.positions.get(symbol, 0)
        current_avg_price = self.avg_entry_prices.get(symbol, 0.0)
        
        # Calculate new position
        new_position = current_position + quantity
        
        # Calculate new average price (for buys) or realized P&L (for sells)
        if quantity > 0:  # Buy
            # Update average price
            total_cost = (current_position * current_avg_price) + (quantity * price)
            new_avg_price = total_cost / new_position if new_position != 0 else 0.0
            self.avg_entry_prices[symbol] = new_avg_price
        else:  # Sell
            # Calculate realized P&L
            if current_position > 0:
                # Selling long position
                realized_pnl = abs(quantity) * (price - current_avg_price)
                self.realized_pnl += realized_pnl
                
                if new_position == 0:
                    # Position closed
                    self.avg_entry_prices[symbol] = 0.0
                # Avg price stays the same if partially closing
            elif current_position < 0 and quantity < 0:
                # Adding to short position
                total_cost = (abs(current_position) * current_avg_price) + (abs(quantity) * price)
                new_avg_price = total_cost / abs(new_position) if new_position != 0 else 0.0
                self.avg_entry_prices[symbol] = new_avg_price
            elif current_position < 0 and quantity > 0:
                # Covering short position
                realized_pnl = abs(quantity) * (current_avg_price - price)
                self.realized_pnl += realized_pnl
                
                if new_position == 0:
                    # Position closed
                    self.avg_entry_prices[symbol] = 0.0
                # Avg price stays the same if partially covering
        
        # Update cash
        self.current_cash -= quantity * price
        
        # Update position
        self.positions[symbol] = new_position
        
        logger.info(f"Position updated: {symbol}, {new_position} shares, avg price: ${self.avg_entry_prices.get(symbol, 0.0):.2f}, realized P&L: ${self.realized_pnl:.2f}")
        
    def get_position(self, symbol: str) -> int:
        """Get current position size for a symbol"""
        return self.positions.get(symbol, 0)
    
    def get_position_value(self, symbol: str, current_price: float) -> float:
        """Get current position value for a symbol"""
        position = self.positions.get(symbol, 0)
        return position * current_price
    
    def get_unrealized_pnl(self, symbol: str, current_price: float) -> float:
        """Get unrealized P&L for a symbol"""
        position = self.positions.get(symbol, 0)
        avg_price = self.avg_entry_prices.get(symbol, 0.0)
        
        if position > 0:  # Long position
            return position * (current_price - avg_price)
        elif position < 0:  # Short position
            return abs(position) * (avg_price - current_price)
        return 0.0
    
    def get_total_position_value(self, market_data_service) -> float:
        """Get total position value across all symbols"""
        total_value = 0.0
        for symbol, position in self.positions.items():
            if position != 0:
                price = market_data_service.get_current_price(symbol)
                if price:
                    total_value += abs(position * price)
        return total_value
    
    def get_total_unrealized_pnl(self, market_data_service) -> float:
        """Get total unrealized P&L across all symbols"""
        total_pnl = 0.0
        for symbol, position in self.positions.items():
            if position != 0:
                price = market_data_service.get_current_price(symbol)
                if price:
                    total_pnl += self.get_unrealized_pnl(symbol, price)
        return total_pnl
    
    def get_total_pnl(self, market_data_service) -> float:
        """Get total P&L (realized + unrealized)"""
        return self.realized_pnl + self.get_total_unrealized_pnl(market_data_service)
    
    def get_exposure_bias(self) -> float:
        """Calculate the long/short bias of the portfolio
        Returns a value between -1 (all short) and 1 (all long)
        """
        long_value = 0.0
        short_value = 0.0
        
        for symbol, position in self.positions.items():
            if position > 0:
                avg_price = self.avg_entry_prices.get(symbol, 0.0)
                long_value += position * avg_price
            elif position < 0:
                avg_price = self.avg_entry_prices.get(symbol, 0.0)
                short_value += abs(position) * avg_price
        
        total_value = long_value + short_value
        if total_value == 0:
            return 0.0
        
        # Calculate bias (-1 to 1)
        bias = (long_value - short_value) / total_value
        return bias
