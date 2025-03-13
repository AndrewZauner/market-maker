import logging
import websockets
from typing import List, Optional
import json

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

class MarketDataService:
    """Handles real-time market data via websockets"""
    
    def __init__(self, api_config: dict, symbols: List[str]):
        self.api_config = api_config
        self.symbols = symbols
        self.market_data = {}  # Store latest market data
        self.websocket = None
        self.running = False
        self.callbacks = []  # List of callback functions to call on data update
        
        # Add SPY for market direction tracking
        if "SPY" not in self.symbols:
            self.symbols.append("SPY")
    
    async def connect(self):
        """Connect to websocket API"""
        provider = self.api_config["provider"].lower()
        
        if provider == "alpaca":
            key = self.api_config["key"]
            secret = self.api_config["secret"]
            
            # Alpaca has separate endpoints for data and trading
            if self.api_config.get("paper_trading", True):
                trading_url = "https://paper-api.alpaca.markets"
            else:
                trading_url = "https://api.alpaca.markets"
                
            # Use Alpaca's data API
            socket_url = "wss://stream.data.alpaca.markets/v2/iex"
            
            # Authenticate
            auth = {"action": "auth", "key": key, "secret": secret}
            
            # Subscribe to quotes
            subscription = {
                "action": "subscribe",
                "quotes": self.symbols
            }
            
            try:
                async with websockets.connect(socket_url) as ws:
                    self.websocket = ws
                    self.running = True
                    
                    # Send authentication
                    await ws.send(json.dumps(auth))
                    auth_response = await ws.recv()
                    logger.info(f"Authentication response: {auth_response}")
                    
                    # Subscribe to data
                    await ws.send(json.dumps(subscription))
                    subscription_response = await ws.recv()
                    logger.info(f"Subscription response: {subscription_response}")
                    
                    # Process incoming data
                    while self.running:
                        try:
                            message = await ws.recv()
                            await self._process_message(message)
                        except Exception as e:
                            logger.error(f"Error processing websocket message: {e}")
            except Exception as e:
                logger.error(f"Websocket connection error: {e}")
                self.running = False
        else:
            logger.error(f"Unsupported API provider: {provider}")
    
    async def _process_message(self, message: str):
        """Process incoming websocket messages"""
        try:
            data = json.loads(message)
            
            # Alpaca specific message handling
            if isinstance(data, list):
                for item in data:
                    msg_type = item.get("T")
                    
                    # Quote update
                    if msg_type == "q":
                        symbol = item.get("S")
                        if symbol in self.symbols:
                            self.market_data[symbol] = {
                                "bid": float(item.get("bp", 0)),
                                "ask": float(item.get("ap", 0)),
                                "bid_size": int(item.get("bs", 0)),
                                "ask_size": int(item.get("as", 0)),
                                "timestamp": item.get("t", 0) / 1000000000  # Convert nanoseconds to seconds
                            }
                            
                            # Notify callbacks
                            for callback in self.callbacks:
                                await callback(symbol, self.market_data[symbol])
            
        except json.JSONDecodeError:
            logger.error(f"Invalid JSON in websocket message: {message}")
        except Exception as e:
            logger.error(f"Error processing message: {e}, message: {message}")
    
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
    
    def stop(self):
        """Stop the websocket connection"""
        self.running = False
