import json
import sys

from pathlib import Path

from jsonschema import Draft201909Validator, FormatChecker


def not_null(node: dict) -> dict:
    """Schema "X or null" -> X: blanks are not checked, and the messages then name the variable."""
    if {"type": "null"} in node.get("anyOf", []):
        return node["anyOf"][0]
    return node

def convert(value, spec: dict, defs: dict):
    """Form value -> value of the schema's type: blank -> None, lines -> list, "true" -> True."""
    if "$ref" in spec:
        spec = defs[spec["$ref"].rsplit("/", 1)[-1]]
    if "properties" in spec:  
        return {k: convert(value[k], spec["properties"][k], defs) for k in {**value, **spec["properties"]}}
    if "array" in spec["type"]:
        rows = value.splitlines() if isinstance(value, str) else value or []
        return [v for row in rows if (v := convert(row, spec["items"], defs)) is not None] or None
    if isinstance(value, str):
        value = value.strip() or None
    return {"true": True, "false": False}.get(value) if "boolean" in spec["type"] else value

def filled(value):
    """The record without its blanks."""
    if isinstance(value, dict):
        return {k: filled(v) for k, v in value.items() if v is not None}
    return [filled(v) for v in value] if isinstance(value, list) else value

def message(error) -> str:
    if error.validator == "anyOf":  
        return "needs " + " or ".join(" + ".join(option["required"]) for option in error.validator_value)
    return error.message

def check(record: dict, schema: dict) -> list[str]:
    if not {"date-time", "uri"} <= set(FormatChecker().checkers):
        raise ImportError("pip install 'jsonschema[format-nongpl]'")
    errors = Draft201909Validator(schema, format_checker=FormatChecker()).iter_errors(filled(record))
    return sorted({f"{'/'.join(map(str, e.absolute_path)) or '.'}: {message(e)}" for e in errors})


def main() -> None:
    form, schema, out = map(Path, sys.argv[1:])
    schema = json.loads(schema.read_text(encoding="utf-8"), object_hook=not_null)
    form = json.loads(form.read_text(encoding="utf-8"))
    record = convert({**form.pop("dataset"), **form}, schema, schema["$defs"])
    errors = check(record, schema)
    out.write_text(json.dumps({**record, "schema_errors": errors}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{len(errors)} schema errors")


if __name__ == "__main__":
    main()
