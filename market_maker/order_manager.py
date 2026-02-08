from market_maker.position_manager import PositionManager
import logging
from typing import List, Optional, Dict
import time
from abc import ABC, abstractmethod
import asyncio
import random

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(r"C:\Users\andre\OneDrive\Documents\code\MarketMaker\logs\market_maker.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger("MarketMaker")

# Abstract Trading Client Interface
class TradingClientInterface(ABC):
    @abstractmethod
    def get_orders(self, status): pass
    
    @abstractmethod
    def submit_order(self, order_request): pass
    
    @abstractmethod
    def cancel_order(self, order_id): pass
    
    @abstractmethod
    def cancel_all_orders(self): pass
    
    @abstractmethod
    def get_order(self, order_id): pass

# Real Alpaca Client Implementation
class AlpacaTradingClient(TradingClientInterface):
    def __init__(self, api_config):
        from alpaca.trading.client import TradingClient
        self.client = TradingClient(
            api_key=api_config["key"],
            secret_key=api_config["secret"],
            paper=api_config.get("paper_trading", True)
        )
    
    def get_orders(self, status):
        return self.client.get_orders(status=status)
    
    def submit_order(self, order_request):
        return self.client.submit_order(order_request)
    
    def cancel_order(self, order_id):
        self.client.cancel_order(order_id)
    
    def cancel_all_orders(self):
        self.client.cancel_all_orders()
    
    def get_order(self, order_id):
        return self.client.get_order(order_id)

class SimulatedTradingClient:
    def __init__(self, simulated_data_provider):
        self.data_provider = simulated_data_provider
        self.orders = {}
    
    async def submit_order(self, order_request):
        order = self.data_provider.create_simulated_order(
            symbol=order_request["symbol"],
            qty=order_request["qty"],
            side=order_request["side"],
            type=order_request["type"],
            limit_price=order_request["limit_price"],
            time_in_force=order_request["time_in_force"]
        )
        self.orders[order.id] = order
        order.status = "filled"
        order.filled_avg_price = order.limit_price + random.uniform(-0.05, 0.05)
        await asyncio.sleep(random.uniform(0.1, 1.0))
        logger.info(f"Simulated fill: {order.side} {order.qty} {order.symbol} @ ${order.filled_avg_price:.2f}")
        return order
    
    def cancel_order(self, order_id):
        if order_id in self.orders:
            del self.orders[order_id]
    
    def cancel_all_orders(self):
        self.orders.clear()
    
    def get_order(self, order_id):
        return self.orders.get(order_id)
    
# Simulated Data Provider (Example)
class SimulatedDataProvider:
    def create_simulated_order(self, symbol, qty, side, type, limit_price, time_in_force):
        class SimulatedOrder:
            def __init__(self):
                self.id = str(random.randint(1000, 9999))
                self.symbol = symbol
                self.qty = qty
                self.side = side
                self.type = type
                self.limit_price = limit_price
                self.time_in_force = time_in_force
                self.status = "submitted"
                self.filled_avg_price = None
        return SimulatedOrder()

class OrderManager:
    def __init__(self, api_config: dict, position_manager: PositionManager, debug: bool = False):
        self.api_config = api_config
        self.position_manager = position_manager
        self.active_orders: Dict[str, dict] = {}
        self.debug = debug
        
        if debug:
            self.client = SimulatedTradingClient(SimulatedDataProvider())
        else:
            from alpaca.trading.client import TradingClient
            self.client = TradingClient(
                api_key=api_config["key"],
                secret_key=api_config["secret"],
                paper=api_config.get("paper_trading", True)
            )
    
    async def place_limit_order(self, symbol: str, side: str, quantity: int, price: float):
        """Place a limit order"""
        try:
            order_request = {
                "symbol": symbol,
                "qty": quantity,
                "side": side,
                "type": "limit",
                "limit_price": price,
                "time_in_force": "gtc"
            }
            order = await self.client.submit_order(order_request)  # Await the async call
            order_details = {
                "id": order.id,
                "symbol": symbol,
                "side": side,
                "quantity": quantity,
                "price": price,
                "status": "submitted",
                "submitted_at": time.time()
            }
            self.active_orders[order.id] = order_details
            logger.info(f"Limit order placed: {side} {quantity} {symbol} @ ${price:.2f}")
            return order_details
        except Exception as e:
            logger.error(f"Error placing limit order: {e}")
            raise
    
    async def update_order_status(self):
        """Update status of active orders"""
        for order_id in list(self.active_orders.keys()):
            try:
                order = self.client.get_order(order_id)
                if order and order.status == "filled":
                    order_details = self.active_orders[order_id]
                    self.position_manager.update_position(
                        order_details["symbol"],
                        order_details["quantity"] if order_details["side"] == "buy" else -order_details["quantity"],
                        float(order.filled_avg_price)
                    )
                    del self.active_orders[order_id]
                elif order and order.status in ["canceled", "expired", "rejected"]:
                    del self.active_orders[order_id]
            except Exception as e:
                logger.error(f"Error updating order {order_id}: {e}")
    
    async def cancel_all_orders(self, symbol: Optional[str] = None):
        """Cancel all active orders, optionally for a specific symbol"""
        for order_id, order in list(self.active_orders.items()):
            if symbol is None or order["symbol"] == symbol:
                self.client.cancel_order(order_id)
                del self.active_orders[order_id]
        logger.info(f"Cancelled all orders{' for ' + symbol if symbol else ''}")
    
    def get_active_orders(self, symbol: Optional[str] = None) -> List[dict]:
        """Get all active orders, optionally filtered by symbol"""
        if symbol:
            return [order for order in self.active_orders.values() if order["symbol"] == symbol]
        return list(self.active_orders.values())