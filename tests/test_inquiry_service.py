import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from inquiry_service import (  # noqa: E402
    InquiryValidationError,
    classify_with_keywords,
    parse_inquiry_payload,
    process_inquiry,
)


@pytest.fixture(autouse=True)
def local_demo_env(tmp_path, monkeypatch):
    monkeypatch.setenv("FORCE_MOCK_AI", "true")
    monkeypatch.setenv("ALLOW_LOCAL_STORE", "true")
    monkeypatch.setenv("LOCAL_SQLITE_PATH", str(tmp_path / "inquiries.db"))
    monkeypatch.delenv("AZURE_OPENAI_ENDPOINT", raising=False)
    monkeypatch.delenv("AZURE_SQL_SERVER", raising=False)
    monkeypatch.delenv("AZURE_SQL_DATABASE", raising=False)
    monkeypatch.delenv("LOGIC_APP_TRIGGER_URL", raising=False)


def test_locked_account_is_high_priority_tech():
    result = classify_with_keywords("My account is locked and I cannot login.")
    assert result.priority == "High"
    assert result.category == "Tech"
    assert result.classifier == "mock-keywords"


def test_invoice_question_is_billing():
    result = classify_with_keywords("Please resend my invoice and explain the payment.")
    assert result.category == "Billing"
    assert result.priority in {"High", "Med", "Low"}


def test_thanks_and_hours_are_low_priority():
    result = classify_with_keywords("Thanks for the brochure. What are your support hours?")
    assert result.priority == "Low"


def test_sales_demo_request():
    result = classify_with_keywords("We want a product demo and a pricing quote.")
    assert result.category == "Sales"


def test_parse_rejects_invalid_email():
    with pytest.raises(InquiryValidationError):
        parse_inquiry_payload({"customer_email": "not-an-email", "message": "Hello"})


def test_parse_requires_message():
    with pytest.raises(InquiryValidationError):
        parse_inquiry_payload({"customer_email": "test@test.com", "message": "  "})


def test_process_inquiry_persists_locally():
    ticket = process_inquiry(
        {"customer_email": "test@test.com", "message": "Account is locked, please help."}
    )
    assert ticket.priority == "High"
    assert ticket.category == "Tech"
    assert ticket.customer_email == "test@test.com"
    assert ticket.logic_app_notified is False
    assert os.path.exists(os.environ["LOCAL_SQLITE_PATH"])
