"""Resistors: pick the reader that understands the datasheet and build the description.

Rules are fixed and every value carries the line it came from. Each layout_*.py handles one
style of datasheet. On a style none of them understands, everything is "not found".
"""
import re
from datetime import datetime

from . import general, layout_vishay, layout_yageo
from .fields import array_field, type_field
from .model import CHECK, MISSING, NA, Field, Result

PART_TYPE = "resistor"
PREFIX = "RES"
ORDER = [("type", "Type"), ("resistance", "Resistance"), ("tolerance", "Tolerance"),
         ("voltage", "Rated voltage"), ("power", "Rated power"), ("array", "Array"),
         ("size", "Size (metric)")]
LAYOUTS = (layout_yageo, layout_vishay)


def describe(result):
    """Build the description. Anything unresolved shows as [NAME?] so it cannot slip through."""
    parts = [PREFIX]
    for f in result.fields:
        if f.status == NA:
            continue
        if f.status == MISSING:
            parts.append(f"[{f.key.upper()}?]")
        elif f.status == CHECK:
            parts.append(f"[{f.value or f.key.upper()}?]")
        else:
            parts.append(f.value)
    return " ".join(parts)


# ---------------------------------------------------------------- document checks

def _names_maker(ds, manufacturer):
    """The full name, or its first word, so "Vishay Dale" matches a sheet that says Vishay."""
    for name in (manufacturer, manufacturer.split()[0]):
        if any(re.search(rf"\b{re.escape(name)}\b", l.text, re.I) for l in ds.lines):
            return True
    return False


def _revision(ds, notes):
    """The revision stamp of the datasheet itself, not of pages appended to it."""
    number = next(ds.search(r"Document Number:\s*(\d+)", 1), None)
    stamp = next(ds.search(r"^Revision:\s*(\d{1,2}-[A-Z][a-z]{2}-\d{4})", 1), None)
    if stamp:
        return stamp[1][1] + (f", document {number[1][1]}" if number else "")
    stamps, versions = {}, set()
    for line in ds.lines:
        for month, day, year, version in re.findall(
                r"\b([A-Z][a-z]{2,8})\.? (\d{1,2}), (\d{4})\s+(V\.?\s?\d+)", line.text):
            try:
                when = datetime.strptime(f"{month[:3]} {day} {year}", "%b %d %Y").date()
            except ValueError:
                continue
            stamps.setdefault(when, f"{when:%b} {when.day}, {when.year}")
            versions.add(version)
    dates = [stamps[d] for d in sorted(stamps)]
    name = "/".join(sorted(versions))
    if len(dates) > 1:
        notes.append(f"The datasheet carries different dates for {name}: {' and '.join(dates)}.")
    return f"{name} ({'; '.join(dates)})" if dates else ""


def _document_notes(ds, manufacturer):
    notes = []
    if not ds.lines:
        notes.append("This PDF has no readable text. It may be a scan.")
    if manufacturer and not _names_maker(ds, manufacturer):
        notes.append(f'"{manufacturer}" does not appear in the text of this datasheet. Check it is the right file.')
    revision = _revision(ds, notes)
    return notes, revision


def analyze(ds, part_number, manufacturer, model=None, trust=None):
    """Read every value for one part, and name the section each source sits in.

    trust=True shows what the general reader would settle by itself. Only tests use it."""
    trust = general.TRUSTED if trust is None else trust
    result = _analyze(ds, part_number, manufacturer, model, trust)
    for f in result.fields:
        for s in f.sources:
            if not s.section:
                table = re.match(r"Table \d+", s.where)
                s.section = ds.table_section(table[0]) if table else ds.section(s.page, s.boxes[0])
    return result


def _analyze(ds, part_number, manufacturer, model, trust):
    part_number = part_number.strip().upper()
    fields = [Field(k, label) for k, label in ORDER]
    notes, revision = _document_notes(ds, manufacturer.strip())
    result = Result(part_number, manufacturer.strip(), PART_TYPE, fields, notes, revision, ds.name)

    f = {x.key: x for x in fields}
    for layout in LAYOUTS:
        code = layout.detect(ds)
        if code:
            reason = layout.fill(ds, code, part_number, f, result.notes)
            if not reason:
                type_field(ds, f["type"])
                array_field(ds, f["array"])
            break
    else:
        reason = general.fill(ds, part_number, f, model)
        if not trust:
            general.ask_person(f)
    if reason:
        result.notes.insert(0, reason)
        for field in fields:
            field.how = reason
    return result
