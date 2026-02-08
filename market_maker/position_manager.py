import logging
from typing import Dict

logger = logging.getLogger("MarketMaker")

class PositionManager:
    """Manages and tracks positions"""
    
    def __init__(self, api_config: dict):
        self.api_config = api_config
        self.positions: Dict[str, int] = {}
        self.avg_entry_prices: Dict[str, float] = {}
        self.realized_pnl = 0.0
        self.initial_cash = 0.0
        self.current_cash = 0.0
        self.long_exposure = 0.0  # Total value of long positions
        self.short_exposure = 0.0  # Total value of short positions
        
        if not api_config.get("debug", False):
            self._init_api_connection()
        else:
            logger.info("Running in debug mode, skipping real API connection")
    
    def _init_api_connection(self):
        provider = self.api_config["provider"].lower()
        if provider == "alpaca":
            try:
                from alpaca.trading.client import TradingClient
                self.client = TradingClient(
                    api_key=self.api_config["key"],
                    secret_key=self.api_config["secret"],
                    paper=self.api_config.get("paper_trading", True)
                )
                account = self.client.get_account()
                self.initial_cash = float(account.cash)
                self.current_cash = self.initial_cash
                logger.info(f"Account connected. Cash balance: ${self.initial_cash}")
                
                positions = self.client.get_all_positions()
                for position in positions:
                    symbol = position.symbol
                    qty = int(position.qty)
                    avg_price = float(position.avg_entry_price)
                    self.positions[symbol] = qty
                    self.avg_entry_prices[symbol] = avg_price
                    if qty > 0:
                        self.long_exposure += qty * avg_price
                    elif qty < 0:
                        self.short_exposure += abs(qty * avg_price)
                    logger.info(f"Existing position: {symbol}, {qty} shares, avg price: ${avg_price}")
            except ImportError:
                logger.error("Alpaca SDK not installed. Run 'pip install alpaca-py'")
            except Exception as e:
                logger.error(f"Error connecting to Alpaca API: {e}")
        else:
            logger.error(f"Unsupported API provider: {provider}")
    
    def update_position(self, symbol: str, quantity: int, price: float):
        current_position = self.positions.get(symbol, 0)
        current_avg_price = self.avg_entry_prices.get(symbol, 0.0)
        
        new_position = current_position + quantity
        
        # Remove old exposure
        if current_position > 0:
            self.long_exposure -= current_position * current_avg_price
        elif current_position < 0:
            self.short_exposure -= abs(current_position * current_avg_price)
        
        # Update average price and P&L
        if new_position != 0:
            if current_position == 0:  # First trade
                new_avg_price = price
            elif (current_position > 0 and quantity > 0) or (current_position < 0 and quantity < 0):  # Adding to position
                total_cost = (current_position * current_avg_price) + (quantity * price)
                new_avg_price = total_cost / new_position
            elif current_position > 0 and quantity < 0:  # Selling long
                realized_pnl = abs(quantity) * (price - current_avg_price)
                self.realized_pnl += realized_pnl
                new_avg_price = current_avg_price if new_position > 0 else 0.0
            elif current_position < 0 and quantity > 0:  # Covering short
                realized_pnl = abs(quantity) * (current_avg_price - price)
                self.realized_pnl += realized_pnl
                new_avg_price = current_avg_price if new_position < 0 else 0.0
            self.avg_entry_prices[symbol] = new_avg_price
        else:  # Position closed
            if current_position > 0:
                self.realized_pnl += current_position * (price - current_avg_price)
            elif current_position < 0:
                self.realized_pnl += abs(current_position) * (current_avg_price - price)
            self.avg_entry_prices.pop(symbol, None)
        
        # Update cash
        self.current_cash -= quantity * price
        
        # Update position
        if new_position == 0:
            self.positions.pop(symbol, None)
        else:
            self.positions[symbol] = new_position
        
        # Update new exposure
        if new_position > 0:
            self.long_exposure = new_position * self.avg_entry_prices.get(symbol, 0.0)
        elif new_position < 0:
            self.short_exposure = abs(new_position) * self.avg_entry_prices.get(symbol, 0.0)
        
        logger.info(f"Position updated: {symbol}, {new_position} shares, avg price: ${self.avg_entry_prices.get(symbol, 0.0):.2f}, realized P&L: ${self.realized_pnl:.2f}, long/short exposure: ${self.long_exposure:.2f}/${self.short_exposure:.2f}")
        
    def get_position(self, symbol: str) -> int:
        return self.positions.get(symbol, 0)
    
    def get_position_value(self, symbol: str, current_price: float) -> float:
        return self.positions.get(symbol, 0) * current_price
    
    def get_unrealized_pnl(self, symbol: str, current_price: float) -> float:
        position = self.positions.get(symbol, 0)
        avg_price = self.avg_entry_prices.get(symbol, 0.0)
        if position > 0:
            return position * (current_price - avg_price)
        elif position < 0:
            return abs(position) * (avg_price - current_price)
        return 0.0
    
    def get_total_position_value(self, market_data_service) -> float:
        total_value = 0.0
        for symbol, position in self.positions.items():
            if position != 0:
                price = market_data_service.get_current_price(symbol)
                if price:
                    total_value += abs(position * price)
        return total_value
    
    def get_total_unrealized_pnl(self, market_data_service) -> float:
        total_pnl = 0.0
        for symbol, position in self.positions.items():
            if position != 0:
                price = market_data_service.get_current_price(symbol)
                if price:
                    total_pnl += self.get_unrealized_pnl(symbol, price)
        return total_pnl
    
    def get_total_pnl(self, market_data_service) -> float:
        return self.realized_pnl + self.get_total_unrealized_pnl(market_data_service)
    
    def get_exposure_bias(self) -> float:
        total_value = self.long_exposure + self.short_exposure
        if total_value == 0:
            return 0.0
        return (self.long_exposure - self.short_exposure) / total_value
    
    def get_positions(self) -> Dict[str, int]:
        return self.positions.copy()