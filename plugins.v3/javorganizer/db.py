"""Shared SQLite WAL connection helper and common configuration defaults."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Mapping, Optional

DEFAULT_MIRROR_LOCAL_ROOT = "/媒体库"


def connect_db(path: str | Path, timeout: float = 15.0) -> sqlite3.Connection:
    """Open a SQLite connection with busy_timeout to avoid lock errors under concurrency."""
    conn = sqlite3.connect(path, timeout=timeout)
    try:
        conn.execute(f"PRAGMA busy_timeout={int(timeout * 1000)}")
    except sqlite3.Error:
        pass
    return conn


def init_db_wal(path: str | Path, timeout: float = 15.0) -> None:
    """Enable WAL journal mode and normal sync on a SQLite database when supported."""
    try:
        with connect_db(path, timeout=timeout) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
    except sqlite3.Error:
        pass


def mirror_local_root(cfg: Optional[Mapping[str, Any]] = None) -> str:
    """Return normalized local mirror root prefix (default '/媒体库')."""
    raw = str((cfg or {}).get("mirror_local_root") or DEFAULT_MIRROR_LOCAL_ROOT).strip()
    clean = "/" + raw.strip("/")
    return clean if clean != "/" else DEFAULT_MIRROR_LOCAL_ROOT


def is_in_mirror_root(path: str | Path, cfg: Optional[Mapping[str, Any]] = None) -> bool:
    """Check whether path lies under the configured local mirror root."""
    root = mirror_local_root(cfg)
    try:
        return Path(path).is_relative_to(root)
    except (TypeError, ValueError):
        return str(path).startswith(root)
