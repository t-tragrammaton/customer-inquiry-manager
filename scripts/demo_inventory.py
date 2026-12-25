#!/usr/bin/env python3
"""Run the inventory scan locally with SQLite mock data and the math fallback."""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

os.environ.setdefault("FORCE_MOCK_AI", "true")
os.environ.setdefault("ALLOW_LOCAL_STORE", "true")
os.environ.setdefault("LOCAL_INVENTORY_SQLITE_PATH", str(ROOT / "local_inventory.db"))
os.environ.pop("AZURE_OPENAI_ENDPOINT", None)
os.environ.pop("AZURE_SQL_SERVER", None)

from inventory_service import run_inventory_scan, seed_sqlite  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")


def main() -> None:
    db_path = seed_sqlite(os.environ["LOCAL_INVENTORY_SQLITE_PATH"])
    print(f"Local inventory demo: math fallback + SQLite at {db_path}\n")
    predictions = run_inventory_scan()
    print(json.dumps([prediction.to_ai_json() for prediction in predictions], indent=2))


if __name__ == "__main__":
    main()
