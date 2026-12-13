"""Saved datasheets: upload one per series, then look parts up by part number and maker."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "library"


def entries(root=ROOT):
    index = root / "index.json"
    return json.loads(index.read_text(encoding="utf-8")) if index.exists() else []


def _write(items, root):
    (root / "index.json").write_text(json.dumps(items, indent=2), encoding="utf-8")


def add(data, filename, manufacturer, series, root=ROOT):
    root.mkdir(parents=True, exist_ok=True)
    stored = hashlib.sha256(data).hexdigest()[:16] + ".pdf"
    (root / stored).write_bytes(data)
    manufacturer, series = manufacturer.strip(), series.strip().upper()
    items = [e for e in entries(root)
             if (e["manufacturer"].lower(), e["series"]) != (manufacturer.lower(), series)]
    items.append({"manufacturer": manufacturer, "series": series,
                  "file": stored, "name": Path(filename).name})
    _write(items, root)


def remove(entry, root=ROOT):
    _write([e for e in entries(root) if e != entry], root)


def _same_maker(a, b):
    """"Vishay" and "Vishay Dale" are the same maker: one name starts with the whole other."""
    a, b = a.lower().split(), b.lower().split()
    shortest = min(len(a), len(b))
    return shortest > 0 and a[:shortest] == b[:shortest]


def find(part_number, manufacturer, root=ROOT):
    """The saved datasheet whose maker matches and whose series prefix is the longest match."""
    matches = [e for e in entries(root)
               if _same_maker(e["manufacturer"], manufacturer)
               and part_number.strip().upper().startswith(e["series"])]
    return max(matches, key=lambda e: len(e["series"]), default=None)
