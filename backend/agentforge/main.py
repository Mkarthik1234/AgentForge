import json
import logging
import os
from uuid import uuid4
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from pydantic import Field, ConfigDict, BaseModel
from typing import Literal
from .database import initialize_database, get_connection
from datetime import datetime, timezone
from .graph import stream_research

app = FastAPI(title="AgentForge API")
logger = logging.getLogger(__name__)
AWS_MODE = os.getenv("AGENTFORGE_STORAGE_BACKEND", "sqlite").lower() == "aws"

@app.on_event("startup")
def startup():
    if not AWS_MODE:
        initialize_database()


def _user_id(request: Request) -> str:
    if not AWS_MODE:
        return "local-user"

    event = request.scope.get("aws.event", {})
    claims = event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})
    user_id = claims.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user_id

class TaskRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    prompt: str = Field(min_length=1, max_length=4000)

class Task(BaseModel):
    id: str
    prompt: str
    status: Literal["queued", "processing", "completed", "failed"]
    created_at: datetime
    result: str | None = None
    events: list[dict[str, str]] = Field(default_factory=list)
    
class DocumentRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1)
    content: str = Field(min_length=1, max_length=1_000_000)
    

@app.get("/health")
def health_check():
    return { "status": "ok"}
 
    
@app.post("/tasks", response_model=Task)
def start_task(
    request: TaskRequest,
    background_tasks: BackgroundTasks,
    api_request: Request,
) -> Task:
    user_id = _user_id(api_request)
    task = Task(
        id=str(uuid4()),
        prompt=request.prompt,
        status="queued",
        created_at=datetime.now(timezone.utc),
    )

    if AWS_MODE:
        from .aws_clients import sqs, task_queue_url
        from .aws_storage import create_task, update_task

        create_task(user_id, task.model_dump(mode="json"))
        try:
            sqs.send_message(
                QueueUrl=task_queue_url,
                MessageBody=json.dumps({"user_id": user_id, "task_id": task.id, "prompt": task.prompt}),
            )
        except Exception as error:
            logger.exception("Could not queue research task %s", task.id)
            update_task(user_id, task.id, {"status": "failed"})
            raise HTTPException(status_code=503, detail="Could not queue the research task") from error
        return task

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO tasks (id, prompt, status, created_at, result)
            VALUES (?, ?, ?, ?, ?)
            """,
            (task.id, task.prompt, task.status, task.created_at.isoformat(), None),
        )

    background_tasks.add_task(_execute_task, task.id, task.prompt)
    return task


def _execute_task(task_id: str, prompt: str) -> None:
    with get_connection() as connection:
        connection.execute("UPDATE tasks SET status = ? WHERE id = ?", ("processing", task_id))
    events: list[dict[str, str]] = []
    try:
        for update in stream_research(prompt):
            if update["type"] == "agent":
                event = {key: update[key] for key in ("agent", "state", "status")}
                index = next((i for i, existing in enumerate(events) if existing["agent"] == event["agent"]), None)
                if index is None:
                    events.append(event)
                else:
                    events[index] = event
                with get_connection() as connection:
                    connection.execute("UPDATE tasks SET events = ? WHERE id = ?", (json.dumps(events), task_id))
            elif update["type"] == "done":
                with get_connection() as connection:
                    connection.execute(
                        "UPDATE tasks SET status = ?, result = ?, events = ? WHERE id = ?",
                        ("completed", update["answer"], json.dumps(events), task_id),
                    )
    except Exception:
        logger.exception("Research workflow failed for task %s", task_id)
        with get_connection() as connection:
            connection.execute("UPDATE tasks SET status = ? WHERE id = ?", ("failed", task_id))
    


@app.get("/tasks", response_model=list[Task])
def list_tasks(request: Request) -> list[Task]:
    if AWS_MODE:
        from .aws_storage import list_tasks as list_aws_tasks

        return [Task(**task) for task in list_aws_tasks(_user_id(request))]

    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM tasks"
        ).fetchall()

    return [_task_from_row(row) for row in rows]


@app.get("/tasks/{task_id}", response_model=Task)
def get_task(task_id: str, request: Request) -> Task:
    if AWS_MODE:
        from .aws_storage import get_task as get_aws_task

        task = get_aws_task(_user_id(request), task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        return Task(**task)

    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()

    if row is None:
        raise HTTPException(status_code=404, detail="Task not found")

    return _task_from_row(row)


def _task_from_row(row) -> Task:
    task = dict(row)
    task["events"] = json.loads(task.get("events") or "[]")
    return Task(**task)


@app.post("/documents")
def add_document(request: DocumentRequest, api_request: Request):
    """Add plain text to the signed-in user's knowledge base."""
    if AWS_MODE:
        from .tools import store_document

        user_id = _user_id(api_request)
        document_id = store_document(user_id, request.name, request.content)
        return {"id": document_id, "name": request.name, "status": "indexed"}

    with get_connection() as connection:
        cursor = connection.execute(
            "INSERT INTO documents (name, content, created_at) VALUES (?, ?, ?)",
            (request.name, request.content, datetime.now(timezone.utc).isoformat()),
        )
    return {"id": cursor.lastrowid, "name": request.name, "status": "indexed"}
