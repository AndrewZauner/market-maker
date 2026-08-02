import json

from market_maker.config_manager import ConfigManager


def test_missing_config_file_falls_back_to_defaults(tmp_path):
    config_file = tmp_path / "does_not_exist.json"

    manager = ConfigManager(config_file=str(config_file))

    assert manager.get_symbols() == ConfigManager.DEFAULT_CONFIG["symbols"]
    assert manager.get_debug_mode() is False
    # A missing config file gets written out with the defaults.
    assert config_file.exists()


def test_config_file_values_override_defaults(tmp_path):
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps({
        "symbols": ["AAPL"],
        "risk_parameters": {"max_position_size": 42},
    }))

    manager = ConfigManager(config_file=str(config_file))

    assert manager.get_symbols() == ["AAPL"]
    # Top-level keys are replaced wholesale, not deep-merged.
    assert manager.get_risk_parameters() == {"max_position_size": 42}


def test_debug_env_var_overrides_file(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps({"debug": False}))
    monkeypatch.setenv("MARKET_MAKER_DEBUG", "true")

    manager = ConfigManager(config_file=str(config_file))

    assert manager.get_debug_mode() is True


def test_api_credentials_env_vars_override_file(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps({
        "api": {"provider": "alpaca", "key": "file-key", "secret": "file-secret"}
    }))
    monkeypatch.setenv("MARKET_MAKER_API_KEY", "env-key")
    monkeypatch.setenv("MARKET_MAKER_API_SECRET", "env-secret")

    manager = ConfigManager(config_file=str(config_file))
    api_config = manager.get_api_config()

    assert api_config["key"] == "env-key"
    assert api_config["secret"] == "env-secret"


def test_update_config_persists_to_file(tmp_path):
    config_file = tmp_path / "config.json"
    manager = ConfigManager(config_file=str(config_file))

    manager.update_config({"symbols": ["MSFT"]})

    assert manager.get_symbols() == ["MSFT"]
    saved = json.loads(config_file.read_text())
    assert saved["symbols"] == ["MSFT"]
