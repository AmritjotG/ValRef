"""Yageo style: a "Global part number" template page plus tables with one row per size.

Written against Yageo's RC_L datasheet.
"""
import math
import re

from . import units
from .model import CHECK, NA, OK, Candidate, Source

# ---------------------------------------------------------------- ordering code

def detect(ds):
    """Read the part-number rules. Returns None when this document has none."""
    template = next(ds.search(r"^\s*([A-Z]{1,5})\s+X{2,}\s+X"), None)
    if not template:
        return None
    line, m = template
    page = line.page
    code = {"prefix": m[1].upper(), "page": page, "template": line,
            "sizes": {}, "tolerance": {}, "packing": {}, "reel": {}}
    for l, hit in ds.search(r"^\d{4}(\s*/\s*\d{4}){2,}", page):
        code["sizes"] = {s: l for s in re.findall(r"\d{4}", l.text)}
    for l, hit in ds.search(r"^([A-Z])\s*=\s*±\s*([\d.]+)\s*%", page):
        code["tolerance"][hit[1].upper()] = (f"{float(hit[2]):g}%", l)
    for l, hit in ds.search(r"^([A-Z])\s*=\s*.*reel", page):
        code["packing"][hit[1].upper()] = l
    for l, hit in ds.search(r"^(\d{2}|\d[A-Z])\s*=\s*(.*reel.*)$", page):
        code["reel"][hit[1].upper()] = l
    code["value_rule"] = next((l for l, _ in ds.search(r"R/K/M is decimal point", page)), None)
    if not (code["sizes"] and code["tolerance"] and code["packing"] and code["reel"]):
        return None
    return code


def split_part_number(code, part_number):
    pick = lambda keys: "|".join(sorted(map(re.escape, keys), key=len, reverse=True))
    pattern = (rf"{re.escape(code['prefix'])}(?P<size>{pick(code['sizes'])})"
               rf"(?P<tol>{pick(code['tolerance'])})(?P<pack>{pick(code['packing'])})-"
               rf"(?P<reel>{pick(code['reel'])})(?P<value>[0-9RKM]+?)L")
    m = re.fullmatch(pattern, part_number.upper())
    return m.groupdict() if m else None


# ---------------------------------------------------------------- tables

def _row_labels(ds, label, header):
    """Rows named `label` on pages that also carry the column header `header`."""
    pages = {l.page for l in ds.lines if l.text == header}
    return [l for l in ds.lines if l.page in pages and l.text == label]


def _column(ds, page, header):
    return next((l for l in ds.on(page) if l.text == header), None)


def _inside(line, header, slack=8):
    return header.box[0] - slack <= line.cx <= header.box[2] + slack


def electrical_row(ds, label, power):
    """The Table 2 row for this size and power: (power_line, voltage_line, row_label)."""
    want = power.replace(" ", "")
    best = None
    for row in _row_labels(ds, label, "WORKING"):
        header = _column(ds, row.page, "POWER")
        for l in ds.on(row.page):
            if header and l.text.replace(" ", "") == want and _inside(l, header, 15):
                if best is None or abs(l.cy - row.cy) < abs(best[0].cy - best[1].cy):
                    best = (l, row)
    if not best:
        return None
    power_line, row = best
    working = _column(ds, row.page, "WORKING")
    volt = next((l for l in ds.on(row.page)
                 if abs(l.cy - power_line.cy) < 4 and _inside(l, working)
                 and re.fullmatch(r"\d+(\.\d+)?\s*V", l.text)), None)
    return power_line, volt, row


def _table_cell(ds, value, row, header, where):
    """A source for one table cell that also highlights its row name and column heading."""
    head = _column(ds, value.page, header)
    source = value.source(where)
    source.boxes = [value.box, row.box] + ([head.box] if head else [])
    return source


def resistance_ranges(ds, power_line):
    """{tolerance: (low, high, series, range_line)} from the same table cell block."""
    page = power_line.page
    header = _column(ds, page, "RESISTANCE")
    if not header:
        return {}
    rules = [y for y, x0, x1 in ds.rules[page] if x0 <= header.cx <= x1]
    top = max((y for y in rules if y < power_line.cy), default=None)
    bottom = min((y for y in rules if y > power_line.cy), default=None)
    if top is None or bottom is None:
        return {}
    cell = sorted((l for l in ds.on(page) if top < l.cy < bottom and _inside(l, header, 20)),
                  key=lambda l: l.cy)
    limit = r"([\d.]+)\s*([KM]?)Ω"
    ranges, pending = {}, None
    for l in cell:
        tol = re.fullmatch(r"((?:[\d.]+%,?\s*)+)\((E[\d/E]+)\)", l.text)
        span = re.fullmatch(limit + r"\s*[≦≤]\s*R\s*[≦≤]\s*" + limit, l.text, re.I)
        if tol:
            pending = (re.findall(r"[\d.]+%", tol[1]), tol[2])
        elif span and pending:
            low = float(span[1]) * units._MULTIPLIER[span[2].upper() or "R"]
            high = float(span[3]) * units._MULTIPLIER[span[4].upper() or "R"]
            for t in pending[0]:
                ranges[t] = (low, high, pending[1], l)
            pending = None
    return ranges


def jumper_current(ds, row, power_line):
    """The "Rated Current 1.0A" entry in the same table cell block, as a Source, or None."""
    page = power_line.page
    header = _column(ds, page, "JUMPER")
    if not header:
        return None
    rules = [y for y, x0, x1 in ds.rules[page] if x0 <= header.cx <= x1]
    top = max((y for y in rules if y < power_line.cy), default=None)
    bottom = min((y for y in rules if y > power_line.cy), default=None)
    if top is None or bottom is None:
        return None
    cell = sorted((l for l in ds.on(page) if top < l.cy < bottom and _inside(l, header, 20)), key=lambda l: l.cy)
    for name, amps in zip(cell, cell[1:]):
        if re.fullmatch(r"Rated Current", name.text, re.I) and re.fullmatch(r"[\d.]+\s*A", amps.text):
            return Source(page, f"Table 2, row {row.text}, column Jumper criteria",
                          f"{name.text} {amps.text}", [name.box, amps.box, row.box, header.box])
    return None


def _size_field(ds, f, size, code, prefix):
    f.sources = [code["sizes"][size].source("ordering code (1) Size")]
    row = None
    for label in ds.search(rf"^{prefix}{size}$"):
        line = label[0]
        length, width = _column(ds, line.page, "L (mm)"), _column(ds, line.page, "W (mm)")
        if length and width:
            row = (line, length, width)
    if size not in units.CHIP_SIZES:
        mount = next(ds.search(r"surface mount"), None)
        if mount:
            f.value, f.status = "SMT", OK
            f.sources.append(mount[0].source("page header"))
            f.how = f"{size} is not a standard chip size, so your format uses SMT."
        else:
            f.how = f"{size} is not a standard chip size and the mounting style was not found."
        return
    metric, nominal_l, nominal_w = units.CHIP_SIZES[size]
    f.value = metric
    convention = (f"The part number says {size} (imperial). The standard metric name is {metric}; "
                  "that name comes from the tool's size table, not from this datasheet.")
    if not row:
        f.status = CHECK
        f.candidates = [Candidate(metric, "standard name, not confirmed by a dimension table")]
        f.how = convention + " No dimension table row was found to confirm it."
        return
    line, length, width = row
    cells = []
    for header in (length, width):
        cell = next((l for l in ds.on(line.page)
                     if abs(l.cy - line.cy) < 4 and _inside(l, header, 15)), None)
        m = cell and re.fullmatch(r"([\d.]+)\s*±\s*([\d.]+)", cell.text)
        cells.append((cell, float(m[1]), float(m[2])) if m else None)
    if not all(cells):
        f.status, f.how = CHECK, convention + " The dimension row could not be read."
        f.candidates = [Candidate(metric, "standard name, dimensions unreadable")]
        return
    (lc, l_mm, l_tol), (wc, w_mm, w_tol) = cells
    f.sources.append(Source(line.page, f"Table 1, row {line.text}, L and W",
                            f"L {lc.text}, W {wc.text}", [line.box, lc.box, wc.box]))
    fits = abs(nominal_l - l_mm) <= l_tol + 1e-6 and abs(nominal_w - w_mm) <= w_tol + 1e-6
    check = (f" Table 1 body size {lc.text} x {wc.text} mm "
             f"{'agrees with' if fits else 'does NOT match'} {nominal_l} x {nominal_w} mm.")
    f.how = convention + check
    f.status = OK if fits else CHECK
    if not fits:
        f.candidates = [Candidate(metric, "standard name")]


def _power_field(ds, f, label, reel_line):
    """Returns (watts, table_row) when both are known."""
    double = bool(re.search(r"2\s*[x×]\s*standard power", reel_line.text, re.I))
    f.sources = [reel_line.source("ordering code (5) Taping reel and power")]
    listing = next(ds.search(rf"^{label}\s*=\s*(\d.*)$"), None)
    if not listing:
        f.how = f"No power rating line for {label}."
        return None
    line, m = listing
    options = sorted((p.strip() for p in m[1].split(",")), key=units.watts)
    f.sources.append(line.source("Power rating list"))
    if double and len(options) < 2:
        f.how = f"The part number asks for double power, but {label} lists only {options[0]}."
        return None
    power = options[1] if double else options[0]
    f.value = power.replace(" ", "")
    f.how = (f"Reel code says {'2 x standard' if double else 'standard'} power. "
             f"{label} is listed as {m[1]}.")
    row = electrical_row(ds, label, power)
    if not row:
        f.status = CHECK
        f.candidates = [Candidate(f.value, "from the power list only; Table 2 row not found")]
        return None
    f.sources.append(_table_cell(ds, row[0], row[2], "POWER", f"Table 2, row {label}, column Power"))
    if double and abs(units.watts(power) - 2 * units.watts(options[0])) > 1e-9:
        f.status = CHECK
        f.candidates = [Candidate(f.value, "listed value is not exactly double the standard one")]
    else:
        f.status = OK
        f.how += " Table 2 agrees."
    return units.watts(power), row


def _voltage_field(ds, f, ohms, power_info, label):
    if not power_info:
        f.how = "Needs the power rating and the Table 2 row, which were not both found."
        return
    power, (_, volt, row) = power_info
    if not volt:
        f.how = f"No maximum working voltage found in Table 2 for {label}."
        return
    maximum = float(re.sub(r"[^\d.]", "", volt.text))
    f.sources = [_table_cell(ds, volt, row, "WORKING",
                             f"Table 2, row {label}, column Maximum working voltage")]
    rule = ds.phrase(r"whichever is less")
    if rule:
        page, lines, text = rule[0]
        f.sources.append(Source(page, "formula V = √(P×R) or maximum, the lower one",
                                text, [l.box for l in lines]))
    computed = math.sqrt(power * ohms)
    sums = f"√({power:g} W × {ohms:g} Ω) = {computed:.4g} V, maximum working voltage {maximum:g} V."
    if rule and computed >= maximum:
        f.value, f.status = units.format_volts(maximum), OK
        f.how = sums + " The maximum is the lower one, so both readings agree."
        return
    f.status = CHECK
    f.candidates = [Candidate(units.format_volts(maximum), "maximum working voltage in Table 2")]
    if rule:
        f.candidates.insert(0, Candidate(units.format_volts(min(computed, maximum)),
                                         "datasheet rule: √(P×R), because it is the lower one"))
        f.how = sums + " These differ, so you choose which your description means."
    else:
        f.how = f"Table 2 gives {maximum:g} V, but no rated-voltage rule was found."


def fill(ds, code, part_number, f, notes):
    """Fill the fields for one part. Returns why it could not, or None."""
    parts = split_part_number(code, part_number)
    if not parts:
        return f"{part_number} does not match this datasheet's ordering code ({code['template'].text})."
    label = code["prefix"] + parts["size"]
    _size_field(ds, f["size"], parts["size"], code, code["prefix"])
    tolerance, tol_line = code["tolerance"][parts["tol"]]
    f["tolerance"].value, f["tolerance"].status = tolerance, OK
    f["tolerance"].sources = [tol_line.source("ordering code (2) Tolerance")]
    f["tolerance"].how = f'Letter "{parts["tol"]}" in the part number means ±{tolerance}.'

    ohms = units.decode_rkm(parts["value"])
    if ohms is None and re.fullmatch(r"0+R?", parts["value"]):
        ohms = 0.0
    res = f["resistance"]
    if ohms is None:
        res.how = f'"{parts["value"]}" has no R, K or M to mark the decimal point.'
    else:
        res.value, res.status = units.format_resistance(ohms), OK
        res.how = f'"{parts["value"]}" in the part number is {ohms:g} Ω.'
        if code["value_rule"]:
            res.sources = [code["value_rule"].source("ordering code (6) Resistance value")]
        else:
            res.status = CHECK
            res.candidates = [Candidate(res.value, "no decimal-point rule found")]

    power_info = _power_field(ds, f["power"], label, code["reel"][parts["reel"]])

    if ohms == 0:
        res.how += " This is a zero-ohm jumper."
        for key in ("tolerance", "voltage", "power"):
            f[key].status, f[key].value, f[key].candidates, f[key].sources = NA, "", [], []
            f[key].how = "Left out: this part is a zero-ohm jumper."
        current = power_info and jumper_current(ds, power_info[1][2], power_info[1][0])
        if current:
            f["power"].sources, f["power"].detail = [current], f"jumper, {current.quote}"
        return None

    if ohms is None:
        return None
    _voltage_field(ds, f["voltage"], ohms, power_info, label)

    # Does the datasheet actually offer this value at this tolerance and power?
    if power_info:
        ranges = resistance_ranges(ds, power_info[1][0])
        problem = ""
        if tolerance not in ranges:
            problem = f"Table 2 lists no {tolerance} range for {label} at this power."
        else:
            low, high, series, line = ranges[tolerance]
            res.sources.append(line.source(f"Table 2, row {label}, resistance range for {tolerance}"))
            if not low <= ohms <= high:
                problem = f"{res.value} is outside the {tolerance} range {line.text}."
            elif not units.in_series(ohms, series):
                problem = f"{res.value} is not a standard {series} value. Check the part number."
        if problem:
            res.status = CHECK
            res.candidates = [Candidate(res.value, "as written in the part number")]
            res.how += " " + problem
    return None
