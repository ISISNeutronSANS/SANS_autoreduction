"""Safe HDF5/NeXus listing, plot data extraction, and output file resolution."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import HTTPException

from sans_service.config import Settings


def run_output_dir(settings: Settings, run_id: str) -> Path:
    root = settings.output_dir.resolve()
    target = (root / run_id).resolve()
    if root not in target.parents:
        raise HTTPException(status_code=400, detail="Invalid run id")
    if not target.is_dir():
        raise HTTPException(status_code=404, detail="No reduced output found for this run")
    return target


def safe_output_file(settings: Settings, run_id: str, file_name: str) -> Path:
    root = run_output_dir(settings, run_id)
    target = (root / file_name).resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Reduced file not found")
    return target


def _h5py():
    try:
        import h5py
    except ImportError as exc:
        raise HTTPException(status_code=501, detail="Install the nexus extra to browse HDF5/NeXus data") from exc
    return h5py


def list_datasets(settings: Settings, run_id: str) -> list[dict[str, Any]]:
    h5py = _h5py()
    root = run_output_dir(settings, run_id)
    output = []
    for path in sorted(root.iterdir()):
        if path.suffix.lower() not in {".nxs", ".h5", ".hdf5"}:
            continue
        try:
            with h5py.File(path, "r") as file:
                def visit(name: str, obj: Any) -> None:
                    if hasattr(obj, "shape") and getattr(obj, "size", 0) > 0:
                        output.append({"file": path.name, "path": name, "shape": list(obj.shape), "dtype": str(obj.dtype)})
                file.visititems(visit)
        except OSError:
            continue
    return output


def plot_dataset(settings: Settings, run_id: str, dataset_path: str) -> dict[str, Any]:
    import numpy as np
    h5py = _h5py()
    if ":" not in dataset_path:
        raise HTTPException(status_code=400, detail="Dataset path must be file-name:/absolute/hdf5/path")
    file_name, hdf_path = dataset_path.split(":", 1)
    path = safe_output_file(settings, run_id, file_name)
    try:
        with h5py.File(path, "r") as file:
            if hdf_path not in file or not isinstance(file[hdf_path], h5py.Dataset):
                raise HTTPException(status_code=404, detail="Dataset not found")
            data = np.asarray(file[hdf_path][()])
    except OSError as exc:
        raise HTTPException(status_code=422, detail=f"Unable to read HDF5 file: {exc}") from exc
    if data.ndim == 0:
        return {"file": file_name, "path": hdf_path, "shape": [], "value": data.item()}
    if data.ndim == 1:
        stride = max(1, (data.size + settings.hdf5_max_points - 1) // settings.hdf5_max_points)
        y = data[::stride]
        return {"file": file_name, "path": hdf_path, "shape": list(data.shape),
                "x": list(range(0, data.size, stride)), "y": y.tolist(), "downsampled": stride > 1}
    if data.ndim == 2:
        row_stride = max(1, (data.shape[0] + settings.hdf5_max_points - 1) // settings.hdf5_max_points)
        col_stride = max(1, (data.shape[1] + settings.hdf5_max_points - 1) // settings.hdf5_max_points)
        reduced = data[::row_stride, ::col_stride]
        return {"file": file_name, "path": hdf_path, "shape": list(data.shape), "z": reduced.tolist(),
                "downsampled": row_stride > 1 or col_stride > 1}
    raise HTTPException(status_code=422, detail="Only scalar, 1D, and 2D datasets can be returned as plot data")
