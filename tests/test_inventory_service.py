import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from inventory_service import (  # noqa: E402
    InventoryItem,
    build_openai_prompt,
    load_low_stock_items,
    predict_with_math,
    run_inventory_scan,
    seed_sqlite,
)


@pytest.fixture(autouse=True)
def local_demo_env(tmp_path, monkeypatch):
    db_path = tmp_path / "inventory.db"
    monkeypatch.setenv("FORCE_MOCK_AI", "true")
    monkeypatch.setenv("ALLOW_LOCAL_STORE", "true")
    monkeypatch.setenv("LOCAL_INVENTORY_SQLITE_PATH", str(db_path))
    monkeypatch.delenv("AZURE_OPENAI_ENDPOINT", raising=False)
    monkeypatch.delenv("AZURE_SQL_SERVER", raising=False)
    monkeypatch.delenv("AZURE_SQL_DATABASE", raising=False)
    seed_sqlite(str(db_path))


def test_math_fallback_divides_stock_by_rate():
    item = InventoryItem(1, "Wireless Mouse", 12, 4.0, 15)
    prediction = predict_with_math(item)
    assert prediction.item == "Wireless Mouse"
    assert prediction.days_until_stockout == 3.0
    assert prediction.recommended_reorder > 0
    assert prediction.source == "math-fallback"


def test_openai_prompt_matches_required_wording():
    item = InventoryItem(1, "Wireless Mouse", 12, 4.0, 15)
    prompt = build_openai_prompt(item)
    assert prompt.startswith("Item Wireless Mouse has 12 units left and sells 4.0 per day.")
    assert '{"item": "...", "days_until_stockout": X, "recommended_reorder": Y}' in prompt


def test_low_stock_query_returns_only_items_at_or_below_reorder_level():
    items = load_low_stock_items()
    names = {item.item_name for item in items}
    assert names == {"Wireless Mouse", "USB-C Hub", "Mechanical Keyboard"}
    assert all(item.current_stock <= item.reorder_level for item in items)


def test_scan_logs_json_predictions(caplog):
    with caplog.at_level("INFO"):
        predictions = run_inventory_scan()

    assert len(predictions) == 3
    logged = [record.message for record in caplog.records if record.message.startswith("Inventory prediction:")]
    assert len(logged) == 3
    payload = json.loads(logged[0].split("Inventory prediction: ", 1)[1])
    assert set(payload) == {"item", "days_until_stockout", "recommended_reorder"}
    assert os.path.exists(os.environ["LOCAL_INVENTORY_SQLITE_PATH"])
