# ISIS SANS Autoreduction Service

## What this project does

This application is a **local service for keeping track of SANS data and reduction products**. It watches a folder that another process updates, waits for files changing, records basic run information in a small SQLite database, and provides an HTTP API for listing runs, requesting reductions, checking jobs, and retrieving plot-ready arrays from reduced files.

It is useful as a local integration layer between a data-delivery process, a SANS reduction program, and a plotting or analysis client. The API's interactive documentation is served at `/docs`.

The repository does **not** contain an ISIS SANS reduction procedure and does **not** import or call, e.g. Mantid itself. A run is not reduced just because the watcher finds it. To perform, e.g. a reduction, you must supply a local `REDUCTION_COMMAND` that invokes a reduction wrapper you have validated for your instrument, Mantid version, user files, and experimental configuration. The service passes the input path and output directory to that program and tracks its exit status.

## Data flow

1. An upstream process writes raw `.nxs`, `.h5`, or `.hdf5` files beneath `DATA_DIR`.
2. The service scans the directory at `POLL_INTERVAL_SECONDS` intervals. It waits until the file's size has stayed unchanged for `FILE_STABILITY_SECONDS` before registering it. This helps avoid processing a file while it is still being copied; it is not proof that the upstream writer has finished correctly.
3. The service records the file path, a stable run ID, instrument/run/title metadata, size, and timestamps in SQLite. Metadata are read from NeXus when `h5py` is installed; otherwise instrument and run number are guessed from the folder/file name.
4. A user requests an operation (e.g. reduction) through the API. The service starts the configured command with the input file and a per-run output directory. It records queued/running/succeeded/failed state and captures the end of error output on failure.
5. The reduction wrapper writes reduced HDF5/NeXus files under `OUTPUT_DIR/<run_id>/`. The API can list their datasets, return plot-ready JSON for scalar/1D/2D datasets, or serve a reduced file.

The watcher does **not** infer SANS sample/transmission/direct/can relationships, decide which runs should be reduced, or launch reductions automatically. Those instrument-specific and operational decisions belong in a reduction wrapper.

## Requirements and installation

- Python 3.11 or newer.
- Access to a local folder containing data. The service itself does not mount facility storage or obtain archive credentials.
- `h5py` and `numpy` for reading NeXus metadata and serving plot data. Install the `nexus` extra below.
- For actual reduction, a working Mantid/Sasview installation and a site-appropriate wrapper command. 

From the repository root on Linux/macOS:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e '.[nexus]'
cp .env.example .env


Edit `.env` to point `DATA_DIR` at the directory maintained by your upstream service. Set a separate `OUTPUT_DIR` for reduction products, then start the app:

```bash
set -a; source .env; set +a
uvicorn sans_service.api:app --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) for interactive OpenAPI documentation. The watcher polls the data tree, waits for files to remain unchanged for `FILE_STABILITY_SECONDS`, then registers them. The initial scan may take one polling interval plus the stability interval.

### Configure a reduction runner

`REDUCTION_COMMAND` is a JSON array, not a shell command. Use `{input}`, `{output_dir}`, `{run_id}`, and `{instrument}` placeholders. For example, point it at a site-owned wrapper that starts Mantid with the correct SANS reduction script and facility configuration:

```dotenv
REDUCTION_COMMAND=["/opt/isis/bin/reduce-one-run", "--input", "{input}", "--output", "{output_dir}", "--instrument", "{instrument}"]
```

The output directory is created as `<OUTPUT_DIR>/<run_id>/`. The wrapper should write plot-ready reduced NeXus/HDF5 files there and return a non-zero exit status on failure. If no command is configured, `POST /runs/{run_id}/reduce` returns `503` rather than claiming a reduction was performed.

## Configuration

| Variable | Default | Description |
| --- | --- | --- |
| `DATA_DIR` | `./data` | Root of the upstream-managed raw data tree |
| `OUTPUT_DIR` | `./reduced` | Service-owned reduction output tree |
| `DATABASE_PATH` | `./state/sans-service.sqlite3` | SQLite state database |
| `POLL_INTERVAL_SECONDS` | `10` | Folder polling interval |
| `FILE_STABILITY_SECONDS` | `20` | Required time without size/mtime changes |
| `REDUCTION_COMMAND` | unset | JSON argv list for the external reduction wrapper |
| `REDUCTION_TIMEOUT_SECONDS` | `7200` | Maximum runtime per reduction |
| `HDF5_MAX_POINTS` | `20000` | Maximum points returned per plotted dataset |

Only files with `.nxs`, `.h5`, or `.hdf5` extensions are considered. `h5py` is optional at install time; when available, the service extracts common run metadata from NeXus datasets. Otherwise it registers a run from its filename and relative path.

## API overview

- `GET /healthz` — liveness and configuration status.
- `GET /ready` — readiness, including directory and database checks.
- `GET /runs` — paginated registered runs; filter with `instrument` and `status`.
- `GET /runs/{run_id}` — run metadata and latest reduction status.
- `POST /runs/rescan` — request an immediate scan (new/changed files still need to pass the stability check).
- `POST /runs/{run_id}/reduce` — enqueue a reduction; returns `409` if one is already queued/running.
- `GET /jobs/{job_id}` — inspect a reduction job and any failure message.
- `GET /runs/{run_id}/plots` — list datasets in the run's reduced HDF5/NeXus outputs.
- `GET /runs/{run_id}/plots/{dataset_path}` — return one-dimensional plot-ready `x`/`y` arrays as JSON. For 2-D datasets, the response contains the matrix and axis labels; clients can render it with their plotting library.
- `GET /runs/{run_id}/files/{file_name}` — download a reduced file from that run's output directory.

Run IDs are stable opaque identifiers derived from the canonical file path. Plot and download routes only serve files beneath the configured output directory. This is a local service without user authentication; bind it to localhost or put it behind an appropriately secured network boundary.

## Development

```bash
pip install -e '.[dev,nexus]'
pytest
```

SQLite state is stored separately from source data. Do not configure `OUTPUT_DIR` inside `DATA_DIR`, to avoid re-ingesting reduction outputs. The scanner is designed for regular folder updates, not as a substitute for facility archive/catalogue services.
