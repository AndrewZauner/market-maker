import logging
import json
from typing import List, Dict, Any
import os

logger = logging.getLogger("MarketMaker")  # Use existing logger

class ConfigManager:
    """Handles configuration and parameters for the market maker"""
    
    DEFAULT_CONFIG = {
        "debug": False,
        "symbols": ["AAPL", "MSFT", "GOOGL", "AMZN", "META", "TSLA", "NVDA", "BRK.B", "JPM", "JNJ"],
        "api": {
            "provider": "alpaca",
            "key": "YOUR_API_KEY",
            "secret": "YOUR_API_SECRET",
            "paper_trading": True
        },
        "risk_parameters": {
            "max_position_size": 1000,
            "max_position_per_symbol": 100,
            "max_daily_loss": 500,
            "max_daily_profit": 1000,
            "max_inventory_skew": 0.3
        },
        "market_making": {
            "spread_factor": 0.1,
            "order_size": 1,
            "order_refresh_seconds": 30,
            "min_spread_bps": 5,
            "market_bias_threshold": 0.005,
            "max_bias_adjustment": 0.2
        }
    }
    
    def __init__(self, config_file: str = "config.json"):
        self.config_file = config_file
        self.config = self._load_config()
    
    def _load_config(self) -> Dict[str, Any]:
        """Load configuration from JSON file or environment variables"""
        config = self.DEFAULT_CONFIG.copy()
        try:
            if os.path.exists(self.config_file):
                with open(self.config_file, 'r') as f:
                    file_config = json.load(f)
                config.update(file_config)
                logger.info(f"Configuration loaded from {self.config_file}")
            else:
                logger.warning(f"Config file {self.config_file} not found.")
                self._save_config(config)
        except Exception as e:
            logger.error(f"Error loading config file: {e}. Using defaults.")
        
        env_debug = os.getenv("MARKET_MAKER_DEBUG")
        if env_debug is not None:
            config["debug"] = env_debug.lower() == "true"
            logger.info(f"Debug mode overridden by environment variable: {config['debug']}")

        env_key = os.getenv("MARKET_MAKER_API_KEY")
        env_secret = os.getenv("MARKET_MAKER_API_SECRET")
        if env_key:
            config["api"]["key"] = env_key
        if env_secret:
            config["api"]["secret"] = env_secret
        if env_key or env_secret:
            logger.info("API credentials overridden by environment variables")

        return config
    
    def _save_config(self, config: Dict[str, Any]) -> None:
        """Save configuration to file"""
        try:
            with open(self.config_file, 'w') as f:
                json.dump(config, f, indent=4)
            logger.info(f"Configuration saved to {self.config_file}")
        except Exception as e:
            logger.error(f"Error saving config: {e}")
    
    def get_symbols(self) -> List[str]:
        return self.config["symbols"]
    
    def get_api_config(self) -> Dict[str, Any]:
        return self.config["api"]
    
    def get_risk_parameters(self) -> Dict[str, Any]:
        return self.config["risk_parameters"]
    
    def get_market_making_params(self) -> Dict[str, Any]:
        return self.config["market_making"]
    
    def get_debug_mode(self) -> bool:
        return self.config["debug"]
    
    def update_config(self, new_config: Dict[str, Any]) -> None:
        self.config.update(new_config)
        self._save_config(self.config)
        logger.info("Configuration updated")