"""Locations for user-wide Theta preferences and custom themes."""

import os
from pathlib import Path


def user_config_dir() -> Path:
    config_home = os.environ.get("XDG_CONFIG_HOME")
    return (Path(config_home) if config_home and Path(config_home).is_absolute()
            else Path.home() / ".config") / "thetaide"


def user_settings_path() -> Path:
    return user_config_dir() / "settings.toml"


def user_themes_path() -> Path:
    return user_config_dir() / ".appearance.json"
