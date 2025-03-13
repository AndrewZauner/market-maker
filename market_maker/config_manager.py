import logging
import json
from typing import List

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

class ConfigManager:
    """Handles configuration and parameters for the market maker"""
    
    def __init__(self, config_file: str = "config.json"):
        self.config_file = config_file
        self.config = self._load_config()
        
    def _load_config(self) -> dict:
        """Load configuration from JSON file"""
        try:
            with open(self.config_file, 'r') as f:
                config = json.load(f)
            logger.info(f"Configuration loaded from {self.config_file}")
            return config
        except FileNotFoundError:
            logger.warning(f"Config file {self.config_file} not found. Using default configuration.")
            return self._create_default_config()
    
    def _create_default_config(self) -> dict:
        """Create default configuration"""
        default_config = {
            "symbols": ["AAPL", "MSFT", "GOOGL", "AMZN", "META", "TSLA", "NVDA", "BRK.B", "JPM", "JNJ"],
            "api": {
                "provider": "alpaca",
                "key": "YOUR_API_KEY",
                "secret": "YOUR_API_SECRET",
                "paper_trading": True
            },
            "risk_parameters": {
                "max_position_size": 1000,  # in dollars
                "max_position_per_symbol": 100,  # in dollars
                "max_daily_loss": 500,  # in dollars
                "max_daily_profit": 1000,  # stop when reached
                "max_inventory_skew": 0.3  # max allowed long/short bias (0-1)
            },
            "market_making": {
                "spread_factor": 0.1,  # percentage of current spread to add
                "order_size": 1,  # number of shares per order
                "order_refresh_seconds": 30,
                "min_spread_bps": 5,  # minimum spread in basis points
                "market_bias_threshold": 0.005,  # SPY movement threshold to adjust bias
                "max_bias_adjustment": 0.2  # maximum bias adjustment based on market
            }
        }
        
        # Save default config
        with open(self.config_file, 'w') as f:
            json.dump(default_config, f, indent=4)
        logger.info(f"Default configuration created at {self.config_file}")
        return default_config
    
    def get_symbols(self) -> List[str]:
        """Get the list of symbols to trade"""
        return self.config["symbols"]
    
    def get_api_config(self) -> dict:
        """Get API configuration"""
        return self.config["api"]
    
    def get_risk_parameters(self) -> dict:
        """Get risk parameters"""
        return self.config["risk_parameters"]
    
    def get_market_making_params(self) -> dict:
        """Get market making parameters"""
        return self.config["market_making"]
    
    def update_config(self, new_config: dict) -> None:
        """Update configuration"""
        self.config.update(new_config)
        with open(self.config_file, 'w') as f:
            json.dump(self.config, f, indent=4)
        logger.info("Configuration updated")