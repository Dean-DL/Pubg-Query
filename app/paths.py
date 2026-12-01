"""Separate bundled resources from writable application data."""
import os
from pathlib import Path

RESOURCE_ROOT = Path(__file__).resolve().parents[1]
DESKTOP = bool(os.environ.get("PUBG_QUERY_DESKTOP_ROOT"))
DATA_ROOT = Path(os.environ["PUBG_QUERY_DESKTOP_ROOT"]) if DESKTOP else RESOURCE_ROOT
