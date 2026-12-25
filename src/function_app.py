"""Azure Functions for customer inquiries and inventory tracking."""

from __future__ import annotations

import json
import logging

import azure.functions as func

from inquiry_service import InquiryValidationError, process_inquiry
from inventory_service import run_inventory_scan

app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)
logger = logging.getLogger(__name__)


def _json_response(payload: dict, status_code: int) -> func.HttpResponse:
    return func.HttpResponse(
        json.dumps(payload),
        status_code=status_code,
        mimetype="application/json",
    )


@app.route(route="health", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def health(req: func.HttpRequest) -> func.HttpResponse:
    return _json_response(
        {
            "status": "ok",
            "service": "customer-inquiry-manager",
            "functions": ["health", "create_inquiry", "inventory_tracker"],
        },
        200,
    )


@app.route(route="inquiries", methods=["POST"])
def create_inquiry(req: func.HttpRequest) -> func.HttpResponse:
    try:
        payload = req.get_json()
    except ValueError:
        return _json_response({"error": "Request body must be valid JSON."}, 400)

    try:
        ticket = process_inquiry(payload)
    except InquiryValidationError as exc:
        return _json_response({"error": str(exc)}, 400)
    except Exception:
        logger.exception("Failed to process customer inquiry.")
        return _json_response({"error": "Unable to process the inquiry."}, 500)

    return _json_response(ticket.to_dict(), 201)


@app.timer_trigger(schedule="0 */5 * * * *", arg_name="timer", run_on_startup=False)
def inventory_tracker(timer: func.TimerRequest) -> None:
    if timer.past_due:
        logger.warning("Inventory timer is running later than scheduled.")

    try:
        predictions = run_inventory_scan()
    except Exception:
        logger.exception("Inventory scan failed.")
        raise

    logger.info(
        "Inventory scan complete. Predictions: %s",
        json.dumps([prediction.to_ai_json() for prediction in predictions]),
    )
