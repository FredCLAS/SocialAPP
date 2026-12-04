"""First-run setup and health checks. Nothing here sends anything or spends money."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from .config import ConfigError, load_config
from .db import connect, migrate_up
from .paths import PACKAGE_TEMPLATE, app_support, config_path, db_path
from .secrets import KeychainStore, SecretNotFound


def setup(dest_config: Path | None = None) -> list[str]:
    """Create folders, copy the config template if none exists, and migrate the database."""
    lines = []
    root = app_support()
    for sub in ("assets", "zoice-queue", "reports", "exports"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    target = dest_config or (root / "brands.toml")
    if not target.exists():
        shutil.copyfile(PACKAGE_TEMPLATE, target)
        lines.append(f"created config: {target}")
    else:
        lines.append(f"config exists: {target}")
    conn = connect(db_path())
    try:
        applied = migrate_up(conn)
        lines.append(f"database ready: {db_path()} (new migrations: {applied or 'none'})")
    finally:
        conn.close()
    return lines


def _placeholders(text: str) -> list[str]:
    return sorted({m for m in __import__("re").findall(r"REPLACE_[A-Z_]+", text)})


def doctor() -> list[tuple[str, str, str]]:
    """Returns (status, check, detail). status: OK, WARN, MISSING."""
    out: list[tuple[str, str, str]] = []
    ver = sys.version_info
    out.append(("OK" if ver >= (3, 12) else "MISSING", "Python 3.12+", f"{ver.major}.{ver.minor}.{ver.micro}"))

    cfg_file = config_path()
    try:
        cfg = load_config(cfg_file)
        out.append(("OK", "config loads", str(cfg_file)))
        left = _placeholders(cfg_file.read_text(encoding="utf-8"))
        if left:
            out.append(("WARN", "setup values still placeholders", ", ".join(left)))
        else:
            out.append(("OK", "no placeholders left", ""))
        out.append(("OK" if cfg.dry_run else "WARN", "mode",
                    "dry-run (default)" if cfg.dry_run else "live by default in config"))
    except (ConfigError, OSError) as exc:
        out.append(("MISSING", "config loads", str(exc)))

    try:
        conn = connect(db_path())
        migrate_up(conn)
        conn.close()
        out.append(("OK", "database", str(db_path())))
    except Exception as exc:  # report, don't crash
        out.append(("MISSING", "database", f"{type(exc).__name__}: {exc}"))

    try:
        KeychainStore().get("socialops.doctor", "probe")
        out.append(("OK", "Keychain", "available"))
    except SecretNotFound:
        out.append(("OK", "Keychain", "available (probe entry not set, which is expected)"))
    except RuntimeError as exc:
        out.append(("WARN", "Keychain", str(exc)))

    for mod, purpose in (("openpyxl", "XLSX lead lists"), ("dns.resolver", "MX checks for leads")):
        try:
            __import__(mod)
            out.append(("OK", mod, purpose))
        except ImportError:
            out.append(("WARN", mod, f"not installed; {purpose} unavailable (pip install 'socialops[leads]')"))
    return out
