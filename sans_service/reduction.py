"""Async reduction queue backed by a configurable, shell-free external runner."""

from __future__ import annotations

import asyncio
import logging
import shlex
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sans_service.config import Settings
from sans_service.db import database

logger = logging.getLogger(__name__)


class ReductionManager:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.queue: asyncio.Queue[tuple[str, dict]] = asyncio.Queue()

    def enqueue(self, run: dict) -> dict:
        job_id = str(uuid.uuid4())
        output_dir = (self.settings.output_dir / run["run_id"]).resolve()
        self.settings.output_dir.resolve()
        with database(self.settings.database_path) as conn:
            conn.execute("INSERT INTO jobs(job_id, run_id, status, output_dir) VALUES (?, ?, 'queued', ?)",
                         (job_id, run["run_id"], str(output_dir)))
            conn.execute("UPDATE runs SET status='queued' WHERE run_id=?", (run["run_id"],))
        self.queue.put_nowait((job_id, run))
        return {"job_id": job_id, "run_id": run["run_id"], "status": "queued", "output_dir": str(output_dir)}

    async def serve(self) -> None:
        while True:
            job_id, run = await self.queue.get()
            try:
                await self._execute(job_id, run)
            except Exception:
                logger.exception("Unexpected reduction worker failure for job %s", job_id)
            finally:
                self.queue.task_done()

    async def _execute(self, job_id: str, run: dict) -> None:
        argv = self.settings.command_argv()
        if not argv:
            await self._finish(job_id, run["run_id"], "failed", "REDUCTION_COMMAND is not configured")
            return
        out_dir = (self.settings.output_dir / run["run_id"]).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        values = {"input": run["filepath"], "output_dir": str(out_dir),
                  "run_id": run["run_id"], "instrument": run["instrument"]}
        try:
            command = [arg.format_map(values) for arg in argv]
        except (KeyError, ValueError) as exc:
            await self._finish(job_id, run["run_id"], "failed", f"Invalid runner placeholder: {exc}")
            return
        with database(self.settings.database_path) as conn:
            conn.execute("UPDATE jobs SET status='running', started_at=? WHERE job_id=?",
                         (datetime.now(timezone.utc).isoformat(), job_id))
            conn.execute("UPDATE runs SET status='running' WHERE run_id=?", (run["run_id"],))
        try:
            process = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.PIPE,
                                                           stderr=asyncio.subprocess.STDOUT)
            output, _ = await asyncio.wait_for(process.communicate(), timeout=self.settings.reduction_timeout_seconds)
            if process.returncode:
                detail = output.decode(errors="replace")[-4000:]
                await self._finish(job_id, run["run_id"], "failed",
                                   f"Runner exited with status {process.returncode}: {detail}")
            else:
                await self._finish(job_id, run["run_id"], "succeeded", None)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            await self._finish(job_id, run["run_id"], "failed", "Reduction timed out")
        except OSError as exc:
            await self._finish(job_id, run["run_id"], "failed", f"Could not start reduction runner: {exc}")

    async def _finish(self, job_id: str, run_id: str, status: str, error: str | None) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with database(self.settings.database_path) as conn:
            conn.execute("UPDATE jobs SET status=?, finished_at=?, error=? WHERE job_id=?",
                         (status, now, error, job_id))
            conn.execute("UPDATE runs SET status=? WHERE run_id=?", (status, run_id))
