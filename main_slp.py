import argparse
import json
import sys
from pathlib import Path

import read_2
import read_3


def find_slp(inputs: list[str]) -> list[tuple[Path, Path]]:
    found = []
    for item in map(Path, inputs):
        files = sorted(item.rglob("*.slp")) if item.is_dir() else [item]
        for f in files:
            if f.suffix.lower() == ".slp" and f.is_file():
                rel = f.relative_to(item) if item.is_dir() else Path(f.name)
                found.append((f, rel.with_name(rel.name + ".json")))
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract tracking_analysis metadata from SLEAP .slp files "
                                                 "and validate it against bestmeta_schema.json")
    parser.add_argument("inputs", nargs="+", help=".slp files or folders (searched recursively)")
    parser.add_argument("-o", "--out", default="metadata_slp", help="output folder (default: metadata_slp)")
    parser.add_argument("--schema", default=Path(__file__).with_name("bestmeta_schema.json"))
    parser.add_argument("--device-type", choices=["camera", "microscope", "closed_box_system", "in_house_system"],
                        help="imaging system; cannot be read from an .slp file, so without this the "
                             "required field `device_type` is reported as a schema error")
    parser.add_argument("--strict", action="store_true", help="exit with status 1 if any file has errors")
    args = parser.parse_args()

    files = find_slp(args.inputs)
    if not files:
        sys.exit("no .slp files found")
    targets = [str(rel).lower() for _, rel in files]
    clashes = sorted({t for t in targets if targets.count(t) > 1})
    if clashes:
        sys.exit(f"two inputs would write the same output file: {clashes} - run them separately")

    validator = read_2.load_validator(args.schema, read_2.TRACKING_DEFINITION)
    out_dir = Path(args.out)
    failed = 0
    for slp, rel in files:
        try:
            meta, info, library_errors = read_3.extract(str(slp), args.device_type)
        except Exception as e:  # unreadable / not an HDF5 file
            meta, info, library_errors = {}, {}, {"h5py": f"{type(e).__name__}: {e}"}
        schema_errors = read_2.check(meta, validator)
        failed += bool(library_errors or schema_errors)
        record = {"file": str(slp), "tracking_analysis": meta, "source_info": info,
                  "library_errors": library_errors, "schema_errors": schema_errors}
        target = out_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"{len(library_errors)} library / {len(schema_errors)} schema errors  {target}")

    print(f"wrote {len(files)} JSON files to {out_dir} ({failed} with errors)")
    if args.strict and failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
