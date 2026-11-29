import json
import logging
from datetime import datetime, timezone

from .aws_storage import claim_task, get_task, update_task

logger = logging.getLogger(__name__)


def _process_message(body: dict) -> None:
    user_id = body["user_id"]
    task_id = body["task_id"]
    task = get_task(user_id, task_id)
    if task is None or task["status"] == "completed":
        return
    if not claim_task(user_id, task_id):
        return

    events = task.get("events", [])
    completed = False
    try:
        from .graph import stream_research

        for update in stream_research(body["prompt"], user_id=user_id):
            if update["type"] == "agent":
                event = {key: update[key] for key in ("agent", "state", "status")}
                index = next((i for i, existing in enumerate(events) if existing["agent"] == event["agent"]), None)
                if index is None:
                    events.append(event)
                else:
                    events[index] = event
                update_task(
                    user_id,
                    task_id,
                    {"events": events, "updated_at": datetime.now(timezone.utc).isoformat()},
                )
            elif update["type"] == "done":
                result = update_task(
                    user_id,
                    task_id,
                    {
                        "status": "completed",
                        "result": update["answer"],
                        "events": events,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    },
                )
                if result is None:
                    raise RuntimeError("Task disappeared before the report was saved")
                completed = True

        if not completed:
            raise RuntimeError("Research workflow ended without a final report")
    except Exception as error:
        logger.exception("Research worker failed for task %s", task_id)
        if getattr(error, "status_code", None) == 400 and "API_KEY_INVALID" in str(error):
            events.append({
                "agent": "System",
                "state": "completed",
                "status": "Research stopped: the Gemini API key configured in AWS Secrets Manager is invalid.",
            })
            update_task(
                user_id,
                task_id,
                {
                    "status": "failed",
                    "events": events,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            return
        update_task(
            user_id,
            task_id,
            {"status": "queued", "updated_at": datetime.now(timezone.utc).isoformat()},
        )
        raise


def handler(event, context):
    failures = []
    for record in event.get("Records", []):
        try:
            _process_message(json.loads(record["body"]))
        except Exception:
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}


def dead_letter_handler(event, context):
    for record in event.get("Records", []):
        body = json.loads(record["body"])
        user_id = body["user_id"]
        task_id = body["task_id"]
        task = get_task(user_id, task_id)
        if task is None or task["status"] == "completed":
            continue
        events = task.get("events", [])
        events.append({
            "agent": "System",
            "state": "completed",
            "status": "The research job exhausted its retries. Check CloudWatch logs for details.",
        })
        update_task(
            user_id,
            task_id,
            {
                "status": "failed",
                "events": events,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
        )
