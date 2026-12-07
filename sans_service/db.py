"""Small SQLite persistence layer for discovered runs and reduction jobs."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any


def connect(database_path: Path) -> sqlite3.Connection:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(database_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def initialize(database_path: Path) -> None:
    with connect(database_path) as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY, filepath TEXT NOT NULL UNIQUE, instrument TEXT NOT NULL,
            run_number TEXT, title TEXT, file_size INTEGER NOT NULL, modified_at REAL NOT NULL,
            discovered_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            status TEXT NOT NULL DEFAULT 'discovered'
        );
        CREATE TABLE IF NOT EXISTS jobs (
            job_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
            status TEXT NOT NULL, output_dir TEXT NOT NULL, started_at TEXT, finished_at TEXT,
            error TEXT, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        );
        CREATE INDEX IF NOT EXISTS idx_runs_instrument ON runs(instrument);
        CREATE INDEX IF NOT EXISTS idx_jobs_run_created ON jobs(run_id, created_at DESC);
        """)


def row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


@contextmanager
def database(database_path: Path):
    conn = connect(database_path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
