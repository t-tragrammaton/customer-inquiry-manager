"""Low-stock inventory scan, Azure OpenAI forecast, and math fallback."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import sqlite3
import struct
from dataclasses import asdict, dataclass
from typing import Any

logger = logging.getLogger(__name__)

SQL_COPT_SS_ACCESS_TOKEN = 1256

MOCK_INVENTORY = (
    ("Wireless Mouse", 12, 4.0, 15),
    ("USB-C Hub", 8, 2.5, 10),
    ("Laptop Stand", 40, 1.5, 12),
    ("Mechanical Keyboard", 5, 3.0, 8),
    ("Webcam", 22, 1.0, 10),
)


@dataclass
class InventoryItem:
    item_id: int
    item_name: str
    current_stock: int
    daily_sales_rate: float
    reorder_level: int


@dataclass
class StockPrediction:
    item: str
    days_until_stockout: float
    recommended_reorder: int
    source: str

    def to_ai_json(self) -> dict[str, Any]:
        return {
            "item": self.item,
            "days_until_stockout": self.days_until_stockout,
            "recommended_reorder": self.recommended_reorder,
        }

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload.update(self.to_ai_json())
        return payload


def _extract_json_object(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).strip()
        text = re.sub(r"```$", "", text).strip()
    return json.loads(text)


def _azure_credential():
    from azure.identity import DefaultAzureCredential, ManagedIdentityCredential

    client_id = os.getenv("AZURE_CLIENT_ID", "").strip()
    if client_id:
        return ManagedIdentityCredential(client_id=client_id)
    return DefaultAzureCredential(exclude_interactive_browser_credential=True)


def predict_with_math(item: InventoryItem) -> StockPrediction:
    """Fallback when Azure OpenAI is unavailable: days = stock / rate."""
    rate = float(item.daily_sales_rate)
    stock = int(item.current_stock)
    days = (stock / rate) if rate > 0 else float("inf")
    cover_days = 14
    target_stock = math.ceil(rate * cover_days) if rate > 0 else item.reorder_level
    recommended = max(item.reorder_level, target_stock - stock, 0)
    return StockPrediction(
        item=item.item_name,
        days_until_stockout=round(days, 2) if math.isfinite(days) else days,
        recommended_reorder=int(recommended),
        source="math-fallback",
    )


def build_openai_prompt(item: InventoryItem) -> str:
    return (
        f"Item {item.item_name} has {item.current_stock} units left and sells "
        f"{item.daily_sales_rate} per day. Predict the exact day it will stock out "
        "and recommend a reorder quantity. Return ONLY valid JSON: "
        '{"item": "...", "days_until_stockout": X, "recommended_reorder": Y}'
    )


def predict_with_azure_openai(item: InventoryItem) -> StockPrediction:
    from azure.identity import get_bearer_token_provider
    from openai import AzureOpenAI

    endpoint = os.environ["AZURE_OPENAI_ENDPOINT"].rstrip("/")
    deployment = os.getenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")
    api_version = os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21")

    token_provider = get_bearer_token_provider(
        _azure_credential(),
        "https://cognitiveservices.azure.com/.default",
    )
    client = AzureOpenAI(
        azure_endpoint=endpoint,
        azure_ad_token_provider=token_provider,
        api_version=api_version,
    )
    completion = client.chat.completions.create(
        model=deployment,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "user",
                "content": build_openai_prompt(item),
            }
        ],
    )
    content = completion.choices[0].message.content or "{}"
    parsed = _extract_json_object(content)
    return StockPrediction(
        item=str(parsed.get("item") or item.item_name),
        days_until_stockout=float(parsed["days_until_stockout"]),
        recommended_reorder=int(parsed["recommended_reorder"]),
        source="azure-openai",
    )


def predict_stockout(item: InventoryItem) -> StockPrediction:
    force_mock = os.getenv("FORCE_MOCK_AI", "").strip().lower() in {"1", "true", "yes"}
    endpoint = os.getenv("AZURE_OPENAI_ENDPOINT", "").strip()
    if force_mock or not endpoint:
        logger.info("Using math fallback for %s.", item.item_name)
        return predict_with_math(item)

    try:
        return predict_with_azure_openai(item)
    except Exception:
        logger.exception("Azure OpenAI forecast failed for %s; using math fallback.", item.item_name)
        return predict_with_math(item)


def _sql_configured() -> bool:
    return bool(os.getenv("AZURE_SQL_SERVER", "").strip() and os.getenv("AZURE_SQL_DATABASE", "").strip())


def _local_db_path() -> str:
    return os.getenv("LOCAL_SQLITE_PATH", os.path.join(os.getcwd(), "local_inventory.db"))


def seed_sqlite(path: str | None = None) -> str:
    db_path = path or _local_db_path()
    with sqlite3.connect(db_path) as connection:
        connection.execute("DROP TABLE IF EXISTS CustomerInquiries")
        connection.execute("DROP TABLE IF EXISTS Inventory")
        connection.execute(
            """
            CREATE TABLE Inventory (
                ItemId INTEGER PRIMARY KEY AUTOINCREMENT,
                ItemName TEXT NOT NULL,
                CurrentStock INTEGER NOT NULL,
                DailySalesRate REAL NOT NULL,
                ReorderLevel INTEGER NOT NULL
            )
            """
        )
        connection.executemany(
            """
            INSERT INTO Inventory (ItemName, CurrentStock, DailySalesRate, ReorderLevel)
            VALUES (?, ?, ?, ?)
            """,
            MOCK_INVENTORY,
        )
        connection.commit()
    return db_path


def _query_sqlite_low_stock() -> list[InventoryItem]:
    path = _local_db_path()
    if not os.path.exists(path):
        seed_sqlite(path)
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT ItemId, ItemName, CurrentStock, DailySalesRate, ReorderLevel
            FROM Inventory
            WHERE CurrentStock <= ReorderLevel
            ORDER BY ItemId
            """
        ).fetchall()
    return [
        InventoryItem(
            item_id=int(row["ItemId"]),
            item_name=str(row["ItemName"]),
            current_stock=int(row["CurrentStock"]),
            daily_sales_rate=float(row["DailySalesRate"]),
            reorder_level=int(row["ReorderLevel"]),
        )
        for row in rows
    ]


def _odbc_token_struct() -> bytes:
    token = _azure_credential().get_token("https://database.windows.net/.default").token
    token_bytes = token.encode("utf-16-le")
    return struct.pack(f"<I{len(token_bytes)}s", len(token_bytes), token_bytes)


def _query_azure_sql_low_stock() -> list[InventoryItem]:
    import pyodbc

    server = os.environ["AZURE_SQL_SERVER"].strip()
    database = os.environ["AZURE_SQL_DATABASE"].strip()
    driver = os.getenv("AZURE_SQL_ODBC_DRIVER", "ODBC Driver 18 for SQL Server")
    connection_string = (
        f"Driver={{{driver}}};"
        f"Server=tcp:{server},1433;"
        f"Database={database};"
        "Encrypt=yes;"
        "TrustServerCertificate=no;"
        "Connection Timeout=30;"
    )
    token_struct = _odbc_token_struct()
    items: list[InventoryItem] = []
    with pyodbc.connect(
        connection_string,
        attrs_before={SQL_COPT_SS_ACCESS_TOKEN: token_struct},
    ) as connection:
        cursor = connection.cursor()
        cursor.execute(
            """
            SELECT ItemId, ItemName, CurrentStock, DailySalesRate, ReorderLevel
            FROM dbo.Inventory
            WHERE CurrentStock <= ReorderLevel
            ORDER BY ItemId
            """
        )
        for row in cursor.fetchall():
            items.append(
                InventoryItem(
                    item_id=int(row.ItemId),
                    item_name=str(row.ItemName),
                    current_stock=int(row.CurrentStock),
                    daily_sales_rate=float(row.DailySalesRate),
                    reorder_level=int(row.ReorderLevel),
                )
            )
    return items


def load_low_stock_items() -> list[InventoryItem]:
    if _sql_configured():
        return _query_azure_sql_low_stock()
    if os.getenv("ALLOW_LOCAL_STORE", "true").strip().lower() in {"1", "true", "yes"}:
        return _query_sqlite_low_stock()
    raise RuntimeError("Azure SQL is not configured and local store is disabled.")


def log_prediction(prediction: StockPrediction) -> None:
    """Write the prediction JSON to function logs / Application Insights."""
    logger.info("Inventory prediction: %s", json.dumps(prediction.to_ai_json()))


def run_inventory_scan() -> list[StockPrediction]:
    items = load_low_stock_items()
    logger.info("Found %s item(s) at or below reorder level.", len(items))
    predictions: list[StockPrediction] = []
    for item in items:
        prediction = predict_stockout(item)
        log_prediction(prediction)
        predictions.append(prediction)
    return predictions
