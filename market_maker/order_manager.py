from market_maker.position_manager import PositionManager
import logging
from typing import List, Optional, Dict
import time
from abc import ABC, abstractmethod
import asyncio
import itertools
import random

# Logging is configured once in main.py; just use the shared logger here.
logger = logging.getLogger("MarketMaker")

# Order statuses after which an order can never fill any further.
TERMINAL_STATUSES = {"filled", "canceled", "expired", "rejected", "done_for_day", "replaced", "stopped", "suspended"}


def _status_str(status) -> str:
    """Normalize an order status (a plain string or Alpaca's OrderStatus enum) to a lowercase string."""
    if status is None:
        return ""
    return str(getattr(status, "value", status)).lower()


class TradingClientInterface(ABC):
    """Async interface OrderManager uses to talk to a broker (real or simulated)."""

    @abstractmethod
    async def submit_order(self, order_request: dict): pass

    @abstractmethod
    async def cancel_order(self, order_id): pass

    @abstractmethod
    async def get_order(self, order_id): pass


class AlpacaTradingClient(TradingClientInterface):
    """Adapts alpaca-py's synchronous TradingClient to the async interface.

    Blocking HTTP calls run in a worker thread so they don't stall the event loop
    (and with it, the market data websocket).
    """

    def __init__(self, api_config: dict, client=None):
        if client is None:
            from alpaca.trading.client import TradingClient
            client = TradingClient(
                api_key=api_config["key"],
                secret_key=api_config["secret"],
                paper=api_config.get("paper_trading", True),
            )
        self.client = client

    @staticmethod
    def build_order_request(order_request: dict):
        from alpaca.trading.requests import LimitOrderRequest
        from alpaca.trading.enums import OrderSide, TimeInForce

        return LimitOrderRequest(
            symbol=order_request["symbol"],
            qty=order_request["qty"],
            side=OrderSide(order_request["side"]),
            limit_price=order_request["limit_price"],
            time_in_force=TimeInForce(order_request["time_in_force"]),
        )

    async def submit_order(self, order_request: dict):
        request = self.build_order_request(order_request)
        return await asyncio.to_thread(self.client.submit_order, request)

    async def cancel_order(self, order_id):
        await asyncio.to_thread(self.client.cancel_order_by_id, order_id)

    async def get_order(self, order_id):
        return await asyncio.to_thread(self.client.get_order_by_id, order_id)


class SimulatedOrder:
    _ids = itertools.count(1)

    def __init__(self, symbol, qty, side, type, limit_price, time_in_force):
        self.id = f"sim-{next(self._ids)}"
        self.symbol = symbol
        self.qty = qty
        self.side = side
        self.type = type
        self.limit_price = limit_price
        self.time_in_force = time_in_force
        self.status = "new"
        self.filled_qty = 0
        self.filled_avg_price = None


class SimulatedTradingClient(TradingClientInterface):
    """Fills every order in full on submission at the limit price plus a little noise.

    Orders are kept after they finish (like a real broker) so their final fill
    state can still be looked up after a cancel.
    """

    def __init__(self, fill_delay=(0.1, 1.0)):
        self.orders: Dict[str, SimulatedOrder] = {}
        self.fill_delay = fill_delay

    async def submit_order(self, order_request: dict):
        order = SimulatedOrder(
            symbol=order_request["symbol"],
            qty=order_request["qty"],
            side=order_request["side"],
            type=order_request["type"],
            limit_price=order_request["limit_price"],
            time_in_force=order_request["time_in_force"],
        )
        self.orders[order.id] = order
        order.status = "filled"
        order.filled_qty = order.qty
        order.filled_avg_price = order.limit_price + random.uniform(-0.05, 0.05)
        if self.fill_delay:
            await asyncio.sleep(random.uniform(*self.fill_delay))
        logger.info(f"Simulated fill: {order.side} {order.qty} {order.symbol} @ ${order.filled_avg_price:.2f}")
        return order

    async def cancel_order(self, order_id):
        order = self.orders.get(order_id)
        if order and _status_str(order.status) not in TERMINAL_STATUSES:
            order.status = "canceled"

    async def get_order(self, order_id):
        return self.orders.get(order_id)


class OrderManager:
    def __init__(self, api_config: dict, position_manager: PositionManager, debug: bool = False,
                 client: Optional[TradingClientInterface] = None):
        self.api_config = api_config
        self.position_manager = position_manager
        self.active_orders: Dict[str, dict] = {}
        self.debug = debug

        if client is not None:
            self.client = client
        elif debug:
            self.client = SimulatedTradingClient()
        else:
            self.client = AlpacaTradingClient(api_config)

    async def place_limit_order(self, symbol: str, side: str, quantity: int, price: float):
        """Place a limit order"""
        try:
            order_request = {
                "symbol": symbol,
                "qty": quantity,
                "side": side,
                "type": "limit",
                "limit_price": price,
                "time_in_force": "day",
            }
            order = await self.client.submit_order(order_request)
            order_id = str(order.id)
            order_details = {
                "id": order_id,
                "symbol": symbol,
                "side": side,
                "quantity": quantity,
                "price": price,
                "status": "submitted",
                "submitted_at": time.time(),
                # Fill state already applied to PositionManager, so partial fills
                # are counted exactly once.
                "filled_quantity": 0,
                "filled_avg_price": 0.0,
            }
            self.active_orders[order_id] = order_details
            logger.info(f"Limit order placed: {side} {quantity} {symbol} @ ${price:.2f}")
            return order_details
        except Exception as e:
            logger.error(f"Error placing limit order: {e}")
            raise

    def _apply_fills(self, order_details: dict, order) -> None:
        """Apply any fills on `order` not yet reflected in PositionManager."""
        filled_qty = int(float(getattr(order, "filled_qty", 0) or 0))
        already_filled = order_details["filled_quantity"]
        new_qty = filled_qty - already_filled
        if new_qty <= 0 or order.filled_avg_price is None:
            return

        # filled_avg_price is the average over *all* fills, so back out the
        # price of just the new shares.
        avg_price = float(order.filled_avg_price)
        new_notional = filled_qty * avg_price - already_filled * order_details["filled_avg_price"]
        new_price = new_notional / new_qty

        signed_qty = new_qty if order_details["side"] == "buy" else -new_qty
        self.position_manager.update_position(order_details["symbol"], signed_qty, new_price)
        order_details["filled_quantity"] = filled_qty
        order_details["filled_avg_price"] = avg_price

    async def update_order_status(self):
        """Apply new (including partial) fills and drop orders that are finished"""
        for order_id in list(self.active_orders.keys()):
            try:
                order = await self.client.get_order(order_id)
                if order is None:
                    continue
                order_details = self.active_orders[order_id]
                self._apply_fills(order_details, order)
                status = _status_str(order.status)
                order_details["status"] = status
                if status in TERMINAL_STATUSES:
                    del self.active_orders[order_id]
            except Exception as e:
                logger.error(f"Error updating order {order_id}: {e}")

    async def cancel_all_orders(self, symbol: Optional[str] = None):
        """Cancel all active orders, optionally for a specific symbol.

        After cancelling, each order is looked up once more so any shares that
        filled before the cancel took effect still reach PositionManager.
        """
        for order_id, order_details in list(self.active_orders.items()):
            if symbol is not None and order_details["symbol"] != symbol:
                continue
            try:
                await self.client.cancel_order(order_id)
            except Exception as e:
                # Usually means the order already finished; reconcile below either way.
                logger.warning(f"Error cancelling order {order_id}: {e}")
            try:
                order = await self.client.get_order(order_id)
                if order is not None:
                    self._apply_fills(order_details, order)
            except Exception as e:
                logger.error(f"Error reconciling fills for cancelled order {order_id}: {e}")
            self.active_orders.pop(order_id, None)
        logger.info(f"Cancelled all orders{' for ' + symbol if symbol else ''}")

    def get_active_orders(self, symbol: Optional[str] = None) -> List[dict]:
        """Get all active orders, optionally filtered by symbol"""
        if symbol:
            return [order for order in self.active_orders.values() if order["symbol"] == symbol]
        return list(self.active_orders.values())
