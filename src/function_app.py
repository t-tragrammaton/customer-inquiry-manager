"""Azure Functions timer trigger for the AI Inventory Tracker."""

from __future__ import annotations

import json
import logging

import azure.functions as func

from inventory_service import run_inventory_scan

app = func.FunctionApp()
logger = logging.getLogger(__name__)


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
