"""Extract BeStMeta `tracking_analysis` metadata from SLEAP `.slp` files (HDF5).

Only h5py + numpy are needed (no SLEAP install). Everything is read from:
  - `metadata` attr `json`  -> skeleton nodes, provenance (SLEAP-NN writes it here)
  - `provenance_json`       -> provenance (older/other writers)
  - `videos_json`           -> source video shape / fps
  - `tracks_json`           -> identity tracks
  - `frames`, `instances`, `points`, `pred_points` -> tracking statistics
"""
import json
import math

import h5py
import numpy as np


SOFTWARE_NAME = "sleap-nn"
LEGACY_SOFTWARE_NAME = "SLEAP"
DATA_FORMAT = "slp"

USER_INSTANCE, PREDICTED_INSTANCE = 0, 1


def _json(value):
    """Decode bytes/str/0-d arrays holding JSON; return {} when empty or invalid."""
    if isinstance(value, np.ndarray) and value.shape == ():
        value = value[()]
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        return json.loads(value)
    except ValueError:
        return {}


def _pct(part: int, total: int) -> float | None:
    return round(100.0 * part / total, 4) if total else None


def _read_provenance(f: h5py.File, meta: dict) -> dict:
    prov = dict(meta.get("provenance") or {})
    if "provenance_json" in f:
        prov.update(_json(f["provenance_json"][()]))
    return prov


def _read_videos(f: h5py.File) -> list[dict]:
    if "videos_json" not in f:
        return []
    out = []
    for raw in f["videos_json"][:]:
        v = _json(raw)
        backend = v.get("backend", {})
        out.append({"filename": v.get("filename") or backend.get("filename"),
                    "shape": backend.get("shape"), "fps": backend.get("fps")})
    return out


def _tracking_stats(f: h5py.File, total_frames: int | None) -> dict:
    """Per-frame statistics from the instance / point tables."""
    frames, inst = f["frames"][:], f["instances"][:]
    n_frames = total_frames or len(frames)
    if not len(inst):
        return {"frames_without_tracked_individual": _pct(n_frames, n_frames),
                "frames_without_tracked_bodypart": _pct(n_frames, n_frames),
                "n_individuals_tracked_per_arena": 0}

    # valid[i] = instance i has at least one finite, visible keypoint
    valid = np.zeros(len(inst), dtype=bool)
    for itype, table in ((USER_INSTANCE, "points"), (PREDICTED_INSTANCE, "pred_points")):
        sel = np.flatnonzero(inst["instance_type"] == itype)
        if not len(sel) or table not in f or not len(f[table]):
            continue
        pts = f[table][:]
        ok = np.isfinite(pts["x"]) & np.isfinite(pts["y"]) & pts["visible"].astype(bool)
        cum = np.concatenate([[0], np.cumsum(ok)])
        start, end = inst["point_id_start"][sel], inst["point_id_end"][sel]
        valid[sel] = (cum[end] - cum[start]) > 0

    per_frame = np.bincount(inst["frame_id"].astype(np.int64), minlength=len(frames))
    frames_with_individual = int((per_frame > 0).sum())
    frames_with_bodypart = int((np.bincount(inst["frame_id"][valid].astype(np.int64),
                                            minlength=len(frames)) > 0).sum())
    return {
        "frames_without_tracked_individual": _pct(max(n_frames - frames_with_individual, 0), n_frames),
        "frames_without_tracked_bodypart": _pct(max(n_frames - frames_with_bodypart, 0), n_frames),
        "n_individuals_tracked_per_arena": int(per_frame.max()),
    }


def extract(path: str, device_type: str | None = None) -> tuple[dict, dict, dict]:
    """Return (tracking_analysis, source_info, errors).

    `source_info` is extra context (video, frame counts) that is NOT part of the schema.
    `errors` maps a section name to the exception that prevented reading it.
    """
    ta: dict = {}
    info: dict = {}
    errors: dict = {}

    with h5py.File(path, "r") as f:
        meta = _json(f["metadata"].attrs.get("json", "")) if "metadata" in f else {}
        prov = _read_provenance(f, meta)
        videos = _read_videos(f)

        # --- software / provenance -------------------------------------------------
        try:
            if prov.get("sleap_nn_version"):
                name, version = SOFTWARE_NAME, prov["sleap_nn_version"]
            else:
                name, version = LEGACY_SOFTWARE_NAME, prov.get("sleap_version")
            cfg = prov.get("inference_config") or {}
            models = prov.get("model_paths") or []
            threshold = next((cfg[k] for k in ("peak_threshold", "keypoint_threshold") if k in cfg), None)
            system = prov.get("system_info") or {}
            settings = {k: v for k, v in {
                "inference_config": cfg or None,
                "model_type": prov.get("model_type"),
                "model": [str(m).replace("\\", "/").rstrip("/").split("/")[-1] for m in models] or None,
                "device": prov.get("device"),
            }.items() if v is not None}
            notes = {k: v for k, v in {
                "model_paths": models or None,
                "source_file": prov.get("source_file"),
                "sleap_io_version": prov.get("sleap_io_version"),
                "inference_start": prov.get("inference_start_timestamp"),
                "inference_end": prov.get("inference_end_timestamp"),
                "inference_runtime_seconds": prov.get("inference_runtime_seconds"),
                "slp_format_id": float(f["metadata"].attrs["format_id"]) if "metadata" in f
                                 and "format_id" in f["metadata"].attrs else None,
            }.items() if v is not None}
            ta.update({
                "tracking_software_name": name,
                "tracking_software_version": version,
                "tracking_software_type": "standard",
                "tracking_algorithm": [prov["model_type"]] if prov.get("model_type") else None,
                "tracking_data_format": [DATA_FORMAT],
                "tracking_confidence_threshold": threshold,
                "tracking_software_settings": json.dumps(settings, sort_keys=True) if settings else None,
                "compute_hardware": system.get("gpus") or None,
                "tracking_notes": json.dumps(notes, sort_keys=True) if notes else None,
            })
        except Exception as e:
            errors["provenance"] = f"{type(e).__name__}: {e}"

        # --- skeleton ----------------------------------------------------------------
        try:
            nodes = meta.get("nodes") or []
            if nodes:
                ta["n_bodyparts_tracked"] = len(nodes)
                info["bodyparts"] = [n.get("name") for n in nodes]
        except Exception as e:
            errors["skeleton"] = f"{type(e).__name__}: {e}"

        # --- statistics --------------------------------------------------------------
        try:
            shapes = [v["shape"] for v in videos if v.get("shape")]
            total = sum(s[0] for s in shapes) if shapes and len(shapes) == len(videos) else None
            stats = _tracking_stats(f, total)
            ta.update(stats)
            n_user = int((f["instances"]["instance_type"] == USER_INSTANCE).sum()) if "instances" in f else 0
            # Only a *positive* signal is recorded: user-labelled instances mean hand annotation.
            ta["tracking_manual_correction"] = n_user > 0
            info.update({"n_frames_in_video": total, "n_frames_with_instances": len(f["frames"]),
                         "n_instances": len(f["instances"]), "n_user_instances": n_user,
                         "n_tracks": len(f["tracks_json"]) if "tracks_json" in f else 0})
        except Exception as e:
            errors["statistics"] = f"{type(e).__name__}: {e}"

        info["videos"] = videos

    if device_type:
        ta["device_type"] = device_type
    return {k: v for k, v in ta.items() if v is not None and not (isinstance(v, float) and math.isnan(v))}, info, errors
