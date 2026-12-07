"""FastAPI application: file discovery, run/job control, and reduced-data access."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse

from sans_service.config import get_settings
from sans_service.db import database, initialize
from sans_service.plotting import list_datasets, plot_dataset, safe_output_file
from sans_service.reduction import ReductionManager
from sans_service.watcher import Scanner

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
settings = get_settings()
scanner = Scanner(settings)
reducer = ReductionManager(settings)


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.output_dir.mkdir(parents=True, exist_ok=True)
    initialize(settings.database_path)
    worker = asyncio.create_task(reducer.serve())

    async def poll() -> None:
        while True:
            try:
                result = await asyncio.to_thread(scanner.scan)
                if result["registered"]:
                    logger.info("Registered %d stable SANS data file(s)", result["registered"])
            except Exception:
                logger.exception("Directory scan failed")
            await asyncio.sleep(max(1, settings.poll_interval_seconds))

    watcher = asyncio.create_task(poll())
    try:
        yield
    finally:
        watcher.cancel()
        worker.cancel()
        await asyncio.gather(watcher, worker, return_exceptions=True)


app = FastAPI(title="ISIS SANS Autoreduction Service", version="0.1.0",
              description="Local folder-based SANS run discovery, reduction orchestration, and reduced HDF5/NeXus data API.",
              lifespan=lifespan)


def _run_or_404(run_id: str) -> dict[str, Any]:
    with database(settings.database_path) as conn:
        row = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Run not found")
        run = dict(row)
        latest = conn.execute("SELECT * FROM jobs WHERE run_id=? ORDER BY created_at DESC LIMIT 1", (run_id,)).fetchone()
    run["latest_job"] = dict(latest) if latest else None
    return run


@app.get("/healthz", tags=["service"])
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready", tags=["service"])
def ready() -> dict[str, Any]:
    with database(settings.database_path) as conn:
        conn.execute("SELECT 1").fetchone()
    return {"status": "ready", "data_dir_exists": settings.data_dir.is_dir(),
            "reduction_configured": bool(settings.command_argv())}


@app.get("/runs", tags=["runs"])
def list_runs(instrument: str | None = None, status: str | None = None,
              limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)) -> dict[str, Any]:
    clauses, values = [], []
    if instrument:
        clauses.append("lower(instrument)=lower(?)")
        values.append(instrument)
    if status:
        clauses.append("status=?")
        values.append(status)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    with database(settings.database_path) as conn:
        total = conn.execute("SELECT COUNT(*) FROM runs" + where, values).fetchone()[0]
        rows = conn.execute("SELECT * FROM runs" + where + " ORDER BY modified_at DESC LIMIT ? OFFSET ?",
                            [*values, limit, offset]).fetchall()
    return {"total": total, "limit": limit, "offset": offset, "items": [dict(row) for row in rows]}


@app.get("/runs/{run_id}", tags=["runs"])
def get_run(run_id: str) -> dict[str, Any]:
    return _run_or_404(run_id)


@app.post("/runs/rescan", tags=["runs"])
async def rescan() -> dict[str, int]:
    return await asyncio.to_thread(scanner.scan)


@app.post("/runs/{run_id}/reduce", status_code=202, tags=["reductions"])
def reduce_run(run_id: str) -> dict[str, Any]:
    if not settings.command_argv():
        raise HTTPException(status_code=503, detail="REDUCTION_COMMAND is not configured")
    run = _run_or_404(run_id)
    with database(settings.database_path) as conn:
        active = conn.execute("SELECT job_id FROM jobs WHERE run_id=? AND status IN ('queued','running') LIMIT 1",
                              (run_id,)).fetchone()
        if active:
            raise HTTPException(status_code=409, detail="A reduction is already queued or running")
    return reducer.enqueue(run)


@app.get("/jobs/{job_id}", tags=["reductions"])
def get_job(job_id: str) -> dict[str, Any]:
    with database(settings.database_path) as conn:
        row = conn.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return dict(row)


@app.get("/runs/{run_id}/plots", tags=["plots"])
def plots(run_id: str) -> dict[str, Any]:
    _run_or_404(run_id)
    return {"items": list_datasets(settings, run_id)}


@app.get("/runs/{run_id}/plots/{dataset_path:path}", tags=["plots"])
def plot(run_id: str, dataset_path: str) -> dict[str, Any]:
    _run_or_404(run_id)
    return plot_dataset(settings, run_id, dataset_path)


@app.get("/runs/{run_id}/files/{file_name}", tags=["plots"])
def reduced_file(run_id: str, file_name: str) -> FileResponse:
    _run_or_404(run_id)
    path = safe_output_file(settings, run_id, file_name)
    return FileResponse(path, filename=Path(path).name)
