from datetime import datetime, timedelta, timezone
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from .aws_clients import task_table


def _to_api_task(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["task_id"],
        "prompt": item["prompt"],
        "status": item["status"],
        "created_at": item["created_at"],
        "result": item.get("result"),
        "events": item.get("events", []),
    }


def create_task(user_id: str, task: dict[str, Any]) -> None:
    created_at = task["created_at"]
    if hasattr(created_at, "isoformat"):
        created_at = created_at.isoformat()

    task_table.put_item(
        Item={
            "user_id": user_id,
            "task_id": task["id"],
            "prompt": task["prompt"],
            "status": task["status"],
            "created_at": created_at,
            "result": task.get("result"),
            "events": task.get("events", []),
        },
        ConditionExpression="attribute_not_exists(user_id) AND attribute_not_exists(task_id)",
    )


def get_task(user_id: str, task_id: str) -> dict[str, Any] | None:
    response = task_table.get_item(
        Key={"user_id": user_id, "task_id": task_id}, ConsistentRead=True
    )
    item = response.get("Item")
    return _to_api_task(item) if item else None


def list_tasks(user_id: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    query: dict[str, Any] = {"KeyConditionExpression": Key("user_id").eq(user_id)}

    while True:
        response = task_table.query(**query)
        items.extend(response.get("Items", []))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            break
        query["ExclusiveStartKey"] = last_key

    items.sort(key=lambda item: item["created_at"], reverse=True)
    return [_to_api_task(item) for item in items]


def update_task(user_id: str, task_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
    allowed_fields = {"status", "result", "events", "updated_at"}
    if not updates or not set(updates).issubset(allowed_fields):
        raise ValueError("Only status, result, events, and updated_at can be updated.")

    names = {f"#{name}": name for name in updates}
    values = {f":{name}": value for name, value in updates.items()}
    assignments = ", ".join(f"#{name} = :{name}" for name in updates)

    try:
        response = task_table.update_item(
            Key={"user_id": user_id, "task_id": task_id},
            UpdateExpression=f"SET {assignments}",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
            ConditionExpression="attribute_exists(user_id) AND attribute_exists(task_id)",
            ReturnValues="ALL_NEW",
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return None
        raise

    return _to_api_task(response["Attributes"])


def claim_task(user_id: str, task_id: str) -> bool:
    now = datetime.now(timezone.utc)
    stale_before = (now - timedelta(minutes=20)).isoformat()

    try:
        task_table.update_item(
            Key={"user_id": user_id, "task_id": task_id},
            UpdateExpression="SET #status = :processing, #updated_at = :now ADD #attempts :one",
            ExpressionAttributeNames={
                "#status": "status",
                "#updated_at": "updated_at",
                "#attempts": "attempts",
            },
            ExpressionAttributeValues={
                ":processing": "processing",
                ":queued": "queued",
                ":now": now.isoformat(),
                ":stale_before": stale_before,
                ":one": 1,
            },
            ConditionExpression=(
                "attribute_exists(user_id) AND attribute_exists(task_id) AND "
                "(#status = :queued OR (#status = :processing AND "
                "(attribute_not_exists(#updated_at) OR #updated_at < :stale_before)))"
            ),
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True
