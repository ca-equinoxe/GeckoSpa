"""Filesystem locations that differ between the Linux server and the Android app."""

from __future__ import annotations

import os
from pathlib import Path


def data_dir() -> Path:
    override = os.getenv("GECKOSPA_DATA_DIR", "").strip()
    if override:
        path = Path(override)
        path.mkdir(parents=True, exist_ok=True)
        return path
    return Path(__file__).resolve().parent.parent


def static_dir() -> Path:
    override = os.getenv("GECKOSPA_STATIC", "").strip()
    if override:
        return Path(override)
    packaged = Path(__file__).resolve().parent / "static"
    if packaged.is_dir():
        return packaged
    return Path(__file__).resolve().parent.parent / "static"
