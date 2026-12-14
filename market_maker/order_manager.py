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
        # Earliest time (time.monotonic()) the order is live on the simulated book.
        self.active_at = 0.0
        # Last quote this order was matched against, so one quote's displayed
        # size is never consumed twice by the same order.
        self.last_quote = None


class SimulatedTradingClient(TradingClientInterface):
    """Simulated broker whose limit orders fill only when the market crosses them.

    Orders rest as ``new`` and are matched against quotes as they arrive:

    * a buy fills when the ask drops to or below its limit,
    * a sell fills when the bid rises to or above its limit.

    Each quote can fill at most its displayed size on the opposite side
    (``ask_size`` for buys, ``bid_size`` for sells), so large orders fill
    across several quotes and pass through ``partially_filled`` like they do on
    Alpaca. ``filled_qty``/``filled_avg_price`` are cumulative over all fills.

    Fill price: an order that is already marketable when it arrives (or when its
    ``fill_delay`` expires) takes the quote price, as a marketable limit order
    would; an order that was resting and gets crossed later fills at its limit
    price, as a passive order on the book would.

    Quotes come from ``market_data`` (anything with ``get_market_data(symbol)``,
    e.g. ``MarketDataService``). If it also has ``register_callback``, the client
    subscribes to quote updates so crossings between status polls are not missed.
    Quotes can also be pushed directly with :meth:`on_quote` (handy in tests).

    ``fill_delay`` simulates order-entry latency: a number of seconds, or a
    ``(min, max)`` range to draw from, before a new order can match. ``None``
    makes orders live immediately, which keeps tests fast and deterministic.

    Orders are kept after they finish (like a real broker) so their final fill
    state can still be looked up after a cancel.
    """

    def __init__(self, market_data=None, fill_delay=(0.1, 1.0), clock=None):
        self.orders: Dict[str, SimulatedOrder] = {}
        # Zero-arg callable returning seconds; backtests pass a replay clock so
        # fill_delay is measured in replayed time.
        self._now = clock or (lambda: time.monotonic())
        self.fill_delay = fill_delay
        self.market_data = market_data
        if market_data is not None and hasattr(market_data, "register_callback"):
            market_data.register_callback(self.on_quote)

    def _delay(self) -> float:
        if not self.fill_delay:
            return 0.0
        if isinstance(self.fill_delay, (tuple, list)):
            return random.uniform(*self.fill_delay)
        return float(self.fill_delay)

    def _latest_quote(self, symbol) -> Optional[dict]:
        if self.market_data is None:
            return None
        return self.market_data.get_market_data(symbol)

    async def submit_order(self, order_request: dict):
        order = SimulatedOrder(
            symbol=order_request["symbol"],
            qty=order_request["qty"],
            side=order_request["side"],
            type=order_request["type"],
            limit_price=order_request["limit_price"],
            time_in_force=order_request["time_in_force"],
        )
        order.active_at = self._now() + self._delay()
        self.orders[order.id] = order
        # A marketable order fills right away against the current quote.
        self._match(order, self._latest_quote(order.symbol), aggressive=True)
        return order

    async def on_quote(self, symbol: str, quote: dict):
        """Match every resting order for `symbol` against a new quote."""
        for order in list(self.orders.values()):
            if order.symbol == symbol:
                self._match(order, quote)

    def _match(self, order: SimulatedOrder, quote: Optional[dict], aggressive: bool = False) -> None:
        if not quote or _status_str(order.status) in TERMINAL_STATUSES:
            return
        if self._now() < order.active_at or quote is order.last_quote:
            return

        # The first quote an order sees once it is live finds it as an incoming
        # (aggressive) order; any later crossing hits it while resting.
        aggressive = aggressive or order.last_quote is None
        order.last_quote = quote

        if order.side == "buy":
            side_name, market_price, size = "ask", quote.get("ask"), quote.get("ask_size")
            crossed = market_price is not None and 0 < market_price <= order.limit_price
        else:
            side_name, market_price, size = "bid", quote.get("bid"), quote.get("bid_size")
            crossed = market_price is not None and market_price >= order.limit_price > 0
        if not crossed:
            return

        remaining = order.qty - order.filled_qty
        fill_qty = min(remaining, int(size)) if size else remaining
        if fill_qty <= 0:
            return
        fill_price = market_price if aggressive else order.limit_price

        prior_notional = order.filled_qty * (order.filled_avg_price or 0.0)
        order.filled_qty += fill_qty
        order.filled_avg_price = (prior_notional + fill_qty * fill_price) / order.filled_qty
        order.status = "filled" if order.filled_qty >= order.qty else "partially_filled"
        logger.info(
            f"Simulated fill: {order.side} {fill_qty} {order.symbol} @ ${fill_price:.2f} "
            f"[{side_name} ${market_price:.2f} crossed limit ${order.limit_price:.2f}] "
            f"({order.filled_qty}/{order.qty}, {order.status})"
        )

    async def cancel_order(self, order_id):
        order = self.orders.get(order_id)
        if order and _status_str(order.status) not in TERMINAL_STATUSES:
            order.status = "canceled"

    async def get_order(self, order_id):
        order = self.orders.get(order_id)
        if order is not None:
            # Catch up with the latest quote, e.g. once fill_delay has expired.
            self._match(order, self._latest_quote(order.symbol))
        return order


class OrderManager:
    def __init__(self, api_config: dict, position_manager: PositionManager, debug: bool = False,
                 client: Optional[TradingClientInterface] = None, market_data=None, clock=None):
        self.api_config = api_config
        self._now = clock or (lambda: time.time())
        self.position_manager = position_manager
        self.active_orders: Dict[str, dict] = {}
        self.debug = debug

        if client is not None:
            self.client = client
        elif debug:
            # The simulated broker needs quotes to know when the market crosses an order.
            if market_data is None:
                logger.warning("Debug mode without market data: simulated orders will never fill")
            self.client = SimulatedTradingClient(market_data=market_data)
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
                "submitted_at": self._now(),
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
