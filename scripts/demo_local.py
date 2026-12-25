#!/usr/bin/env python3
"""Run the inquiry pipeline locally with the keyword mock and SQLite store."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

os.environ.setdefault("FORCE_MOCK_AI", "true")
os.environ.setdefault("ALLOW_LOCAL_STORE", "true")
os.environ.setdefault("LOCAL_SQLITE_PATH", str(ROOT / "local_inquiries.db"))
os.environ.pop("AZURE_OPENAI_ENDPOINT", None)
os.environ.pop("AZURE_SQL_SERVER", None)
os.environ.pop("LOGIC_APP_TRIGGER_URL", None)

from inquiry_service import process_inquiry  # noqa: E402

SAMPLES = [
    {
        "customer_email": "alex@example.com",
        "message": "My account is locked and I cannot login. This is urgent.",
    },
    {
        "customer_email": "blair@example.com",
        "message": "Please send a copy of last month's invoice and explain the extra charge.",
    },
    {
        "customer_email": "casey@example.com",
        "message": "Thanks for the brochure. What are your support hours?",
    },
    {
        "customer_email": "devon@example.com",
        "message": "We would like a pricing quote and a product demo for the sales team.",
    },
]


def main() -> None:
    payloads = SAMPLES
    if len(sys.argv) > 1:
        payloads = [json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))]

    print("Local demo: keyword classifier + SQLite (no Azure OpenAI or SQL required)\n")
    for payload in payloads:
        ticket = process_inquiry(payload)
        print(json.dumps(ticket.to_dict(), indent=2))
        print()


if __name__ == "__main__":
    main()
