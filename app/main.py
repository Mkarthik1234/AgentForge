import json
import logging
from uuid import uuid4
from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import Field, ConfigDict, BaseModel
from typing import Literal
from .database import initialize_database, get_connection
from datetime import datetime, timezone
from .graph import stream_research

app = FastAPI(title="AgentForge API")
logger = logging.getLogger(__name__)

@app.on_event("startup")
def startup():
    initialize_database()

class TaskRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    prompt: str = Field(min_length=1)

class Task(BaseModel):
    id: str
    prompt: str
    status: Literal["queued", "processing", "completed", "failed"]
    created_at: datetime
    result: str | None = None
    events: list[dict[str, str]] = Field(default_factory=list)
    
class StatusUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    status: Literal["queued", "processing", "completed"]


class DocumentRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1)
    content: str = Field(min_length=1)
    

@app.get("/health")
def health_check():
    return { "status": "ok"}
 
    
@app.post("/tasks", response_model=Task)
def start_task(request: TaskRequest, background_tasks: BackgroundTasks) -> Task:
    task = Task(
        id=str(uuid4()),
        prompt=request.prompt,
        status="queued",
        created_at=datetime.now(timezone.utc),
    )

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
def list_tasks() -> list[Task]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM tasks"
        ).fetchall()

    return [_task_from_row(row) for row in rows]


@app.get("/tasks/{task_id}", response_model=Task)
def get_task(task_id: str) -> Task:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()

    if row is None:
        raise HTTPException(status_code=404, detail="Task not found")

    return _task_from_row(row)


@app.patch("/tasks/{task_id}", response_model=Task)
def update_status(
    task_id: str,
    request: StatusUpdateRequest
) -> Task:
    with get_connection() as connection:
        cursor = connection.execute(
            "UPDATE tasks SET status = ? WHERE id = ?",
            (request.status, task_id),
        )

        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Task not found")

        row = connection.execute(
            "SELECT * FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()

    return _task_from_row(row)


def _task_from_row(row) -> Task:
    task = dict(row)
    task["events"] = json.loads(task.get("events") or "[]")
    return Task(**task)


@app.post("/documents")
def add_document(request: DocumentRequest):
    """Add plain text to the local knowledge base used by the document agent."""
    with get_connection() as connection:
        cursor = connection.execute(
            "INSERT INTO documents (name, content, created_at) VALUES (?, ?, ?)",
            (request.name, request.content, datetime.now(timezone.utc).isoformat()),
        )
    return {"id": cursor.lastrowid, "name": request.name, "status": "indexed"}
