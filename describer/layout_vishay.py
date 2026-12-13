"""Vishay style: a "Part number and product description" diagram plus ruled tables.

Written against Vishay's D/CRCW datasheet (document 20008). Codes, ratings and sizes are
all read from the PDF being looked at; none of them are built into the tool.
"""
import math
import re
from dataclasses import dataclass

from . import units
from .model import CHECK, NA, OK, Candidate, Source

HEADERS = ("TYPE / SIZE", "RESISTANCE", "TOLERANCE", "TCR", "PACKAGING", "SPECIAL")
# Usual names for wattages. Used only when the datasheet's number is the same or very close.
POWER_NAMES = {1 / 32: "1/32W", 0.05: "1/20W", 1 / 16: "1/16W", 0.1: "1/10W", 0.125: "1/8W",
               0.2: "1/5W", 0.25: "1/4W", 1 / 3: "1/3W", 0.5: "1/2W", 0.75: "3/4W"}


# ---------------------------------------------------------------- part number diagram

def _diagram_columns(ds, page, top, bottom):
    """{heading: (heading_line, legend_lines)} for the boxes under the example part numbers."""
    columns = {}
    for head in ds.on(page):
        if head.text not in HEADERS or not top < head.box[1] < bottom:
            continue
        cell = ds.cell(page, head.cx, head.cy)
        if not cell:
            continue
        floor = max((y1 for x, y0, y1 in ds.vlines[page]
                     if abs(x - cell[0]) < 1 and y0 <= head.cy <= y1), default=cell[3])
        columns[head.text] = (head, [l for l in ds.on(page)
                                     if head.box[3] - 1 < l.cy < floor and cell[0] < l.cx < cell[2]])
    return columns


def _legend(lines, meaning):
    """'F = ± 1 %' -> {'F': (match, line)} for lines whose meaning matches."""
    found = {}
    for line in lines:
        m = re.fullmatch(rf"([A-Z]|0+)\s*=\s*{meaning}", line.text, re.I)
        if m:
            found[m[1]] = (m, line)
    return found


def detect(ds):
    """Read the diagram. Returns None unless it explains the datasheet's own examples."""
    examples = [(line, m[1]) for line, m in ds.search(r"^Part Number:\s*([A-Z0-9]+)$")]
    if not examples:
        return None
    page = examples[0][0].page
    top = max(l.box[3] for l, _ in examples if l.page == page)
    bottom = min((l.box[1] for l in ds.on(page)
                  if l.text.startswith("Product Description:") and l.box[1] > top), default=1e9)
    columns = _diagram_columns(ds, page, top, bottom)
    if not all(h in columns for h in HEADERS[:5]):
        return None
    text = lambda h: columns[h][1]
    code = {
        "page": page,
        "section": ds.section(page, examples[0][0].box),
        "heads": {h: c[0] for h, c in columns.items()},
        "sizes": {l.text: l for l in text("TYPE / SIZE") if re.fullmatch(r"[A-Z]{2,6}\d{4}", l.text)},
        "markers": {k: v[1] for k, v in _legend(text("RESISTANCE"), r"(decimal|thousand|million)").items()},
        "zero": {k: v[1] for k, v in _legend(text("RESISTANCE"), "jumper").items()},
        "tolerance": {k: (f"{float(m[2]):g}%", l) for k, (m, l) in
                      _legend(text("TOLERANCE"), r"±\s*([\d.]+)\s*%").items()},
        "jumper_tol": _legend(text("TOLERANCE"), "jumper"),
        "tcr": {k: (int(m[2]), l) for k, (m, l) in _legend(text("TCR"), r"±\s*(\d+)\s*ppm/K").items()},
        "jumper_tcr": _legend(text("TCR"), "jumper"),
        "packaging": {c: l for l in text("PACKAGING") for c in re.findall(r"\b[A-Z0-9]{2}\b", l.text)},
        "special": 0,
    }
    for line in columns.get("SPECIAL", (None, []))[1]:
        m = re.search(r"Up to (\d+) digits", line.text, re.I)
        if m:
            code["special"] = int(m[1])
    if not (code["sizes"] and code["markers"] and code["tolerance"] and code["tcr"] and code["packaging"]):
        return None

    # How many characters the resistance takes is not written down; the examples show it.
    widths = set()
    for _, example in examples:
        size = _size_of(code, example)
        pack = next((p for p in code["packaging"] if example.endswith(p)), None)
        widths.add(len(example) - len(size) - 2 - len(pack) if size and pack else None)
    if len(widths) != 1 or None in widths:
        return None
    code["width"] = widths.pop()
    return code if all(split(code, example)[0] for _, example in examples) else None


def _size_of(code, part_number):
    return next((s for s in sorted(code["sizes"], key=len, reverse=True)
                 if part_number.startswith(s)), None)


def split(code, part_number):
    """(pieces, "") when the part number fits the diagram, else (None, which piece does not)."""
    size = _size_of(code, part_number)
    if not size:
        return None, (f"{part_number} does not start with a type/size this datasheet lists "
                      f"({', '.join(code['sizes'])}).")
    rest = part_number[len(size):]
    value, rest = rest[:code["width"]], rest[code["width"]:]
    tol, tcr, rest = rest[:1], rest[1:2], rest[2:]
    pack = next((p for p in code["packaging"] if rest.startswith(p)), None)
    marks = "".join(code["markers"])
    if value not in code["zero"] and not (len(value) == code["width"]
                                          and re.fullmatch(rf"\d*[{marks}]\d*", value)):
        return None, f'"{value}" is not a resistance code this datasheet describes.'
    for letter, known, name in ((tol, {**code["tolerance"], **code["jumper_tol"]}, "tolerance"),
                                (tcr, {**code["tcr"], **code["jumper_tcr"]}, "TCR")):
        if letter not in known:
            return None, f'"{letter}" is not a {name} code here ({", ".join(known)}).'
    if not pack:
        return None, (f'"{rest}" is not a packaging code in this datasheet '
                      f'({", ".join(code["packaging"])}).')
    special = rest[len(pack):]
    if not re.fullmatch(rf"\d{{0,{code['special']}}}", special):
        return None, f'"{special}" at the end does not fit the special code (up to {code["special"]} digits).'
    return {"size": size, "value": value, "tol": tol, "tcr": tcr, "pack": pack, "special": special}, ""


def _diagram_source(code, column, line):
    head = code["heads"][column]
    return Source(code["page"], f'part number diagram, column "{column}"', line.text,
                  [line.box, head.box], code["section"])


# ---------------------------------------------------------------- the table with one column per size

@dataclass
class Row:
    number: int
    label: str
    value: str
    source: Source


def size_table(ds, size):
    """Rows of the specification table, read down the column headed by this size."""
    for corner in ds.lines:
        if corner.text != "DESCRIPTION":
            continue
        page = corner.page
        head = next(((box, word) for box, word in ds.words[page]
                     if re.fullmatch(rf"(D\d+/)?{size}", word)
                     and abs((box[1] + box[3]) / 2 - corner.cy) < 4), None)
        first = ds.cell(page, corner.cx, corner.cy)
        if not (head and first):
            continue
        x = (head[0][0] + head[0][2]) / 2
        section = ds.section(page, corner.box)
        labels = {}
        for line in ds.on(page):
            if line.cy > corner.cy + 4 and first[0] < line.cx < first[2]:
                cell = ds.cell(page, line.cx, line.cy)
                if cell:
                    labels.setdefault(cell, []).append(line)
        rows = []
        for number, (cell, lines) in enumerate(sorted(labels.items(), key=lambda i: i[0][1]), 1):
            label = re.sub(r"\s*\(\d\)", "", " ".join(l.text for l in lines))
            target = ds.cell(page, x, (cell[1] + cell[3]) / 2)
            value, box = ds.cell_text(page, target) if target else ("", None)
            if box:
                source = Source(page, f'table row {number} "{label}", column {head[1]}', value,
                                [box, *[l.box for l in lines], head[0]], section)
                rows.append(Row(number, label, value, source))
        return rows
    return []


def _row(rows, pattern):
    return next((r for r in rows if re.search(pattern, r.label, re.I)), None)


# ---------------------------------------------------------------- the TCR and range table

def range_rows(ds, size):
    """One entry per TCR/tolerance line listed for this size."""
    for corner in ds.lines:
        if corner.text != "E-SERIES":
            continue
        page = corner.page
        label = next((l for l in ds.on(page) if re.fullmatch(rf"(D\d+/)?{size}", l.text)), None)
        block = label and ds.cell(page, label.cx, label.cy)
        if not block:
            continue
        section = ds.section(page, next((l.box for l in ds.on(page) if l.text == "TYPE / SIZE"), corner.box))
        inside = [l for l in ds.on(page) if block[1] < l.cy < block[3]]
        found = []
        for tcr in inside:
            m = re.fullmatch(r"±\s*(\d+)\s*ppm/K", tcr.text)
            if not m:
                continue
            row = [l for l in inside if abs(l.cy - tcr.cy) < 4]
            pick = lambda pattern: next(((h, l) for l in row if (h := re.fullmatch(pattern, l.text))), None)
            limit = r"([\d.]+)\s*([kKM]?)\s*[ΩΩ]"
            tol = pick(r"±\s*([\d.]+)\s*%")
            span = pick(limit + r"\s*to\s*" + limit)
            series = pick(r"E\d+(\s*;\s*E\d+)*")
            if not (tol and span and series):
                continue
            unit = lambda s: units._MULTIPLIER[s.upper() or "R"]
            low = float(span[0][1]) * unit(span[0][2])
            high = float(span[0][3]) * unit(span[0][4])
            where = f"table row {label.text}, ±{m[1]} ppm/K ±{tol[0][1]} %"
            source = lambda line: Source(page, where, line.text, [line.box, tcr.box, label.box], section)
            found.append({"tcr": int(m[1]), "tol": f"{float(tol[0][1]):g}%", "low": low, "high": high,
                          "series": series[1].text, "span": source(span[1]), "tol_source": source(tol[1])})
        return found
    return []


def jumper_current(ds, size):
    """The "Jumper, Imax. = 2.0 A" line listed for this size, as a Source, or None."""
    for line, _ in ds.search(r"^Jumper, Imax\. = [\d.]+ A$"):
        for label in ds.on(line.page):
            if re.fullmatch(rf"(D\d+/)?{size}", label.text):
                block = ds.cell(line.page, label.cx, label.cy)
                if block and block[1] < line.cy < block[3]:
                    return Source(line.page, f"table row {label.text}", line.text, [line.box, label.box],
                                  ds.section(line.page, line.box))
    return None


# ---------------------------------------------------------------- voltage rule

def voltage_rule(ds):
    """The formula under "Endurance at rated temperature": U = √(P70 × R) ≤ Umax."""
    for radicand, _ in ds.search(r"^P70\s*x\s*R$"):
        near = [l for l in ds.on(radicand.page) if abs(l.cy - radicand.cy) < 30]
        same = lambda pattern: next((l for l in near if abs(l.cy - radicand.cy) < 5
                                     and re.search(pattern, l.text)), None)
        left, right = same(r"^U\s*=$"), same(r"^≤\s*Umax")
        if not (left and right and any("rated" in l.text for l in near)):
            continue
        clause = ""
        for l in ds.on(radicand.page):
            if re.fullmatch(r"\d+\.\d+", l.text) and l.cx < 120:
                cell = ds.cell(radicand.page, l.cx, l.cy)     # the clause whose ruled row holds the formula
                if cell and cell[1] < radicand.cy < cell[3]:
                    clause = l.text
        return Source(radicand.page, f"test {clause}, endurance at rated temperature (the √ sign is drawn, not text)",
                      "U = √(P70 x R) ≤ Umax.", [left.box, radicand.box, right.box])
    return None


# ---------------------------------------------------------------- fields

def _size_field(f, rows, size):
    metric, imperial = _row(rows, r"metric size"), _row(rows, r"imperial size")
    digits = re.search(r"\d{4}", size)[0]
    m = metric and re.fullmatch(r"[A-Z]{2}(\d{4,5})M?", metric.value)
    if not m:
        f.how = f"No metric size code found for {size} in the specification table."
        return
    f.value = m[1]
    f.sources = [metric.source] + ([imperial.source] if imperial else [])
    f.how = f"The datasheet gives {size} the metric size code {metric.value}; your format uses {m[1]}."
    if imperial and imperial.value == digits:
        f.status = OK
        f.how += f" Its imperial size, {digits}, matches the part number."
    else:
        f.status = CHECK
        f.candidates = [Candidate(m[1], "metric size code in the table")]
        f.how += " The imperial size row does not confirm the part number's size."


def _power_field(f, rows, size):
    """Returns the wattage as a number when it was found."""
    row = _row(rows, r"rated (dissipation|power)")
    m = row and re.fullmatch(r"([\d.]+)\s*W", row.value)
    if not m:
        f.how = f"No rated dissipation found for {size} in the specification table."
        return None
    watts, written = float(m[1]), row.value.replace(" ", "")
    f.sources = [row.source]
    exact = next((n for v, n in POWER_NAMES.items() if abs(v - watts) < 1e-9), None)
    close = next((n for v, n in POWER_NAMES.items() if abs(v - watts) / v < 0.02), None)
    if exact:
        f.value, f.status = exact, OK
        f.how = f"The datasheet says {row.value}, the same number as {exact}."
    elif close:
        f.status = CHECK
        f.candidates = [Candidate(written, "as the datasheet writes it"),
                        Candidate(close, f"usual name, but {close} is not exactly {row.value}")]
        f.how = f"The datasheet says {row.value}. Choose how your description should write it."
    else:
        f.value, f.status = f"{watts:g}W", OK
        f.how = f"The datasheet says {row.value}."
    return watts


def _voltage_field(ds, f, rows, ohms, watts, size):
    row = _row(rows, r"(operating|working|element) voltage")
    m = row and re.fullmatch(r"([\d.]+)\s*V", row.value)
    if not m or watts is None:
        f.how = f"Needs both the maximum voltage and the rated dissipation for {size}."
        return
    maximum = float(m[1])
    f.sources = [row.source]
    rule = voltage_rule(ds)
    computed = math.sqrt(watts * ohms)
    sums = (f'The datasheet calls this "operating voltage, Umax". √({watts:g} W × {ohms:g} Ω) = '
            f"{computed:.4g} V, Umax {maximum:g} V.")
    if rule:
        f.sources.append(rule)
        if computed >= maximum:
            f.value, f.status = units.format_volts(maximum), OK
            f.how = sums + " Umax is the lower one, so both readings agree."
            return
    f.status = CHECK
    f.candidates = [Candidate(units.format_volts(maximum), "Umax in the specification table")]
    if rule:
        f.candidates.insert(0, Candidate(units.format_volts(computed),
                                         "datasheet formula √(P70 × R), because it is the lower one"))
        f.how = sums + " These differ, so you choose which your description means."
    else:
        f.how = f"Umax is {maximum:g} V, but no voltage formula was found to compare it with."


def _packaging_note(ds, size, pack, notes):
    for corner in ds.lines:
        if corner.text != "CODE":
            continue
        label = next((l for l in ds.on(corner.page) if re.fullmatch(rf"(D\d+/)?{size}", l.text)), None)
        block = label and ds.cell(corner.page, label.cx, label.cy)
        if not block:
            continue
        codes = [m[1] for l in ds.on(corner.page) if block[1] < l.cy < block[3]
                 if (m := re.match(r"([A-Z]{2})\s*=", l.text))]
        if codes and pack not in codes:
            notes.append(f"Packaging code {pack} is not listed for {size}; page {corner.page} lists "
                         f"{', '.join(codes)}. Check the part number.")
        return


def fill(ds, code, part_number, f, notes):
    """Fill the fields for one part. Returns why it could not, or None."""
    parts, problem = split(code, part_number)
    if not parts:
        if "packaging" in problem:
            hint = ds.phrase(r"lead \(Pb\)-free terminations please refer to [^()]+\([^()]+\)")
            if hint:
                problem += f' Lead-free versions use a different datasheet. Page {hint[0][0]}: "{hint[0][2]}".'
        return problem
    size, raw = parts["size"], parts["value"]
    rows = size_table(ds, size)
    ranges = range_rows(ds, size)
    _size_field(f["size"], rows, size)
    _packaging_note(ds, size, parts["pack"], notes)
    if parts["special"]:
        notes.append(f'The part number ends with special code "{parts["special"]}". This datasheet does '
                     "not say what it changes, so confirm it with Vishay.")

    res, tol = f["resistance"], f["tolerance"]
    if raw in code["zero"]:
        res.status, res.value = OK, "0R"
        res.sources = [_diagram_source(code, "RESISTANCE", code["zero"][raw])]
        res.how = f'"{raw}" in the part number means a zero-ohm jumper.'
        for key in ("tolerance", "voltage", "power"):
            f[key].status, f[key].how = NA, "Left out: this part is a zero-ohm jumper."
        current = jumper_current(ds, size)
        if current:
            f["power"].sources, f["power"].detail = [current], current.quote
        return None

    mark = re.search("[A-Z]", raw)[0]
    ohms = units.decode_rkm(raw)
    res.value, res.status = units.format_resistance(ohms), OK
    res.sources = [_diagram_source(code, "RESISTANCE", code["markers"][mark])]
    res.how = f'"{raw}" in the part number is {ohms:g} Ω ({code["markers"][mark].text}).'

    watts = _power_field(f["power"], rows, size)
    _voltage_field(ds, f["voltage"], rows, ohms, watts, size)

    if parts["tol"] not in code["tolerance"]:
        tol.how = f'"{parts["tol"]}" means jumper, but the resistance code "{raw}" is not a jumper.'
        return None
    tolerance, tol_line = code["tolerance"][parts["tol"]]
    tol.value, tol.status = tolerance, OK
    tol.sources = [_diagram_source(code, "TOLERANCE", tol_line)]
    tol.how = f'Letter "{parts["tol"]}" in the part number means ±{tolerance}.'

    # Does the datasheet offer this tolerance, temperature coefficient and value together?
    tcr = code["tcr"].get(parts["tcr"], (None, None))[0]
    offered = next((r for r in ranges if r["tcr"] == tcr and r["tol"] == tolerance), None)
    if not offered:
        tol.status = CHECK
        tol.candidates = [Candidate(tolerance, "as written in the part number")]
        tcr_text = f"±{tcr} ppm/K" if tcr else f'TCR letter "{parts["tcr"]}"'
        tol.how += f" The range table lists no {tolerance} with {tcr_text} for {size}. Check the part number."
        return None
    tol.sources.append(offered["tol_source"])
    res.sources.append(offered["span"])
    problem = ""
    if not offered["low"] <= ohms <= offered["high"]:
        problem = f"{res.value} is outside the listed range {offered['span'].quote}."
    elif not units.in_series(ohms, offered["series"]):
        problem = f"{res.value} is not a standard {offered['series']} value. Check the part number."
    if problem:
        res.status = CHECK
        res.candidates = [Candidate(res.value, "as written in the part number")]
        res.how += " " + problem
    else:
        res.how += f" It is inside the listed range and is an {offered['series']} value."
    return None
