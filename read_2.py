import json

from jsonschema import Draft201909Validator, FormatChecker


DEFINITION = "HardwareandAcquisition"
TRACKING_DEFINITION = "TrackingAnalysis"


def _reachable(defs: dict, name: str) -> dict:
    """The definition `name` plus every definition it references (transitively)."""
    seen, todo = {}, [name]
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen[n] = defs[n]
        todo += [r.rsplit("/", 1)[-1] for r in _refs(defs[n])]
    return seen

def _refs(node) -> list[str]:
    if isinstance(node, dict):
        return ([node["$ref"]] if isinstance(node.get("$ref"), str) else []) + [r for v in node.values() for r in _refs(v)]
    if isinstance(node, list):
        return [r for v in node for r in _refs(v)]
    return []

def load_validator(schema_path, definition: str = DEFINITION) -> Draft201909Validator:
    with open(schema_path, encoding="utf-8") as f:
        defs = json.load(f)["$defs"]
    # rfc3339-validator is only needed when the checked definition really uses "format": "date-time"
    if '"date-time"' in json.dumps(_reachable(defs, definition)) and "date-time" not in FormatChecker().checkers:
        raise ImportError("pip install rfc3339-validator")
    return Draft201909Validator({"$defs": defs, "$ref": f"#/$defs/{definition}"}, format_checker=FormatChecker())

def check(record: dict, validator: Draft201909Validator) -> list[str]:
    return sorted(f"{'/'.join(map(str, e.absolute_path)) or '.'}: {e.message}" for e in validator.iter_errors(record))
