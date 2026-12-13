"""CSV export. Unresolved values are exported too, clearly marked."""
import csv
import io

from .model import CHECK, MISSING, NA, OK, USER
from .resistor import ORDER, describe

STATUS_WORDS = {OK: "found", CHECK: "UNCERTAIN", MISSING: "NOT FOUND",
                NA: "not applicable", USER: "set by you"}


def _safe(value):
    """Stop spreadsheet programs from running a cell as a formula."""
    text = str(value)
    return "'" + text if text.startswith(("=", "+", "@", "-")) else text


def columns():
    head = ["part_number", "manufacturer", "description", "needs_review", "review_fields"]
    for key, _ in ORDER:
        head += [key, f"{key}_status", f"{key}_how", f"{key}_source"]
    return head + ["document_notes", "datasheet", "datasheet_revision"]


def row(result):
    out = {
        "part_number": result.part_number,
        "manufacturer": result.manufacturer,
        "description": describe(result),
        "needs_review": "YES" if result.open_fields else "no",
        "review_fields": "; ".join(f"{f.label}: {STATUS_WORDS[f.status]}" for f in result.open_fields),
        "document_notes": " ".join(result.notes),
        "datasheet": result.datasheet,
        "datasheet_revision": result.revision,
    }
    for f in result.fields:
        out[f.key] = f.value
        out[f"{f.key}_status"] = STATUS_WORDS[f.status]
        out[f"{f.key}_how"] = f.how
        out[f"{f.key}_source"] = " | ".join(map(str, f.sources))
    return {k: _safe(v) for k, v in out.items()}


def to_csv(results):
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns(), lineterminator="\r\n")
    writer.writeheader()
    writer.writerows(row(r) for r in results)
    # The byte order mark makes Excel on Windows show Ω, ± and √ correctly.
    return ("﻿" + buffer.getvalue()).encode("utf-8")
