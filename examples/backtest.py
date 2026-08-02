"""Standalone backtest harness: simulates market data and order fills entirely
in-process, without touching the real market_maker package or any broker API.

Run from the repo root:

    python examples/backtest.py

It runs a simple inventory-aware market making loop against the simulated
market for a couple of minutes, injects a couple of price shocks, and prints
periodic P&L / position reports (also written under logs/).
"""

import asyncio
import json
import logging
import random
import time
import os
from typing import List, Dict, Optional, Callable
from datetime import datetime, timedelta

# Configure root logger
logging.basicConfig(level=logging.INFO, 
                   format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')

# Create a file handler
os.makedirs("logs", exist_ok=True)
log_filename = f"logs/market_maker_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
file_handler = logging.FileHandler(log_filename)
file_handler.setFormatter(logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s'))

# Create a specific logger for our application
logger = logging.getLogger("MarketDataSimulator")
logger.addHandler(file_handler)

# Create a separate trade logger for detailed trade tracking
trade_logger = logging.getLogger("TradeTracking")
trade_logger.setLevel(logging.INFO)
trade_file_handler = logging.FileHandler(f"logs/trades_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log")
trade_file_handler.setFormatter(logging.Formatter('%(asctime)s - %(message)s'))
trade_logger.addHandler(trade_file_handler)

class MarketDataSimulator:
    """Simulates real-time market data for testing trading algorithms"""
    
    def __init__(self, symbols: List[str], initial_prices: Dict[str, float] = None):
        self.symbols = symbols
        self.market_data = {}
        self.running = False
        self.callbacks = []
        self.simulation_speed = 1.0  # 1.0 means real-time, 2.0 means 2x faster
        
        # Initialize market data with reasonable starting values
        for symbol in symbols:
            # Use provided initial prices or generate random ones
            if initial_prices and symbol in initial_prices:
                base_price = initial_prices[symbol]
            else:
                # Generate reasonable price based on typical stock values
                if symbol in ["AAPL", "MSFT", "GOOGL", "AMZN", "META", "TSLA", "NVDA"]:
                    price_ranges = {
                        "AAPL": (210, 215),
                        "MSFT": (415, 420),
                        "GOOGL": (175, 180),
                        "AMZN": (195, 200),
                        "META": (505, 510),
                        "TSLA": (175, 180),
                        "NVDA": (120, 125),
                        "SPY": (560, 565)
                    }
                    base_range = price_ranges.get(symbol, (100, 200))
                    base_price = round(random.uniform(*base_range), 2)
                else:
                    base_price = round(random.uniform(100, 200), 2)
                    
            # Create initial spread
            spread = round(base_price * 0.0005, 2)  # ~5 bps spread
            if spread < 0.01:
                spread = 0.01  # Minimum 1 cent spread
                
            bid = base_price - spread / 2
            ask = base_price + spread / 2
            
            # Ensure prices have 2 decimal places max
            bid = round(bid, 2)
            ask = round(ask, 2)
            
            self.market_data[symbol] = {
                "bid": bid,
                "ask": ask,
                "bid_size": random.randint(1, 10),
                "ask_size": random.randint(1, 10),
                "timestamp": time.time(),
                "volatility": random.uniform(0.0002, 0.0008),  # Per-tick volatility
                "trend": random.uniform(-0.0001, 0.0001),     # Price drift
                "last_trade": bid
            }
            
        # Set SPY as market benchmark if it exists
        if "SPY" in self.market_data:
            self.benchmark = "SPY"
        else:
            self.benchmark = symbols[0]
    
    async def start(self):
        """Start the market data simulation"""
        self.running = True
        
        # Log initial state
        logger.info(f"Starting market data simulation with {len(self.symbols)} symbols")
        for symbol, data in self.market_data.items():
            mid_price = (data['bid'] + data['ask']) / 2
            logger.info(f"Initial {symbol} price: {mid_price:.2f} (bid: {data['bid']:.2f}, ask: {data['ask']:.2f})")
        
        # Begin simulation
        while self.running:
            # Update all symbols
            for symbol in self.symbols:
                await self._update_symbol(symbol)
                
            # Dynamic sleep time based on simulation speed
            await asyncio.sleep(0.5 / self.simulation_speed)
    
    async def _update_symbol(self, symbol):
        """Update the market data for a single symbol"""
        if symbol not in self.market_data:
            return
            
        data = self.market_data[symbol]
        
        # Get current mid price
        mid_price = (data["bid"] + data["ask"]) / 2
        
        # Calculate market correlation if not the benchmark
        market_influence = 0
        if symbol != self.benchmark and self.benchmark in self.market_data:
            # Correlation with overall market (SPY)
            correlation = random.uniform(0.3, 0.9)  # Different stocks have different market correlation
            benchmark_return = self._get_benchmark_return()
            market_influence = benchmark_return * correlation
        
        # Calculate price movement
        volatility = data["volatility"]
        trend = data["trend"]
        
        # Random walk with drift and volatility
        random_component = random.normalvariate(0, 1) * volatility
        price_change = trend + random_component + market_influence
        
        # Apply price change
        new_mid = mid_price * (1 + price_change)
        
        # Update spread (can widen in volatile conditions)
        volatility_factor = 1 + abs(random_component) * 5
        base_spread = mid_price * 0.0005  # Base 5bps spread
        spread = round(base_spread * volatility_factor, 2)
        if spread < 0.01:
            spread = 0.01  # Minimum spread
            
        # Calculate new bid/ask
        new_bid = round(new_mid - spread / 2, 2)
        new_ask = round(new_mid + spread / 2, 2)
        
        # Update sizes
        bid_size = max(1, int(data["bid_size"] + random.randint(-2, 2)))
        ask_size = max(1, int(data["ask_size"] + random.randint(-2, 2)))
        
        # Update the market data
        self.market_data[symbol] = {
            "bid": new_bid,
            "ask": new_ask,
            "bid_size": bid_size,
            "ask_size": ask_size,
            "timestamp": time.time(),
            "volatility": data["volatility"] * random.uniform(0.95, 1.05),  # Volatility can change
            "trend": data["trend"] * random.uniform(0.9, 1.1),  # Trend can change
            "last_trade": random.uniform(new_bid, new_ask)  # Simulate a trade
        }
        
        # Notify callbacks
        for callback in self.callbacks:
            await callback(symbol, self.market_data[symbol])
    
    def _get_benchmark_return(self):
        """Get the return of the benchmark since last update"""
        if self.benchmark not in self.market_data:
            return 0
            
        data = self.market_data[self.benchmark]
        mid_price = (data["bid"] + data["ask"]) / 2
        
        # Assume 1 second has passed (this is a simplified model)
        # In a real system, you'd compare to the previous price
        benchmark_volatility = data["volatility"]
        benchmark_trend = data["trend"]
        
        # Calculate market movement
        return benchmark_trend + random.normalvariate(0, 1) * benchmark_volatility
    
    def get_market_data(self, symbol: str) -> Optional[dict]:
        """Get the latest market data for a symbol"""
        return self.market_data.get(symbol)
    
    def get_current_price(self, symbol: str) -> Optional[float]:
        """Get the current mid price for a symbol"""
        data = self.market_data.get(symbol)
        if data and data.get("bid") and data.get("ask"):
            return (data["bid"] + data["ask"]) / 2
        return None
    
    def get_current_spread(self, symbol: str) -> Optional[float]:
        """Get the current spread for a symbol"""
        data = self.market_data.get(symbol)
        if data and data.get("bid") and data.get("ask"):
            return data["ask"] - data["bid"]
        return None
    
    def register_callback(self, callback):
        """Register a callback for data updates"""
        self.callbacks.append(callback)
    
    def set_simulation_speed(self, speed: float):
        """Set simulation speed multiplier"""
        self.simulation_speed = max(0.1, speed)
        logger.info(f"Simulation speed set to {self.simulation_speed}x")
    
    def inject_market_shock(self, symbol: str = None, magnitude: float = 0.01):
        """Inject a market shock (sudden price movement)"""
        if symbol is None:
            # Shock all symbols
            for sym in self.symbols:
                self._apply_shock(sym, magnitude)
            logger.info(f"Market-wide shock of {magnitude*100:.2f}% injected")
        else:
            # Shock specific symbol
            self._apply_shock(symbol, magnitude)
            logger.info(f"Shock of {magnitude*100:.2f}% injected for {symbol}")
    
    def _apply_shock(self, symbol: str, magnitude: float):
        """Apply a price shock to a symbol"""
        if symbol not in self.market_data:
            return
            
        data = self.market_data[symbol]
        mid_price = (data["bid"] + data["ask"]) / 2
        
        # Apply shock
        new_mid = mid_price * (1 + magnitude)
        spread = data["ask"] - data["bid"]
        
        # Widen spread during shock
        new_spread = spread * 2
        
        # Update prices
        self.market_data[symbol]["bid"] = round(new_mid - new_spread / 2, 2)
        self.market_data[symbol]["ask"] = round(new_mid + new_spread / 2, 2)
        self.market_data[symbol]["volatility"] *= 2  # Increase volatility
    
    def stop(self):
        """Stop the simulation"""
        self.running = False
        logger.info("Market data simulation stopped")


class SimulatedOrderManager:
    """Simulates order execution for testing"""
    
    def __init__(self, market_simulator: MarketDataSimulator):
        self.simulator = market_simulator
        self.orders = {}
        self.positions = {}
        self.order_id_counter = 1
        self.order_fills = []
        self.cash = 1000000.0  # Initial cash of $1M
        self.commission_rate = 0.0005  # 0.05% commission per trade
        
        # Add tracking for security-level stats
        self.security_stats = {}
        for symbol in market_simulator.symbols:
            self.security_stats[symbol] = {
                "buys": 0,
                "sells": 0,
                "buy_volume": 0,
                "sell_volume": 0,
                "buy_value": 0,
                "sell_value": 0,
                "realized_pnl": 0,
                "commissions": 0,
                "trades": 0
            }
    
    async def place_order(self, symbol: str, side: str, quantity: int, 
                          order_type: str = "limit", price: float = None,
                          time_in_force: str = "day") -> dict:
        """Place a simulated order"""
        order_id = f"sim_order_{self.order_id_counter}"
        self.order_id_counter += 1
        
        # Create order object
        order = {
            "id": order_id,
            "symbol": symbol,
            "side": side,
            "quantity": quantity,
            "filled_quantity": 0,
            "order_type": order_type,
            "price": price,
            "time_in_force": time_in_force,
            "status": "new",
            "created_at": datetime.now().isoformat(),
            "filled_at": None,
            "fill_price": None
        }
        
        self.orders[order_id] = order
        
        # Log the order placement
        price_str = f"{price:.2f}" if price else "MARKET"
        trade_logger.info(f"ORDER PLACED: {symbol} {side.upper()} {quantity} @ {price_str} [{order_type}] - ID: {order_id}")
        
        # If market order, fill immediately
        if order_type == "market":
            await self._fill_market_order(order)
        else:
            # Check if limit order would be filled immediately
            await self._check_limit_order(order)
        
        return order
    
    async def update_order_status(self):
        """Update the status of all open orders"""
        for order_id, order in list(self.orders.items()):
            if order["status"] in ["new", "partially_filled"]:
                if order["order_type"] == "limit":
                    await self._check_limit_order(order)
    
    async def _fill_market_order(self, order: dict):
        """Fill a market order at current market price"""
        symbol = order["symbol"]
        side = order["side"]
        quantity = order["quantity"]
        
        market_data = self.simulator.get_market_data(symbol)
        if not market_data:
            return
        
        # Determine fill price (with slippage)
        if side == "buy":
            fill_price = market_data["ask"] * random.uniform(1.0, 1.001)  # Small slippage
        else:
            fill_price = market_data["bid"] * random.uniform(0.999, 1.0)  # Small slippage
            
        fill_price = round(fill_price, 2)
        
        # Update order
        order["status"] = "filled"
        order["filled_quantity"] = quantity
        order["filled_at"] = datetime.now().isoformat()
        order["fill_price"] = fill_price
        
        # Update position
        realized_pnl = self._update_position(symbol, side, quantity, fill_price)
        
        # Log the fill
        fill_value = quantity * fill_price
        commission = fill_value * self.commission_rate
        
        # Update security stats
        self._update_security_stats(symbol, side, quantity, fill_price, realized_pnl, commission)
        
        # Log the fill detail to the trade log
        trade_logger.info(f"FILL: {symbol} {side.upper()} {quantity} @ {fill_price:.2f} = ${fill_value:.2f} [Commission: ${commission:.2f}]")
        
        # Add to fill history
        self.order_fills
        # Add to fill history
        self.order_fills.append({
            "order_id": order["id"],
            "symbol": symbol,
            "side": side,
            "quantity": quantity,
            "price": fill_price,
            "timestamp": datetime.now().isoformat(),
            "value": fill_value,
            "commission": commission,
            "realized_pnl": realized_pnl
        })
    
    async def _check_limit_order(self, order: dict):
        """Check if a limit order can be filled"""
        symbol = order["symbol"]
        side = order["side"]
        price = order["price"]
        remaining_qty = order["quantity"] - order["filled_quantity"]
        
        market_data = self.simulator.get_market_data(symbol)
        if not market_data:
            return
            
        fill_price = None
        
        # Check if limit price is executable
        if side == "buy" and market_data["ask"] <= price:
            fill_price = min(price, market_data["ask"])
        elif side == "sell" and market_data["bid"] >= price:
            fill_price = max(price, market_data["bid"])
            
        if fill_price:
            # Determine how much to fill (random partial fills)
            fill_percent = random.uniform(0.5, 1.0)
            fill_qty = min(remaining_qty, max(1, int(remaining_qty * fill_percent)))
            
            # Update order
            order["filled_quantity"] += fill_qty
            if order["filled_quantity"] >= order["quantity"]:
                order["status"] = "filled"
            else:
                order["status"] = "partially_filled"
                
            order["filled_at"] = datetime.now().isoformat()
            order["fill_price"] = round(fill_price, 2)
            
            # Update position and get realized P&L
            realized_pnl = self._update_position(symbol, side, fill_qty, fill_price)
            
            # Log the fill
            fill_value = fill_qty * fill_price
            commission = fill_value * self.commission_rate
            
            # Update security stats
            self._update_security_stats(symbol, side, fill_qty, fill_price, realized_pnl, commission)
            
            # Log the fill detail to the trade log
            trade_logger.info(f"FILL: {symbol} {side.upper()} {fill_qty} @ {fill_price:.2f} = ${fill_value:.2f} [Commission: ${commission:.2f}]")
            
            # Add to fill history
            self.order_fills.append({
                "order_id": order["id"],
                "symbol": symbol,
                "side": side,
                "quantity": fill_qty,
                "price": fill_price,
                "timestamp": datetime.now().isoformat(),
                "value": fill_value,
                "commission": commission,
                "realized_pnl": realized_pnl
            })
    
    def _update_security_stats(self, symbol: str, side: str, quantity: int, price: float, realized_pnl: float, commission: float):
        """Update the per-security statistics"""
        if symbol not in self.security_stats:
            self.security_stats[symbol] = {
                "buys": 0,
                "sells": 0,
                "buy_volume": 0,
                "sell_volume": 0,
                "buy_value": 0,
                "sell_value": 0,
                "realized_pnl": 0,
                "commissions": 0,
                "trades": 0
            }
            
        stats = self.security_stats[symbol]
        fill_value = quantity * price
        
        if side == "buy":
            stats["buys"] += 1
            stats["buy_volume"] += quantity
            stats["buy_value"] += fill_value
        else:
            stats["sells"] += 1
            stats["sell_volume"] += quantity
            stats["sell_value"] += fill_value
            
        stats["realized_pnl"] += realized_pnl
        stats["commissions"] += commission
        stats["trades"] += 1
    
    def _update_position(self, symbol: str, side: str, quantity: int, price: float):
        """Update the position after a fill"""
        if symbol not in self.positions:
            self.positions[symbol] = {
                "quantity": 0,
                "avg_price": 0,
                "realized_pnl": 0,
                "cost_basis": 0
            }
            
        position = self.positions[symbol]
        current_qty = position["quantity"]
        fill_value = quantity * price
        commission = fill_value * self.commission_rate
        realized_pnl = 0
        
        if side == "buy":
            # Calculate new average price when buying
            if current_qty + quantity > 0:
                # Calculate new cost basis
                if current_qty > 0:
                    # Adding to existing position
                    position["cost_basis"] += fill_value
                else:
                    # New long position
                    position["cost_basis"] = fill_value
                    
                position["avg_price"] = position["cost_basis"] / (current_qty + quantity)
                
            # Update cash
            self.cash -= (fill_value + commission)
            
        elif side == "sell":
            if current_qty > 0:
                # Selling from a long position - calculate realized P&L
                realized_pnl = (price - position["avg_price"]) * min(current_qty, quantity)
                position["realized_pnl"] += realized_pnl
                
                # Adjust cost basis if partial close
                if quantity < current_qty:
                    position["cost_basis"] -= position["avg_price"] * quantity
                else:
                    position["cost_basis"] = 0
                    
            elif current_qty == 0:
                # Fresh short position
                position["cost_basis"] = -fill_value
                position["avg_price"] = price
                
            elif current_qty < 0:
                # Adding to existing short position
                if current_qty + quantity < 0:
                    # Still short
                    position["cost_basis"] -= fill_value
                    position["avg_price"] = position["cost_basis"] / (current_qty + quantity)
                else:
                    # Covering short position
                    realized_pnl = (position["avg_price"] - price) * min(abs(current_qty), quantity)
                    position["realized_pnl"] += realized_pnl
                    position["cost_basis"] = 0
            
            # Update cash
            self.cash += (fill_value - commission)
        
        # Update position quantity
        position["quantity"] += quantity if side == "buy" else -quantity
        
        # Reset avg_price if flat
        if position["quantity"] == 0:
            position["avg_price"] = 0
            
        # Log position update with more detail
        current_price = self.simulator.get_current_price(symbol)
        unrealized_pnl = 0
        if position["quantity"] != 0 and current_price:
            unrealized_pnl = position["quantity"] * (current_price - position["avg_price"])
            
        position_value = position["quantity"] * current_price if current_price else 0
        
        trade_logger.info(f"POSITION: {symbol} = {position['quantity']} shares @ ${position['avg_price']:.2f} " +
                          f"[Value: ${position_value:.2f}, Realized P&L: ${position['realized_pnl']:.2f}, " +
                          f"Unrealized P&L: ${unrealized_pnl:.2f}]")
        
        return realized_pnl
    
    def cancel_order(self, order_id: str) -> bool:
        """Cancel an open order"""
        if order_id in self.orders:
            order = self.orders[order_id]
            if order["status"] in ["new", "partially_filled"]:
                order["status"] = "cancelled"
                trade_logger.info(f"CANCEL: Order {order_id} for {order['symbol']} {order['side'].upper()} cancelled")
                return True
        return False
    
    def get_order(self, order_id: str) -> Optional[dict]:
        """Get order details by ID"""
        return self.orders.get(order_id)
    
    def get_open_orders(self, symbol: str = None) -> List[dict]:
        """Get all open orders, optionally filtered by symbol"""
        open_orders = []
        for order_id, order in self.orders.items():
            if order["status"] in ["new", "partially_filled"]:
                if symbol is None or order["symbol"] == symbol:
                    open_orders.append(order)
        return open_orders
    
    def get_position(self, symbol: str) -> Optional[dict]:
        """Get current position for a symbol"""
        return self.positions.get(symbol)
    
    def get_all_positions(self) -> Dict[str, dict]:
        """Get all positions"""
        return self.positions
    
    def get_security_stats(self, symbol: str = None) -> Dict:
        """Get trading statistics for one or all securities"""
        if symbol:
            return self.security_stats.get(symbol, {})
        return self.security_stats
    
    def get_portfolio_value(self) -> float:
        """Calculate total portfolio value (cash + positions)"""
        total_value = self.cash
        
        for symbol, position in self.positions.items():
            if position["quantity"] != 0:
                current_price = self.simulator.get_current_price(symbol)
                if current_price:
                    position_value = position["quantity"] * current_price
                    total_value += position_value
                    
        return total_value
    
    def get_detailed_portfolio_summary(self) -> dict:
        """Get a detailed summary of the portfolio with per-security breakdown"""
        total_value = self.get_portfolio_value()
        summary = {
            "cash": self.cash,
            "portfolio_value": total_value,
            "realized_pnl_total": 0,
            "unrealized_pnl_total": 0,
            "position_count": 0,
            "total_commission": 0,
            "securities": {}
        }
        
        for symbol, position in self.positions.items():
            realized_pnl = position["realized_pnl"]
            summary["realized_pnl_total"] += realized_pnl
            
            # Calculate unrealized P&L and gather stats for this security
            current_price = self.simulator.get_current_price(symbol)
            
            security_summary = {
                "symbol": symbol,
                "position": position["quantity"],
                "avg_price": position["avg_price"],
                "realized_pnl": realized_pnl,
                "unrealized_pnl": 0,
                "market_price": current_price if current_price else 0,
                "position_value": 0,
                "buys": self.security_stats.get(symbol, {}).get("buys", 0),
                "sells": self.security_stats.get(symbol, {}).get("sells", 0),
                "total_volume": (self.security_stats.get(symbol, {}).get("buy_volume", 0) + 
                                self.security_stats.get(symbol, {}).get("sell_volume", 0)),
                "total_value": (self.security_stats.get(symbol, {}).get("buy_value", 0) + 
                               self.security_stats.get(symbol, {}).get("sell_value", 0)),
                "commissions": self.security_stats.get(symbol, {}).get("commissions", 0)
            }
            
            if position["quantity"] != 0 and current_price:
                if position["quantity"] > 0:  # Long position
                    unrealized_pnl = position["quantity"] * (current_price - position["avg_price"])
                else:  # Short position
                    unrealized_pnl = position["quantity"] * (position["avg_price"] - current_price)
                    
                position_value = position["quantity"] * current_price
                security_summary["position_value"] = position_value
                security_summary["unrealized_pnl"] = unrealized_pnl
                summary["unrealized_pnl_total"] += unrealized_pnl
                summary["position_count"] += 1
            
            # Add commission data
            commission = self.security_stats.get(symbol, {}).get("commissions", 0)
            summary["total_commission"] += commission
            
            # Add to securities dict
            summary["securities"][symbol] = security_summary
        
        # Calculate total P&L
        summary["total_pnl"] = summary["realized_pnl_total"] + summary["unrealized_pnl_total"]
        
        return summary
    
    def get_portfolio_summary(self) -> dict:
        """Get a simplified summary of the portfolio (for backward compatibility)"""
        detailed = self.get_detailed_portfolio_summary()
        return {
            "cash": detailed["cash"],
            "portfolio_value": detailed["portfolio_value"],
            "realized_pnl": detailed["realized_pnl_total"],
            "unrealized_pnl": detailed["unrealized_pnl_total"],
            "total_pnl": detailed["total_pnl"],
            "position_count": detailed["position_count"]
        }


class TradingSimulator:
    """Combines market data simulation with order management for a complete trading simulation"""
    
    def __init__(self, symbols: List[str], initial_prices: Dict[str, float] = None):
        self.market_simulator = MarketDataSimulator(symbols, initial_prices)
        self.order_manager = SimulatedOrderManager(self.market_simulator)
        self.trading_stats = {
            "trades_executed": 0,
            "buy_orders": 0,
            "sell_orders": 0,
            "filled_value": 0,
            "commissions_paid": 0,
            "start_time": None,
            "end_time": None
        }
        self.trade_history = []
        self.running = False
        
        # Create periodic status reporting task
        self.status_report_interval = 30  # seconds
        self.status_task = None
    
    async def start(self):
        """Start the trading simulation"""
        self.running = True
        self.trading_stats["start_time"] = datetime.now().isoformat()
        
        # Start market data simulator
        market_task = asyncio.create_task(self.market_simulator.start())
        
        # Start order update loop
        order_task = asyncio.create_task(self._update_orders_loop())
        
        # Start status reporting
        self.status_task = asyncio.create_task(self._periodic_status_report())
        
        logger.info("Trading simulation started")
        
        # Wait for simulation to finish
        while self.running:
            await asyncio.sleep(1)
            
        # Clean up
        market_task.cancel()
        order_task.cancel()
        if self.status_task:
            self.status_task.cancel()
        
        self.trading_stats["end_time"] = datetime.now().isoformat()
        logger.info("Trading simulation stopped")
        
        # Final status report
        await self._generate_status_report(final=True)
    
    async def _periodic_status_report(self):
        """Periodically print status reports"""
        while self.running:
            await asyncio.sleep(self.status_report_interval)
            await self._generate_status_report()
    
    async def _generate_status_report(self, final=False):
        """Generate a comprehensive status report"""
        portfolio = self.order_manager.get_detailed_portfolio_summary()

        # Print header
        report_type = "FINAL" if final else "PERIODIC"
        separator = "=" * 80
        logger.info(separator)
        logger.info(f"{report_type} TRADING REPORT - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        logger.info(separator)
        
        # Portfolio summary
        logger.info(f"Portfolio Value: ${portfolio['portfolio_value']:.2f} (Cash: ${portfolio['cash']:.2f})")
        logger.info(f"P&L: ${portfolio['total_pnl']:.2f} (Realized: ${portfolio['realized_pnl_total']:.2f}, " +
                   f"Unrealized: ${portfolio['unrealized_pnl_total']:.2f})")
        logger.info(f"Total Commission: ${portfolio['total_commission']:.2f}")
        logger.info(separator)
        
        # Per-security details
        logger.info("SECURITY DETAILS:")
        logger.info(f"{'Symbol':<8} {'Position':<10} {'Avg Price':<12} {'Mkt Price':<12} {'Value':<14} {'R-PnL':<14} {'U-PnL':<14} {'Trades':<8}")
        logger.info("-" * 80)
        
        # Sort securities by total position value (absolute value to handle shorts)
        sorted_securities = sorted(
            portfolio['securities'].values(), 
            key=lambda x: abs(x['position_value']), 
            reverse=True
        )
        
        # Print each security's stats
        for security in sorted_securities:
            symbol = security['symbol']
            position = security['position']
            avg_price = security['avg_price']
            market_price = security['market_price']
            position_value = security['position_value']
            realized_pnl = security['realized_pnl']
            unrealized_pnl = security['unrealized_pnl']
            
            # Get trade counts
            stats = self.order_manager.get_security_stats(symbol)
            trades = stats.get('buys', 0) + stats.get('sells', 0)
            
            logger.info(f"{symbol:<8} {position:<10,d} ${avg_price:<10.2f} ${market_price:<10.2f} " +
                      f"${position_value:<12.2f} ${realized_pnl:<12.2f} ${unrealized_pnl:<12.2f} {trades:<8,d}")
        
        logger.info(separator)
        
        # Write the same report to the trade log
        trade_logger.info(separator)
        trade_logger.info(f"{report_type} TRADING REPORT - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        trade_logger.info(separator)
        trade_logger.info(f"Portfolio Value: ${portfolio['portfolio_value']:.2f} (Cash: ${portfolio['cash']:.2f})")
        trade_logger.info(f"P&L: ${portfolio['total_pnl']:.2f} (Realized: ${portfolio['realized_pnl_total']:.2f}, " +
                         f"Unrealized: ${portfolio['unrealized_pnl_total']:.2f})")
        trade_logger.info(f"Total Commission: ${portfolio['total_commission']:.2f}")
        trade_logger.info(separator)
        trade_logger.info("SECURITY DETAILS:")
        trade_logger.info(f"{'Symbol':<8} {'Position':<10} {'Avg Price':<12} {'Mkt Price':<12} {'Value':<14} {'R-PnL':<14} {'U-PnL':<14} {'Trades':<8}")
        trade_logger.info("-" * 80)
        
        for security in sorted_securities:
            symbol = security['symbol']
            position = security['position']
            avg_price = security['avg_price']
            market_price = security['market_price']
            position_value = security['position_value']
            realized_pnl = security['realized_pnl']
            unrealized_pnl = security['unrealized_pnl']
            
            # Get trade counts
            stats = self.order_manager.get_security_stats(symbol)
            trades = stats.get('buys', 0) + stats.get('sells', 0)
            
            trade_logger.info(f"{symbol:<8} {position:<10,d} ${avg_price:<10.2f} ${market_price:<10.2f} " +
                             f"${position_value:<12.2f} ${realized_pnl:<12.2f} ${unrealized_pnl:<12.2f} {trades:<8,d}")
        
        trade_logger.info(separator)
    
    async def _update_orders_loop(self):
        """Loop to update order status"""
        while self.running:
            await self.order_manager.update_order_status()
            await asyncio.sleep(0.2)
    
    async def place_order(self, symbol: str, side: str, quantity: int, 
                         order_type: str = "limit", price: float = None,
                         time_in_force: str = "day") -> dict:
        """Place an order in the simulation"""
        # Update trading stats
        self.trading_stats["buy_orders" if side == "buy" else "sell_orders"] += 1
        
        # Place the order
        order = await self.order_manager.place_order(
            symbol, side, quantity, order_type, price, time_in_force
        )
        
        # Add to trade history
        self.trade_history.append({
            "time": datetime.now().isoformat(),
            "action": f"{side.upper()} {order_type.upper()}",
            "symbol": symbol,
            "quantity": quantity,
            "price": price if order_type == "limit" else "MARKET",
            "order_id": order["id"]
        })
        
        return order
    
    def stop(self):
        """Stop the trading simulation"""
        self.running = False
        self.market_simulator.stop()
    
    def set_simulation_speed(self, speed: float):
        """Set simulation speed"""
        self.market_simulator.set_simulation_speed(speed)
    
    def set_status_interval(self, seconds: int):
        """Set how often status reports are generated"""
        self.status_report_interval = max(5, seconds)  # Minimum 5 seconds
        logger.info(f"Status reporting interval set to {self.status_report_interval} seconds")
    
    def inject_market_event(self, event_type: str, **params):
        """Inject a market event into the simulation"""
        if event_type == "shock":
            symbol = params.get("symbol")
            magnitude = params.get("magnitude", 0.01)
            self.market_simulator.inject_market_shock(symbol, magnitude)
        
        # Log the event
        logger.info(f"Injected market event: {event_type} with params {params}")
        trade_logger.info(f"MARKET EVENT: {event_type} {json.dumps(params)}")
    
    def get_portfolio_summary(self) -> dict:
        """Get a summary of the current portfolio"""
        return self.order_manager.get_portfolio_summary()
    
    def get_detailed_portfolio_summary(self) -> dict:
        """Get a detailed summary with per-security breakdown"""
        return self.order_manager.get_detailed_portfolio_summary()
    
    def get_trading_stats(self) -> dict:
        """Get trading statistics"""
        # Update stats from order manager
        total_commission = sum(fill.get("commission", 0) for fill in self.order_manager.order_fills)
        
        self.trading_stats["trades_executed"] = len(self.order_manager.order_fills)
        self.trading_stats["filled_value"] = sum(fill["value"] for fill in self.order_manager.order_fills)
        self.trading_stats["commissions_paid"] = total_commission
        
        return self.trading_stats
    
    def get_symbol_data(self, symbol: str) -> dict:
        """Get current data for a symbol including position"""
        market_data = self.market_simulator.get_market_data(symbol)
        position = self.order_manager.get_position(symbol)
        
        if not market_data:
            return {"symbol": symbol, "error": "Symbol not found"}
        
        mid_price = (market_data["bid"] + market_data["ask"]) / 2
        
        return {
            "symbol": symbol,
            "bid": market_data["bid"],
            "ask": market_data["ask"],
            "mid": mid_price,
            "spread": market_data["ask"] - market_data["bid"],
            "spread_bps": (market_data["ask"] - market_data["bid"]) / mid_price * 10000,
            "position": position["quantity"] if position else 0,
            "avg_price": position["avg_price"] if position else 0,
            "unrealized_pnl": (mid_price - position["avg_price"]) * position["quantity"] if position else 0
        }


# Example usage with improved market making strategy
async def run_market_making_example():
    # Setup logging 
    logging.basicConfig(level=logging.INFO, 
                       format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
    
    # Initialize simulator with common stock symbols
    symbols = ["AAPL", "MSFT", "GOOGL", "AMZN", "META", "TSLA", "NVDA", "SPY"]
    simulator = TradingSimulator(symbols)
    
    # Configure reporting
    simulator.set_status_interval(15)  # Status report every 15 seconds
    
    # Start simulation
    sim_task = asyncio.create_task(simulator.start())
    
    # Set simulation speed to 5x normal
    simulator.set_simulation_speed(5.0)
    
    # Wait for simulation to initialize
    await asyncio.sleep(2)
    
    # Market making strategy with per-symbol parameters
    symbol_params = {
        "AAPL": {"spread_bps": 10, "size": 15, "refresh_seconds": 7},
        "MSFT": {"spread_bps": 12, "size": 10, "refresh_seconds": 8},
        "GOOGL": {"spread_bps": 15, "size": 8, "refresh_seconds": 10},
        "AMZN": {"spread_bps": 12, "size": 7, "refresh_seconds": 9},
        "META": {"spread_bps": 15, "size": 6, "refresh_seconds": 12},
        "TSLA": {"spread_bps": 20, "size": 15, "refresh_seconds": 5},
        "NVDA": {"spread_bps": 18, "size": 12, "refresh_seconds": 6},
        "SPY": {"spread_bps": 5, "size": 20, "refresh_seconds": 15}
    }
    
    # Set default parameters for any symbol not specified
    default_params = {"spread_bps": 10, "size": 10, "refresh_seconds": 10}
    
    # Track last refresh time for each symbol
    last_refresh = {symbol: time.time() for symbol in symbols}
    
    # Run for 45 seconds (keeps the example demo-friendly; bump this up for a longer backtest)
    end_time = time.time() + 45
    
    while time.time() < end_time and simulator.running:
        current_time = time.time()
        
        # Check each symbol
        for symbol in symbols:
            # Get parameters for this symbol
            params = symbol_params.get(symbol, default_params)
            refresh_seconds = params["refresh_seconds"]
            
            # Check if it's time to refresh orders for this symbol
            if current_time - last_refresh[symbol] >= refresh_seconds:
                # Cancel existing orders
                for order in simulator.order_manager.get_open_orders(symbol):
                    simulator.order_manager.cancel_order(order["id"])
                
                # Get current market data
                data = simulator.market_simulator.get_market_data(symbol)
                if not data:
                    continue
                    
                mid_price = (data["bid"] + data["ask"]) / 2
                
                # Calculate order price based on spread in basis points
                spread_bps = params["spread_bps"]
                half_spread_pct = spread_bps / 20000  # Convert half-spread from bps to percentage
                
                bid_price = round(mid_price * (1 - half_spread_pct), 2)
                ask_price = round(mid_price * (1 + half_spread_pct), 2)
                
                # Get base size for this symbol
                base_size = params["size"]
                
                # Adjust size based on current position to manage inventory
                position = simulator.order_manager.get_position(symbol)
                current_position = position["quantity"] if position else 0
                
                # Scale order sizes to manage inventory risk
                # Buy less if we already have a large long position, sell more
                # Sell less if we already have a large short position, buy more
                position_factor = max(0.5, 1 - abs(current_position) / (base_size * 10))
                
                # Adjust sizes with inventory skew
                bid_size = max(1, int(base_size * (1.5 if current_position < 0 else position_factor)))
                ask_size = max(1, int(base_size * (1.5 if current_position > 0 else position_factor)))
                
                # Place orders
                await simulator.place_order(symbol, "buy", bid_size, "limit", bid_price)
                await simulator.place_order(symbol, "sell", ask_size, "limit", ask_price)
                
                # Update last refresh time
                last_refresh[symbol] = current_time
        
        # Sleep a short time before next check
        await asyncio.sleep(0.5)
    
    # Generate some market shocks during simulation
    # Random single-symbol shock
    await asyncio.sleep(10)
    shock_symbol = random.choice(symbols)
    simulator.inject_market_event("shock", symbol=shock_symbol, magnitude=0.02)

    # Market-wide shock a bit later
    await asyncio.sleep(15)
    simulator.inject_market_event("shock", magnitude=0.01)

    # Run a bit longer to see effects of shocks
    await asyncio.sleep(10)
    
    # Stop simulation
    simulator.stop()
    await sim_task
    
    # Final report will be generated as part of the stop process

if __name__ == "__main__":
    # Run the example
    asyncio.run(run_market_making_example())