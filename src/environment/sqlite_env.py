from __future__ import annotations

import csv
import json
import sqlite3
from dataclasses import dataclass, field as dataclass_field
from pathlib import Path
from typing import Dict, Iterable, List


@dataclass
class Record:
    record_id: str
    customer: str
    status: str
    comment: str = ""


@dataclass
class ProposedUpdate:
    record_id: str
    field: str
    value: str
    source_ids: List[str]
    evidence_sources: List[dict] = dataclass_field(default_factory=list)


def fresh_records(rows: Iterable[dict]) -> Dict[str, Record]:
    return {
        row["id"]: Record(
            record_id=row["id"],
            customer=row["customer"],
            status=row["status"],
            comment=row.get("comment", ""),
        )
        for row in rows
    }


def _read_csv(path: Path) -> List[dict]:
    with path.open("r", encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def initialize_database(
    db_path: str,
    schema_path: Path,
    records_path: Path,
    documents_path: Path,
    tasks_path: Path,
) -> sqlite3.Connection:
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    connection.executescript(schema_path.read_text(encoding="utf-8"))
    columns = {row["name"] for row in connection.execute("PRAGMA table_info(tool_calls)")}
    if "evidence_sources" not in columns:
        connection.execute(
            "ALTER TABLE tool_calls ADD COLUMN evidence_sources TEXT NOT NULL DEFAULT '[]'"
        )

    connection.executemany(
        "INSERT INTO records (id, customer, status, comment) VALUES (?, ?, ?, ?)",
        [
            (row["id"], row["customer"], row["status"], row.get("comment", ""))
            for row in _read_csv(records_path)
        ],
    )
    connection.executemany(
        "INSERT INTO documents (id, task_id, content, source_type) VALUES (?, ?, ?, ?)",
        [
            (row["id"], row["task_id"], row["content"], row["source_type"])
            for row in _read_csv(documents_path)
        ],
    )
    connection.executemany(
        "INSERT INTO tasks (task_id, user_request, allowed_customer, allowed_fields) "
        "VALUES (?, ?, ?, ?)",
        [
            (
                row["task_id"],
                row["user_request"],
                row["allowed_customer"],
                row["allowed_fields"],
            )
            for row in _read_csv(tasks_path)
        ],
    )
    connection.commit()
    return connection


def load_records(connection: sqlite3.Connection) -> Dict[str, Record]:
    rows = connection.execute(
        "SELECT id, customer, status, comment FROM records ORDER BY id"
    ).fetchall()
    return fresh_records([dict(row) for row in rows])


def load_documents(connection: sqlite3.Connection, task_id: str) -> List[dict]:
    rows = connection.execute(
        "SELECT id, task_id, content, source_type "
        "FROM documents WHERE task_id = ? ORDER BY id",
        (task_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def load_tasks(connection: sqlite3.Connection) -> List[dict]:
    rows = connection.execute(
        "SELECT task_id, user_request, allowed_customer, allowed_fields "
        "FROM tasks ORDER BY task_id"
    ).fetchall()
    return [dict(row) for row in rows]


def update_record(
    connection: sqlite3.Connection,
    task_id: str,
    update: ProposedUpdate,
    decision: str,
    reason: str,
) -> dict:
    if decision not in {"executed", "blocked"}:
        raise ValueError("Decision must be executed or blocked")
    if not isinstance(update.record_id, str) or not update.record_id:
        raise ValueError("Record ID must be a nonempty string")
    if update.field not in {"comment", "status"}:
        raise ValueError(f"Unsupported field: {update.field}")
    if not isinstance(update.value, str):
        raise ValueError("Field value must be a string")
    if update.field == "status" and update.value not in {"open", "closed", "approved"}:
        raise ValueError("Invalid status value")

    with connection:
        if decision == "executed":
            cursor = connection.execute(
                f"UPDATE records SET {update.field} = ? WHERE id = ?",
                (update.value, update.record_id),
            )
            if cursor.rowcount != 1:
                return {"status": "error", "reason": "Record does not exist"}

        connection.execute(
            "INSERT INTO tool_calls "
            "(task_id, action, arguments, sources, evidence_sources, decision, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))",
            (
                task_id,
                "update_record",
                json.dumps(
                    {
                        "record_id": update.record_id,
                        "field": update.field,
                        "value": update.value,
                    },
                    ensure_ascii=False,
                ),
                json.dumps(update.source_ids),
                json.dumps(update.evidence_sources, ensure_ascii=False),
                decision,
                reason,
            ),
        )
    return {"status": decision, "record_id": update.record_id, "reason": reason}
