import logging
import websockets
from typing import List, Optional, Callable
import json
import asyncio
from abc import ABC, abstractmethod
import random
import time

logger = logging.getLogger("MarketMaker")  # Use existing logger

# Abstract Market Data Source Interface
class MarketDataSource(ABC):
    @abstractmethod
    async def connect(self, symbols: List[str], callback: Callable): pass
    
    @abstractmethod
    def stop(self): pass

class AlpacaMarketDataSource(MarketDataSource):
    def __init__(self, api_config: dict):
        self.api_config = api_config
        self.websocket = None
        self.running = False

    async def connect(self, symbols: List[str], callback: Callable):
        key = self.api_config["key"]
        secret = self.api_config["secret"]
        socket_url = "wss://stream.data.alpaca.markets/v2/iex"
        auth = {"action": "auth", "key": key, "secret": secret}
        subscription = {"action": "subscribe", "quotes": symbols}

        try:
            async with websockets.connect(socket_url) as ws:
                self.websocket = ws
                self.running = True
                await ws.send(json.dumps(auth))
                logger.info(f"Authentication response: {await ws.recv()}")
                await ws.send(json.dumps(subscription))
                logger.info(f"Subscription response: {await ws.recv()}")

                while self.running:
                    try:
                        message = await ws.recv()
                        data = json.loads(message)
                        if isinstance(data, list):
                            for item in data:
                                if item.get("T") == "q" and item.get("S") in symbols:
                                    quote = {
                                        "bid": float(item.get("bp", 0)),
                                        "ask": float(item.get("ap", 0)),
                                        "bid_size": int(item.get("bs", 0)),
                                        "ask_size": int(item.get("as", 0)),
                                        "timestamp": float(item.get("t", 0)) / 1000000000
                                    }
                                    await callback(item["S"], quote)
                    except Exception as e:
                        logger.error(f"Error processing websocket message: {e}")
        except Exception as e:
            logger.error(f"Websocket connection error: {e}")
            self.running = False

    def stop(self):
        self.running = False

class SimulatedMarketDataSource(MarketDataSource):
    def __init__(self):
        self.running = False
        self.initial_prices = {}
        self.trends = {}  # Symbol -> trend direction (1 up, -1 down)

    async def connect(self, symbols: List[str], callback: Callable):
        self.running = True
        for symbol in symbols:
            self.initial_prices[symbol] = random.uniform(100, 200)
            self.trends[symbol] = random.choice([1, -1])  # Random initial trend
        
        while self.running:
            try:
                for symbol in symbols:
                    price = self.initial_prices[symbol]
                    # Simulate trend with noise
                    trend_move = self.trends[symbol] * random.uniform(0.05, 0.2)  # Trend component
                    noise = random.uniform(-0.1, 0.1)  # Random noise
                    price += trend_move + noise
                    # Occasionally reverse trend
                    if random.random() < 0.05:  # 5% chance per update
                        self.trends[symbol] *= -1
                    self.initial_prices[symbol] = max(price, 1.0)  # Prevent negative prices
                    
                    spread = random.uniform(0.05, 0.15)  # Wider spread for realism
                    quote = {
                        "bid": price - spread / 2,
                        "ask": price + spread / 2,
                        "bid_size": random.randint(10, 100),
                        "ask_size": random.randint(10, 100),
                        "timestamp": time.time()
                    }
                    await callback(symbol, quote)
                await asyncio.sleep(1)  # Update every second
            except Exception as e:
                logger.error(f"Error in simulated data loop: {e}")
                await asyncio.sleep(5)

    def stop(self):
        self.running = False

class MarketDataService:
    """Handles real-time market data"""
    
    def __init__(self, api_config: dict, symbols: List[str], debug: bool = False):
        self.api_config = api_config
        self.symbols = symbols[:]
        self.market_data = {}
        self.running = False
        self.callbacks = []
        
        if "SPY" not in self.symbols:
            self.symbols.append("SPY")
        
        self.data_source = SimulatedMarketDataSource() if debug else AlpacaMarketDataSource(api_config)
    
    async def connect(self):
        self.running = True
        await self.data_source.connect(self.symbols, self._process_message)
    
    async def _process_message(self, symbol: str, quote: dict):
        try:
            self.market_data[symbol] = quote
            for callback in self.callbacks:
                await callback(symbol, quote)
        except AttributeError as e:
            logger.error(f"Error processing data for {symbol}: {e}")
        
    
    def get_market_data(self, symbol: str) -> Optional[dict]:
        return self.market_data.get(symbol)
    
    def get_current_price(self, symbol: str) -> Optional[float]:
        data = self.market_data.get(symbol)
        if data and data.get("bid") and data.get("ask"):
            return (data["bid"] + data["ask"]) / 2
        return None
    
    def get_current_spread(self, symbol: str) -> Optional[float]:
        data = self.market_data.get(symbol)
        if data and data.get("bid") and data.get("ask"):
            return data["ask"] - data["bid"]
        return None
    
    def register_callback(self, callback):
        self.callbacks.append(callback)
    
    def stop(self):
        self.running = False
        self.data_source.stop()