"""Customer inquiry classification, persistence, and Logic App notification."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import struct
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

PRIORITIES = ("High", "Med", "Low")
CATEGORIES = ("Billing", "Tech", "Sales")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_MESSAGE_LENGTH = 4000
SQL_COPT_SS_ACCESS_TOKEN = 1256

HIGH_KEYWORDS = (
    "locked",
    "lockout",
    "urgent",
    "outage",
    "down",
    "cannot login",
    "can't login",
    "cannot log in",
    "fraud",
    "emergency",
    "asap",
    "critical",
    "breach",
    "stolen",
)
LOW_KEYWORDS = (
    "question",
    "hours",
    "info",
    "brochure",
    "feedback",
    "thanks",
    "thank you",
    "newsletter",
)
BILLING_KEYWORDS = (
    "invoice",
    "bill",
    "billing",
    "payment",
    "charge",
    "refund",
    "subscription",
    "receipt",
    "price charged",
)
TECH_KEYWORDS = (
    "locked",
    "password",
    "login",
    "log in",
    "error",
    "bug",
    "outage",
    "crash",
    "api",
    "timeout",
    "unavailable",
)
SALES_KEYWORDS = (
    "quote",
    "pricing",
    "demo",
    "purchase",
    "upgrade",
    "plan",
    "sales",
    "trial",
    "buy",
)


@dataclass
class Classification:
    priority: str
    category: str
    classifier: str


@dataclass
class InquiryTicket:
    ticket_id: str
    customer_email: str
    message: str
    priority: str
    category: str
    classifier: str
    created_at: str
    logic_app_notified: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class InquiryValidationError(ValueError):
    """Raised when the inbound payload is invalid."""


def parse_inquiry_payload(payload: Any) -> tuple[str, str]:
    if not isinstance(payload, dict):
        raise InquiryValidationError("Request body must be a JSON object.")

    customer_email = str(payload.get("customer_email") or "").strip()
    message = str(payload.get("message") or "").strip()

    if not customer_email:
        raise InquiryValidationError("customer_email is required.")
    if not EMAIL_PATTERN.match(customer_email):
        raise InquiryValidationError("customer_email must be a valid email address.")
    if not message:
        raise InquiryValidationError("message is required.")
    if len(message) > MAX_MESSAGE_LENGTH:
        raise InquiryValidationError(
            f"message must be {MAX_MESSAGE_LENGTH} characters or fewer."
        )
    return customer_email, message


def classify_with_keywords(message: str) -> Classification:
    """Keyword fallback used when Azure OpenAI is unavailable."""
    text = message.lower()

    if any(keyword in text for keyword in HIGH_KEYWORDS):
        priority = "High"
    elif any(keyword in text for keyword in LOW_KEYWORDS):
        priority = "Low"
    else:
        priority = "Med"

    scores = {
        "Billing": sum(1 for keyword in BILLING_KEYWORDS if keyword in text),
        "Tech": sum(1 for keyword in TECH_KEYWORDS if keyword in text),
        "Sales": sum(1 for keyword in SALES_KEYWORDS if keyword in text),
    }
    category = max(scores, key=scores.get)
    if scores[category] == 0:
        category = "Tech"

    return Classification(priority=priority, category=category, classifier="mock-keywords")


def _normalize_label(value: str, allowed: tuple[str, ...], default: str) -> str:
    cleaned = (value or "").strip()
    for option in allowed:
        if cleaned.lower() == option.lower():
            return option
    aliases = {
        "medium": "Med",
        "med": "Med",
        "technical": "Tech",
        "technology": "Tech",
        "support": "Tech",
    }
    mapped = aliases.get(cleaned.lower())
    if mapped in allowed:
        return mapped
    return default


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


def classify_with_azure_openai(message: str) -> Classification:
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
                "role": "system",
                "content": (
                    "Classify a customer inquiry. Return JSON only with keys "
                    "priority and category. priority must be High, Med, or Low. "
                    "category must be Billing, Tech, or Sales. "
                    "High means the customer is blocked, losing money, or facing "
                    "an outage or security issue."
                ),
            },
            {"role": "user", "content": message},
        ],
    )
    content = completion.choices[0].message.content or "{}"
    parsed = _extract_json_object(content)
    return Classification(
        priority=_normalize_label(str(parsed.get("priority", "")), PRIORITIES, "Med"),
        category=_normalize_label(str(parsed.get("category", "")), CATEGORIES, "Tech"),
        classifier="azure-openai",
    )


def classify_message(message: str) -> Classification:
    force_mock = os.getenv("FORCE_MOCK_AI", "").strip().lower() in {"1", "true", "yes"}
    endpoint = os.getenv("AZURE_OPENAI_ENDPOINT", "").strip()
    if force_mock or not endpoint:
        logger.info("Using keyword mock classifier.")
        return classify_with_keywords(message)

    try:
        return classify_with_azure_openai(message)
    except Exception:
        logger.exception("Azure OpenAI classification failed; using keyword mock.")
        return classify_with_keywords(message)


def _sql_configured() -> bool:
    return bool(os.getenv("AZURE_SQL_SERVER", "").strip() and os.getenv("AZURE_SQL_DATABASE", "").strip())


def _local_db_path() -> str:
    return os.getenv("LOCAL_SQLITE_PATH", os.path.join(os.getcwd(), "local_inquiries.db"))


def _ensure_sqlite(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS CustomerInquiries (
            TicketId TEXT PRIMARY KEY,
            CustomerEmail TEXT NOT NULL,
            Message TEXT NOT NULL,
            Priority TEXT NOT NULL,
            Category TEXT NOT NULL,
            Classifier TEXT NOT NULL,
            CreatedAt TEXT NOT NULL
        )
        """
    )
    connection.commit()


def _save_sqlite(ticket: InquiryTicket) -> None:
    path = _local_db_path()
    with sqlite3.connect(path) as connection:
        _ensure_sqlite(connection)
        connection.execute(
            """
            INSERT INTO CustomerInquiries (
                TicketId, CustomerEmail, Message, Priority, Category, Classifier, CreatedAt
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ticket.ticket_id,
                ticket.customer_email,
                ticket.message,
                ticket.priority,
                ticket.category,
                ticket.classifier,
                ticket.created_at,
            ),
        )
        connection.commit()
    logger.info("Saved ticket %s to local SQLite store %s", ticket.ticket_id, path)


def _odbc_token_struct() -> bytes:
    token = _azure_credential().get_token("https://database.windows.net/.default").token
    token_bytes = token.encode("utf-16-le")
    return struct.pack(f"<I{len(token_bytes)}s", len(token_bytes), token_bytes)


def _save_azure_sql(ticket: InquiryTicket) -> None:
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
    with pyodbc.connect(
        connection_string,
        attrs_before={SQL_COPT_SS_ACCESS_TOKEN: token_struct},
    ) as connection:
        cursor = connection.cursor()
        cursor.execute(
            """
            INSERT INTO dbo.CustomerInquiries (
                TicketId, CustomerEmail, Message, Priority, Category, Classifier, CreatedAt
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ticket.ticket_id,
            ticket.customer_email,
            ticket.message,
            ticket.priority,
            ticket.category,
            ticket.classifier,
            ticket.created_at,
        )
        connection.commit()
    logger.info("Saved ticket %s to Azure SQL.", ticket.ticket_id)


def save_ticket(ticket: InquiryTicket) -> None:
    if _sql_configured():
        _save_azure_sql(ticket)
        return
    if os.getenv("ALLOW_LOCAL_STORE", "true").strip().lower() in {"1", "true", "yes"}:
        _save_sqlite(ticket)
        return
    raise RuntimeError("Azure SQL is not configured and local store is disabled.")


def notify_logic_app(ticket: InquiryTicket) -> bool:
    trigger_url = os.getenv("LOGIC_APP_TRIGGER_URL", "").strip()
    if not trigger_url:
        logger.info("LOGIC_APP_TRIGGER_URL is not set; skipping Logic App notification.")
        return False

    payload = json.dumps(
        {
            "ticket_id": ticket.ticket_id,
            "customer_email": ticket.customer_email,
            "message": ticket.message,
            "priority": ticket.priority,
            "category": ticket.category,
        }
    ).encode("utf-8")
    request = Request(
        trigger_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=20) as response:
            logger.info(
                "Logic App accepted ticket %s with status %s",
                ticket.ticket_id,
                response.status,
            )
            return 200 <= response.status < 300
    except HTTPError as exc:
        logger.error("Logic App returned HTTP %s for ticket %s", exc.code, ticket.ticket_id)
        return False
    except URLError:
        logger.exception("Logic App notification failed for ticket %s", ticket.ticket_id)
        return False


def process_inquiry(payload: Any) -> InquiryTicket:
    customer_email, message = parse_inquiry_payload(payload)
    classification = classify_message(message)
    ticket = InquiryTicket(
        ticket_id=str(uuid.uuid4()),
        customer_email=customer_email,
        message=message,
        priority=classification.priority,
        category=classification.category,
        classifier=classification.classifier,
        created_at=datetime.now(timezone.utc).isoformat(),
        logic_app_notified=False,
    )
    save_ticket(ticket)
    ticket.logic_app_notified = notify_logic_app(ticket)
    return ticket
