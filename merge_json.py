"""Merge extractor JSONs into one record per recording: each input JSON just has top-level sections such as
`hardware_and_acquisition` and/or `tracking_analysis` (what main.py and main_slp.py write).

    python merge_json.py json1 json2 -o merged or
    python merge_json.py json1 json2 -o merged [--device-type camera]

Each section is validated on its own against its definition in bestmeta_schema.json.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import read_2

SECTIONS = {"hardware_and_acquisition": read_2.DEFINITION, "tracking_analysis": read_2.TRACKING_DEFINITION}
STRIP = re.compile(r"(\.json|\.predictions|\.slp|\.h5|\.csv|\.pickle|\.mp4|\.avi|\.mov)+$", re.I)


def tokens(name: str) -> set[str]:
    out = set()
    for t in re.split(r"[^A-Za-z0-9]+", STRIP.sub("", name).lower()):
        if re.fullmatch(r"\d{8}", t):
            t = t[2:]
        out.add(t.lstrip("0") or "0" if t.isdigit() else t)
    out.discard("")
    return out


def same_recording(a: str, b: str) -> bool:
    """Token subset (reordered / zero-padded names) or one name is the other plus a tool suffix (00123-1 / 00123-1DLC_...)."""
    ta, tb = tokens(a), tokens(b)
    if ta <= tb or tb <= ta:
        return True
    a, b = STRIP.sub("", a).lower(), STRIP.sub("", b).lower()
    a, b = sorted((a, b), key=len)
    return len(a) >= 3 and b.startswith(a) and not b[len(a)].isdigit()


def load(inputs: list[str]) -> list[tuple[Path, dict]]:
    files = []
    for item in map(Path, inputs):
        files += sorted(item.rglob("*.json")) if item.is_dir() else [item]
    loaded = []
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"skipped {f.name}: {type(e).__name__}")
            continue
        if isinstance(d, dict) and any(k in d for k in SECTIONS):
            loaded.append((f, d))
    return loaded


def group(items: list[tuple[Path, dict]]) -> tuple[list[list[int]], list[str]]:
    """Group files of different kinds that name the same recording."""
    kind = [frozenset(k for k in SECTIONS if k in d) for _, d in items]
    groups, problems, used = [], [], set()
    for i in range(len(items)):
        if i in used:
            continue
        mates = [j for j in range(len(items)) if j != i and j not in used and kind[j] != kind[i]
                 and same_recording(items[i][0].name, items[j][0].name)]
        by_kind = {}
        for j in mates:
            by_kind.setdefault(kind[j], []).append(j)
        if any(len(v) > 1 for v in by_kind.values()):
            problems.append(f"{items[i][0].name}: several candidates {[items[j][0].name for v in by_kind.values() for j in v]}")
            used.add(i)
            continue
        members = [i] + [v[0] for v in by_kind.values()]
        used.update(members)
        groups.append(members)
    return groups, problems


def merge(members: list[int], items: list[tuple[Path, dict]], device_type: str | None):
    record, conflicts, sources = {}, [], []
    for i in members:
        f, d = items[i]
        sources.append(f.name)
        for sec in SECTIONS:
            if sec not in d:
                continue
            into = record.setdefault(sec, {})
            for k, v in d[sec].items():
                if isinstance(v, dict):
                    sub = into.setdefault(k, {})
                    for kk, vv in v.items():
                        if kk in sub and sub[kk] != vv:
                            conflicts.append(f"{sec}.{k}.{kk}: {sub[kk]!r} vs {vv!r} ({f.name})")
                        else:
                            sub[kk] = vv
                elif k in into and into[k] != v:
                    conflicts.append(f"{sec}.{k}: {into[k]!r} vs {v!r} ({f.name})")
                else:
                    into[k] = v
    if device_type:
        if "tracking_analysis" in record:
            record["tracking_analysis"]["device_type"] = device_type
        if "hardware_and_acquisition" in record:
            record["hardware_and_acquisition"].setdefault("hardware", {})["device_type"] = device_type
    return record, conflicts, sources


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("inputs", nargs="+", help="extractor JSON files or folders")
    p.add_argument("-o", "--out", default="merged")
    p.add_argument("--schema", default=Path(__file__).with_name("bestmeta_schema.json"))
    p.add_argument("--device-type", choices=["camera", "microscope", "closed_box_system", "in_house_system"])
    a = p.parse_args()

    items = load(a.inputs)
    if not items:
        sys.exit("no extractor JSONs found (need a top-level hardware_and_acquisition or tracking_analysis)")
    validators = {s: read_2.load_validator(a.schema, d) for s, d in SECTIONS.items()}
    groups, problems = group(items)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for msg in problems:
        print(f"SKIPPED {msg}")
    for members in groups:
        record, conflicts, sources = merge(members, items, a.device_type)
        errors = {s: read_2.check(r, validators[s]) for s, r in record.items()}
        name = min((items[i][0].name for i in members), key=len)
        name = STRIP.sub("", name).replace(".predictions", "")
        result = {"sources": sources, "record": record, "conflicts": conflicts, "schema_errors": errors}
        (out / f"{name}.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"{name}: {sum(map(len, errors.values()))} schema errors, {len(conflicts)} conflicts, from {len(sources)} file(s)")


if __name__ == "__main__":
    main()
