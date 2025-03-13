from market_maker.position_manager import PositionManager
import logging
from typing import List, Optional
from datetime import datetime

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


class OrderManager:
    """Handles order placement and monitoring"""
    
    def __init__(self, api_config: dict, position_manager: PositionManager):
        self.api_config = api_config
        self.position_manager = position_manager
        self.active_orders = {}  # order_id -> order details
        
        # Initialize API connection
        self._init_api_connection()
    
    def _init_api_connection(self):
        """Initialize connection to broker API"""
        provider = self.api_config["provider"].lower()
        
        if provider == "alpaca":
            try:
                from alpaca.trading.client import TradingClient
                from alpaca.trading.requests import MarketOrderRequest, LimitOrderRequest
                from alpaca.trading.enums import OrderSide, TimeInForce, OrderStatus
                
                # Store Alpaca-specific imports
                self.TradingClient = TradingClient
                self.MarketOrderRequest = MarketOrderRequest
                self.LimitOrderRequest = LimitOrderRequest
                self.OrderSide = OrderSide
                self.TimeInForce = TimeInForce
                self.OrderStatus = OrderStatus
                
                # Initialize Alpaca trading client
                if not hasattr(self.position_manager, 'client'):
                    self.client = TradingClient(
                        api_key=self.api_config["key"],
                        secret_key=self.api_config["secret"],
                        paper=self.api_config.get("paper_trading", True)
                    )
                else:
                    # Reuse client from position manager
                    self.client = self.position_manager.client
                
                # Get existing orders
                orders = self.client.get_orders(status=self.OrderStatus.OPEN)
                for order in orders:
                    self.active_orders[order.id] = {
                        "symbol": order.symbol,
                        "side": order.side.value,
                        "quantity": int(order.qty),
                        "price": float(order.limit_price) if order.limit_price else None,
                        "status": order.status.value,
                        "submitted_at": order.submitted_at
                    }
                    logger.info(f"Existing order found: {order.id} - {order.symbol} {order.side} {order.qty}")
                
            except ImportError:
                logger.error("Alpaca SDK not installed. Run 'pip install alpaca-py'")
            except Exception as e:
                logger.error(f"Error connecting to Alpaca API: {e}")
        else:
            logger.error(f"Unsupported API provider: {provider}")
    
    async def place_limit_order(self, symbol: str, side: str, quantity: int, price: float) -> Optional[str]:
        """Place a limit order"""
        if quantity <= 0:
            logger.warning(f"Invalid quantity for order: {quantity}")
            return None
        
        provider = self.api_config["provider"].lower()
        
        if provider == "alpaca":
            try:
                # Convert side to Alpaca enum
                order_side = self.OrderSide.BUY if side.lower() == "buy" else self.OrderSide.SELL
                
                # Create limit order request
                order_request = self.LimitOrderRequest(
                    symbol=symbol,
                    qty=quantity,
                    side=order_side,
                    type="limit",
                    limit_price=price,
                    time_in_force=self.TimeInForce.DAY
                )
                
                # Submit order
                order = self.client.submit_order(order_request)
                order_id = order.id
                
                # Track the order
                self.active_orders[order_id] = {
                    "symbol": symbol,
                    "side": side.lower(),
                    "quantity": quantity,
                    "price": price,
                    "status": "submitted",
                    "submitted_at": datetime.now().timestamp()
                }
                
                logger.info(f"Placed {side} limit order for {quantity} shares of {symbol} at ${price:.2f}, order ID: {order_id}")
                return order_id
                
            except Exception as e:
                logger.error(f"Error placing limit order: {e}")
                return None
        else:
            logger.error(f"Unsupported API provider: {provider}")
            return None
    
    async def cancel_order(self, order_id: str) -> bool:
        """Cancel an order by ID"""
        provider = self.api_config["provider"].lower()
        
        if provider == "alpaca":
            try:
                self.client.cancel_order(order_id)
                
                if order_id in self.active_orders:
                    del self.active_orders[order_id]
                
                logger.info(f"Cancelled order: {order_id}")
                return True
                
            except Exception as e:
                logger.error(f"Error cancelling order: {e}")
                return False
        else:
            logger.error(f"Unsupported API provider: {provider}")
            return False
    
    async def cancel_all_orders(self, symbol: Optional[str] = None) -> bool:
        """Cancel all active orders, optionally filtered by symbol"""
        provider = self.api_config["provider"].lower()
        
        if provider == "alpaca":
            try:
                if symbol:
                    # Cancel orders for specific symbol
                    orders_to_cancel = [
                        order_id for order_id, details in self.active_orders.items()
                        if details["symbol"] == symbol
                    ]
                    
                    for order_id in orders_to_cancel:
                        await self.cancel_order(order_id)
                    
                else:
                    # Cancel all orders
                    self.client.cancel_all_orders()
                    self.active_orders = {}
                
                logger.info(f"Cancelled all orders{f' for {symbol}' if symbol else ''}")
                return True
                
            except Exception as e:
                logger.error(f"Error cancelling orders: {e}")
                return False
        else:
            logger.error(f"Unsupported API provider: {provider}")
            return False
    
    async def update_order_status(self):
        """Update the status of all active orders"""
        provider = self.api_config["provider"].lower()
        
        if provider == "alpaca":
            try:
                order_ids = list(self.active_orders.keys())
                
                for order_id in order_ids:
                    try:
                        order = self.client.get_order(order_id)
                        
                        # Update order status
                        self.active_orders[order_id]["status"] = order.status.value
                        
                        # If order is filled, update position
                        if order.status == self.OrderStatus.FILLED:
                            symbol = order.symbol
                            quantity = int(order.qty)
                            price = float(order.filled_avg_price)
                            side = order.side.value.lower()
                            
                            # Adjust quantity sign based on side
                            if side == "sell":
                                quantity = -quantity
                            
                            # Update position
                            self.position_manager.update_position(symbol, quantity, price)
                            
                            # Remove filled order from active orders
                            del self.active_orders[order_id]
                            
                            logger.info(f"Order filled: {order_id} - {symbol} {side} {abs(quantity)} @ ${price:.2f}")
                        
                        # If order is cancelled or rejected, remove from active orders
                        elif order.status in [self.OrderStatus.CANCELED, self.OrderStatus.REJECTED]:
                            del self.active_orders[order_id]
                            logger.info(f"Order {order.status.value}: {order_id}")
                    
                    except Exception as e:
                        logger.error(f"Error updating order {order_id} status: {e}")
                
            except Exception as e:
                logger.error(f"Error updating order statuses: {e}")
        else:
            logger.error(f"Unsupported API provider: {provider}")
    
    def get_active_orders(self, symbol: Optional[str] = None) -> List[dict]:
        """Get all active orders, optionally filtered by symbol"""
        if symbol:
            return [
                order for order_id, order in self.active_orders.items()
                if order["symbol"] == symbol
            ]
        return list(self.active_orders.values())
    
    def has_active_orders(self, symbol: str) -> bool:
        """Check if there are any active orders for a symbol"""
        return any(order["symbol"] == symbol for order in self.active_orders.values())