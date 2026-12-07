"""Polling scanner with a file-stability gate and best-effort NeXus metadata extraction."""

from __future__ import annotations

import hashlib
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sans_service.config import Settings
from sans_service.db import database

logger = logging.getLogger(__name__)
EXTENSIONS = {".nxs", ".h5", ".hdf5"}


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    return str(value).strip() or None


def _metadata(path: Path) -> dict[str, str | None]:
    result: dict[str, str | None] = {"instrument": None, "run_number": None, "title": None}
    try:
        import h5py
    except ImportError:
        return result
    try:
        with h5py.File(path, "r") as file:
            def visit(name: str, obj: Any) -> None:
                key = name.rsplit("/", 1)[-1].lower()
                if key not in {"name", "run_number", "run", "title"} or not hasattr(obj, "shape"):
                    return
                try:
                    value = _text(obj[()])
                except (OSError, ValueError, TypeError):
                    return
                if not value:
                    return
                if key == "name" and "instrument" in name.lower() and result["instrument"] is None:
                    result["instrument"] = value
                elif key in {"run", "run_number"} and result["run_number"] is None:
                    result["run_number"] = value
                elif key == "title" and result["title"] is None:
                    result["title"] = value
            file.visititems(visit)
    except (OSError, ValueError) as exc:
        logger.info("Could not read NeXus metadata from %s: %s", path, exc)
    return result


def _identity(path: Path) -> str:
    return hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:20]


class Scanner:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._observed: dict[str, tuple[int, int, float]] = {}

    def scan(self) -> dict[str, int]:
        root = self.settings.data_dir.expanduser().resolve()
        if not root.is_dir():
            return {"seen": 0, "registered": 0, "unstable": 0}
        now = time.monotonic()
        seen = registered = unstable = 0
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in EXTENSIONS:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            seen += 1
            key = str(path.resolve())
            signature = (stat.st_size, stat.st_mtime_ns)
            previous = self._observed.get(key)
            if previous is None or previous[:2] != signature:
                self._observed[key] = (signature[0], signature[1], now)
                unstable += 1
                continue
            if now - previous[2] < self.settings.file_stability_seconds:
                unstable += 1
                continue
            metadata = _metadata(path)
            fallback = path.stem
            instrument = (metadata["instrument"] or self._instrument_from_path(path, root) or "unknown").strip()
            run_number = metadata["run_number"] or self._run_from_filename(fallback)
            with database(self.settings.database_path) as conn:
                old = conn.execute("SELECT file_size, modified_at FROM runs WHERE filepath=?", (key,)).fetchone()
                if old and old["file_size"] == stat.st_size and old["modified_at"] == stat.st_mtime:
                    continue
                conn.execute("""
                    INSERT INTO runs(run_id, filepath, instrument, run_number, title, file_size, modified_at, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'discovered')
                    ON CONFLICT(filepath) DO UPDATE SET instrument=excluded.instrument,
                      run_number=excluded.run_number, title=excluded.title,
                      file_size=excluded.file_size, modified_at=excluded.modified_at
                """, (_identity(path), key, instrument, run_number, metadata["title"] or fallback,
                      stat.st_size, stat.st_mtime))
            registered += 1
        return {"seen": seen, "registered": registered, "unstable": unstable}

    @staticmethod
    def _instrument_from_path(path: Path, root: Path) -> str | None:
        try:
            relative = path.relative_to(root)
            return relative.parts[0] if len(relative.parts) > 1 else None
        except ValueError:
            return None

    @staticmethod
    def _run_from_filename(stem: str) -> str | None:
        digits = "".join(char for char in stem if char.isdigit())
        return digits or None
