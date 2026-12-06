"""Writable per-user paths for CyanDeal, including PyInstaller installs."""
from __future__ import annotations
import os
from pathlib import Path

APP_NAME = "CyanDealScanner"

def user_data_dir() -> Path:
    """Return a writable per-user data folder, never the EXE install folder."""
    root = os.environ.get("LOCALAPPDATA")
    if root:
        path = Path(root) / APP_NAME
    else:
        path = Path.home() / f".{APP_NAME.lower()}"
    path.mkdir(parents=True, exist_ok=True)
    return path
