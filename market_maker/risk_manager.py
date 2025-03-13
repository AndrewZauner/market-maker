from market_maker.config_manager import ConfigManager
from market_maker.position_manager import PositionManager
from datetime import datetime, timedelta
import time
import logging
from typing import Tuple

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

class RiskManager:
    """Enforces risk parameters and limits"""
    
    def __init__(self, config_manager: ConfigManager, position_manager: PositionManager):
        self.config_manager = config_manager
        self.position_manager = position_manager
        self.risk_params = config_manager.get_risk_parameters()
        self.market_making_params = config_manager.get_market_making_params()
        
        self.daily_start_cash = self.position_manager.current_cash
        self.daily_high_pnl = 0.0
        self.daily_low_pnl = 0.0
        self.trading_allowed = True
        self.last_market_check = 0
        self.market_bias_adjustment = 0.0  # Current market-based bias adjustment
        
        # Set daily reset time
        self._set_next_reset()
    
    def _set_next_reset(self):
        """Set the next daily reset time (market open)"""
        now = datetime.now()
        tomorrow = now + timedelta(days=1)
        # Reset at 9:30 AM ET (market open)
        self.next_reset = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 9, 30)
    
    def check_daily_reset(self):
        """Check if it's time for daily reset"""
        now = datetime.now()
        if now >= self.next_reset:
            self._daily_reset()
            self._set_next_reset()
    
    def _daily_reset(self):
        """Reset daily tracking values"""
        self.daily_start_cash = self.position_manager.current_cash
        self.daily_high_pnl = 0.0
        self.daily_low_pnl = 0.0
        self.trading_allowed = True
        logger.info("Daily risk parameters reset")
    
    def update_market_bias(self, market_data_service):
        """Update market bias based on SPY movement"""
        # Only check every 5 minutes
        current_time = time.time()
        if current_time - self.last_market_check < 300:  # 5 minutes
            return
        
        self.last_market_check = current_time
        
        # Get SPY price
        spy_price = market_data_service.get_current_price("SPY")
        if not spy_price:
            return
        
        # Check for SPY data in market_data_service
        spy_data = market_data_service.market_data.get("SPY")
        if not spy_data:
            return
        
        # We need historical data for this to work
        # In a real implementation, you would maintain historical OHLC data
        # For now, we'll use a placeholder approach
        # This would be replaced with actual market trend analysis
        
        # Placeholder: assume SPY daily change is reflected in the bid-ask midpoint vs VWAP or prev close
        # In a real implementation, you would compare to previous day's close or a moving average
        market_trend = 0.0
        
        # Mock trend for demonstration purposes
        # This could be calculated from actual market data in a real implementation
        # For example, compare current price to 1-hour moving average
        import random
        market_trend = random.uniform(-0.01, 0.01)  # Mock -1% to +1% market move
        
        bias_threshold = self.market_making_params["market_bias_threshold"]
        max_adjustment = self.market_making_params["max_bias_adjustment"]
        
        # Calculate bias adjustment (-max_adjustment to +max_adjustment)
        if abs(market_trend) > bias_threshold:
            # Market moving significantly, adjust bias
            direction = -1 if market_trend > 0 else 1  # Negative correlation (hedge)
            adjustment_factor = min(abs(market_trend) / 0.01, 1.0)  # Scale by move size, cap at 1%
            new_adjustment = direction * max_adjustment * adjustment_factor
            
            # Smooth adjustment (avoid sudden changes)
            self.market_bias_adjustment = 0.7 * self.market_bias_adjustment + 0.3 * new_adjustment
            
            logger.info(f"Market trend: {market_trend:.4f}, bias adjustment: {self.market_bias_adjustment:.4f}")
        else:
            # Market relatively flat, gradually reduce bias
            self.market_bias_adjustment *= 0.9
        
        return self.market_bias_adjustment
    
    def check_position_limits(self, symbol: str, price: float, quantity: int) -> Tuple[bool, int]:
        """Check if a trade would exceed position limits
        Returns (allowed, adjusted_quantity)
        """
        # Check if trading is allowed
        if not self.trading_allowed:
            return False, 0
        
        current_position = self.position_manager.get_position(symbol)
        new_position = current_position + quantity
        
        # Calculate position value
        position_value = abs(new_position * price)
        
        # Check per-symbol limit
        max_per_symbol = self.risk_params["max_position_per_symbol"]
        if position_value > max_per_symbol:
            # Calculate max allowed quantity
            max_qty = int(max_per_symbol / price)
            if quantity > 0:
                adjusted_qty = max(0, max_qty - current_position)
            else:
                adjusted_qty = min(0, -max_qty - current_position)
            
            if adjusted_qty == 0:
                logger.warning(f"Trade rejected: Symbol position limit reached for {symbol}")
                return False, 0
            
            logger.warning(f"Trade adjusted: Symbol position limit would be exceeded for {symbol}. Adjusted from {quantity} to {adjusted_qty}")
            return True, adjusted_qty
        
        # Check overall position limit
        total_position_value = self.position_manager.get_total_position_value(None)  # Will be calculated by strategy
        total_with_new = total_position_value + abs(quantity * price)
        
        max_position = self.risk_params["max_position_size"]
        if total_with_new > max_position:
            # Scale down the trade
            scale_factor = (max_position - total_position_value) / (quantity * price)
            adjusted_qty = int(quantity * scale_factor)
            
            # Ensure minimum quantity of 1 share unless completely rejected
            if adjusted_qty == 0 and scale_factor > 0:
                adjusted_qty = 1 if quantity > 0 else -1
            
            if adjusted_qty == 0:
                logger.warning(f"Trade rejected: Total position limit would be exceeded")
                return False, 0
            
            logger.warning(f"Trade adjusted: Total position limit would be exceeded. Adjusted from {quantity} to {adjusted_qty}")
            return True, adjusted_qty
        
        # Check inventory skew/bias
        current_bias = self.position_manager.get_exposure_bias()
        bias_adjustment = self.market_bias_adjustment  # Adjust based on market conditions
        
        max_skew = self.risk_params["max_inventory_skew"]
        target_bias_range = (-max_skew + bias_adjustment, max_skew + bias_adjustment)
        
        # Calculate new bias after trade
        position_delta = quantity * price
        long_value = self.position_manager.long_exposure if hasattr(self.position_manager, 'long_exposure') else 0
        short_value = self.position_manager.short_exposure if hasattr(self.position_manager, 'short_exposure') else 0
        
        # Update based on trade direction
        if quantity > 0:
            new_long = long_value + position_delta
            new_short = short_value
        else:
            new_long = long_value
            new_short = short_value + abs(position_delta)
        
        total_exposure = new_long + new_short
        if total_exposure > 0:
            new_bias = (new_long - new_short) / total_exposure
            
            # Check if new bias is outside target range
            if new_bias < target_bias_range[0] or new_bias > target_bias_range[1]:
                logger.warning(f"Trade rejected: Would exceed target bias range {target_bias_range}. Current: {current_bias:.2f}, New would be: {new_bias:.2f}")
                return False, 0
        
        return True, quantity
    
    def update_pnl_limits(self, market_data_service) -> bool:
        """Update P&L tracking and check limits
        Returns whether trading should continue
        """
        total_pnl = self.position_manager.get_total_pnl(market_data_service)
        
        # Update daily high/low
        self.daily_high_pnl = max(self.daily_high_pnl, total_pnl)
        self.daily_low_pnl = min(self.daily_low_pnl, total_pnl)
        
        # Check max daily loss
        max_loss = self.risk_params["max_daily_loss"]
        if total_pnl < -max_loss:
            if self.trading_allowed:
                logger.warning(f"Trading stopped: Max daily loss reached (${total_pnl:.2f})")
                self.trading_allowed = False
            return False
        
        # Check max daily profit
        max_profit = self.risk_params["max_daily_profit"]
        if total_pnl > max_profit:
            if self.trading_allowed:
                logger.warning(f"Trading stopped: Max daily profit reached (${total_pnl:.2f})")
                self.trading_allowed = False
            return False
        
        # If trading was previously stopped but we're back in allowed range,
        # don't automatically resume - require manual intervention
        return self.trading_allowed
    
    def get_market_bias(self) -> float:
        """Get the current market bias adjustment"""
        return self.market_bias_adjustment
