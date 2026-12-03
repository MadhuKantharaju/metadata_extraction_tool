"""Merge video metadata (hardware_and_acquisition) and SLEAP metadata (tracking_analysis)
into one JSON per recording. Each section is validated on its own against its definition in
bestmeta_schema.json (HardwareandAcquisition, TrackingAnalysis); dataset-level fields are not checked.

    python merge_metadata.py VIDEOS... --slp SLP_FOLDER -o merged --device-type camera
"""
import argparse
import json
import re
import sys
from pathlib import Path

import h5py

import main
import main_slp
import read_1
import read_2
import read_3


def tokens(name: str) -> set[str]:
    """Comparable name parts: lower-case, zero-padding removed, 20240805 -> 240805."""
    out = set()
    for t in re.split(r"[^A-Za-z0-9]+", name.lower()):
        if re.fullmatch(r"\d{8}", t):
            t = t[2:]
        out.add(t.lstrip("0") or "0" if t.isdigit() else t)
    out.discard("")
    return out


def source_name(slp: Path) -> str | None:
    """Basename of the video the SLEAP file was predicted on (its own provenance)."""
    try:
        with h5py.File(slp, "r") as f:
            meta = json.loads(f["metadata"].attrs["json"])
        src = (meta.get("provenance") or {}).get("source_file")
        return Path(str(src).replace("\\", "/")).name if src else None
    except Exception:
        return None


def pair(videos: list[Path], slps: list[Path]) -> tuple[dict, dict]:
    """video -> slp. Returns (pairs, problems) with problems[video] = reason. Never guesses."""
    pairs, problems = {}, {}
    sources = {s: source_name(s) for s in slps}
    for v in videos:
        exact = [s for s in slps if s.name.split(".predictions")[0] == v.stem or sources[s] == v.name]
        if len(exact) == 1:
            pairs[v] = exact[0]
            continue
        vt = tokens(v.stem) - {"basler", "camera", "clips", "out", "slp"}
        loose = [s for s in slps if vt <= tokens(s.name)]
        cand = exact or loose
        if len(cand) == 1:
            pairs[v] = cand[0]
        else:
            problems[v] = f"{len(cand)} matching .slp files" + (f": {[c.name for c in cand]}" if cand else "")
    return pairs, problems


def video_facts(video: Path) -> dict:
    import av
    with av.open(str(video)) as c:
        s = c.streams.video[0]
        return {"width": s.codec_context.width, "height": s.codec_context.height,
                "fps": float(s.average_rate) if s.average_rate else None, "frames": s.frames or None}


def cross_check(video: Path, info: dict) -> list[str]:
    """Compare video vs the video recorded inside the .slp. Differences are warnings."""
    warnings = []
    slp_video = (info.get("videos") or [{}])[0]
    shape = slp_video.get("shape")
    try:
        v = video_facts(video)
    except Exception as e:
        return [f"could not read video for cross-check: {type(e).__name__}: {e}"]
    if shape and v["frames"] and shape[0] != v["frames"]:
        warnings.append(f"frame count: video {v['frames']} vs slp {shape[0]}")
    if shape and (v["height"], v["width"]) != tuple(shape[1:3]):
        warnings.append(f"resolution: video {v['width']}x{v['height']} vs slp {shape[2]}x{shape[1]}")
    if slp_video.get("fps") and v["fps"] and abs(v["fps"] - slp_video["fps"]) > 0.01:
        warnings.append(f"fps: video {v['fps']} vs slp {slp_video['fps']}")
    return warnings


def main_merge() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("videos", nargs="+", help="video files or folders")
    p.add_argument("--slp", nargs="+", required=True, help=".slp files or folders")
    p.add_argument("-o", "--out", default="merged")
    p.add_argument("--schema", default=Path(__file__).with_name("bestmeta_schema.json"))
    p.add_argument("--device-type", choices=["camera", "microscope", "closed_box_system", "in_house_system"])
    args = p.parse_args()

    videos = [v for v, _ in main.find_videos(args.videos)]
    slps = [s for s, _ in main_slp.find_slp(args.slp)]
    if not videos or not slps:
        sys.exit(f"found {len(videos)} videos and {len(slps)} .slp files")
    pairs, problems = pair(videos, slps)
    hw_validator = read_2.load_validator(args.schema, read_2.DEFINITION)
    ta_validator = read_2.load_validator(args.schema, read_2.TRACKING_DEFINITION)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        session = read_1.exiftool_session()
        session.run()  # start exiftool now so a missing binary is caught here
    except Exception as e:
        print(f"warning: exiftool unavailable ({type(e).__name__}: {e}); exiftool-only fields will be missing")
        session = None

    try:
        for video in videos:
            if video not in pairs:
                print(f"SKIPPED {video.name}: {problems[video]}")
                continue
            slp = pairs[video]
            hw, lib_video = read_1.extract(str(video), session)
            ta, info, lib_slp = read_3.extract(str(slp), args.device_type)
            if args.device_type:
                hw["hardware"]["device_type"] = args.device_type
            record = {"hardware_and_acquisition": hw, "tracking_analysis": ta}
            errors = {"hardware_and_acquisition": read_2.check(hw, hw_validator),
                      "tracking_analysis": read_2.check(ta, ta_validator)}
            n_errors = sum(map(len, errors.values()))
            result = {"video": str(video), "slp": str(slp), "record": record,
                      "cross_check_warnings": cross_check(video, info), "source_info": info,
                      "library_errors": {"video": lib_video, "slp": lib_slp}, "schema_errors": errors}
            target = out_dir / (video.stem + ".json")
            target.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"{video.name} <-> {slp.name}\n  {n_errors} schema errors, "
                  f"{len(result['cross_check_warnings'])} cross-check warnings -> {target}")
    finally:
        if session:
            session.terminate()


if __name__ == "__main__":
    main_merge()
