"""Where the app keeps its files. SOCIALOPS_HOME overrides the folder (used for tests and side-by-side runs)."""

from __future__ import annotations

import os
from pathlib import Path

PACKAGE_TEMPLATE = Path(__file__).resolve().parent / "data" / "brands.template.toml"


def app_support() -> Path:
    override = os.environ.get("SOCIALOPS_HOME")
    if override:
        return Path(override).expanduser()
    return Path.home() / "Library" / "Application Support" / "SocialOps"


def config_path() -> Path:
    """Config resolution: SOCIALOPS_CONFIG, then the app's own brands.toml, then the packaged template."""
    env = os.environ.get("SOCIALOPS_CONFIG")
    if env:
        return Path(env).expanduser()
    own = app_support() / "brands.toml"
    if own.exists():
        return own
    return PACKAGE_TEMPLATE


def db_path() -> Path:
    return app_support() / "app.db"


def log_dir() -> Path:
    override = os.environ.get("SOCIALOPS_HOME")
    if override:
        return Path(override).expanduser() / "logs"
    return Path.home() / "Library" / "Logs" / "SocialOps"
