import sqlite3
import os
from pathlib import Path


DB_path = Path(
    os.getenv(
        "AGENTFORGE_DB_PATH",
        Path(__file__).resolve().parents[2] / "app" / "agentforge.db",
    )
)

def get_connection():
    connection = sqlite3.connect(DB_path)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database():
    with get_connection() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                prompt TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                result TEXT
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(tasks)")}
        if "events" not in columns:
            connection.execute("ALTER TABLE tasks ADD COLUMN events TEXT NOT NULL DEFAULT '[]'")
        
