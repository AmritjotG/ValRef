"""One reader for any chip resistor or resistor array datasheet. It knows no maker by name.

Work is split so that a mistake shows up instead of slipping through:
1. Code finds the part's own rows in the tables and lists every value in them (tables.py).
2. Code explains the part number from the datasheet's list of codes (ordering.py). Where it has no
   such list, the local AI takes the part number apart. Codes also rule out tables and rows that
   are for other variants, such as a high power version.
3. The local AI picks which listed line is the working voltage, the rated power and the body
   length and width. It can only choose; it cannot write a value.
4. Code makes the same choices from the wording alone, and checks ranges, units and codes.
A rating is settled only when both agree, or, where one row lists several, when the AI picks one
of them and the part's own resistance and tolerance settle which. Otherwise the value is yellow or
red, with the reason.
"""
import json
import math
import re

import requests

from . import ordering, units
from .model import CHECK, NA, OK, Candidate, Source
from .tables import Cell, Tables, clean, entries, in_line, title

HOST = "http://localhost:11434"
MODEL = "gemma4:12b"
MOST_TEXT = 14000   # characters of table lines the AI can take in one question
METRIC = {metric: (length, width) for metric, length, width in units.CHIP_SIZES.values()}
INCH = {**{inch: names[0] for inch, names in units.CHIP_SIZES.items()}, "01005": "0402"}
# Other metric names in print for a size the library already names.
OTHER_NAMES = {"6432": "6332", "3248": "3246", "3116": "3216", "3226": "3225"}
NAMED_POWER = {1 / 32: "1/32W", 0.05: "1/20W", 1 / 16: "1/16W", 0.1: "1/10W", 0.125: "1/8W", 1 / 6: "1/6W",
               0.2: "1/5W", 0.25: "1/4W", 1 / 3: "1/3W", 0.5: "1/2W", 2 / 3: "2/3W", 0.75: "3/4W"}
OUT_OF_SCOPE = (r"current[- ]sens\w*|\bshunts?\b|metal[- ](strip|plate|foil|alloy)|wire[- ]?wound|\bMELF\b|"
                r"through[- ]hole|\baxial\b|leaded resistor")
FILM = r"\b(thick|thin|metal|carbon|resistive|metal[- ]oxide)[- ]+(glazed? +thick +)?films?\b"
ARRAY = r"\b(arrays?|networks?)\b"
TOLERANCES = {0.01, 0.02, 0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 3, 5, 10, 20, 30}


NEEDS_AI = "This datasheet needs the local AI."
TRUSTED = False     # True only once this reader passes a final exam on datasheets it has never seen


class NoAI(Exception):
    """Ollama is not running, or the model is not installed."""


# ---------------------------------------------------------------- asking the AI

def ask(prompt, schema, model):
    try:
        reply = requests.post(f"{HOST}/api/chat", timeout=300, json={
            "model": model, "stream": False, "think": False, "format": schema,
            "messages": [{"role": "user", "content": prompt}],
            "options": {"temperature": 0, "seed": 1, "num_ctx": 12288}})
        if reply.status_code == 400:
            return {}           # refused, for example because the text is too long: no answer
        reply.raise_for_status()
        return json.loads(reply.json()["message"]["content"])
    except requests.RequestException as error:
        raise NoAI(str(error)) from error
    except (KeyError, ValueError):
        return {}


CODES = ("series_code", "size_code", "resistance_value_code", "tolerance_code", "number_of_resistors_code")
ORDERING = (r"how to order|ordering|composition of (the )?part|part number(ing)?\b|catalogue number|"
            r"type designation|product code|explanation of part")


def page_text(page):
    ordered = sorted(page.cells, key=lambda c: (round(c.rect[1] / 4), c.rect[0]))
    return "\n".join(" ".join(c.text.split()) for c in ordered)


def letter_meanings(ds, letter):
    """{"5%": [sources that say so]} for a tolerance letter, from "J = ±5%" or "±5% (J)"."""
    found = {}
    after = rf"(?<![A-Za-z0-9])(?-i:{letter})\s*[:=–-]?\s*\(?\s*±\s*([\d.]+)\s*%"
    before = rf"±\s*([\d.]+)\s*%\s*[:=]?\s*\(\s*(?-i:{letter})\s*\)"
    for pattern in (after, before):
        for line, m in find_text(ds, pattern):
            found.setdefault(f"{float(m[1]):g}%", []).append(line.source("tolerance code"))
    # "J=5%" without the sign could be anything, so the line has to say tolerance or list several letters.
    plainly = rf"(?<![A-Za-z0-9])(?-i:{letter})\s*[:=]\s*([\d.]+)\s*%"
    for line, m in find_text(ds, plainly):
        text = clean(line.text)
        if float(m[1]) in TOLERANCES and (re.search("toler", text, re.I) or
                                          len(re.findall(r"(?<![A-Za-z0-9])[A-Z]\s*[:=]\s*[\d.]+\s*%", text)) > 1):
            found.setdefault(f"{float(m[1]):g}%", []).append(line.source("tolerance code"))
    for group in ordering.groups(tables_for(ds)):       # or from a list with the code in its own column
        code = group.find(letter) if group.is_tolerance else None
        m = re.match(r"±?\s*([\d.]+)\s*%", code.meaning) if code else None
        if m:
            found.setdefault(f"{float(m[1]):g}%", []).append(code.source)
    return found


def possible_codes(number, start=2):
    """Every (value code, tolerance letter) pair the part number could hold after its first characters."""
    value = r"0{3,4}|\d{3,4}|\d{1,3}[RKM]\d{0,3}|R\d{2,3}"
    found = []
    for at in range(start, len(number)):
        for size in (3, 4):
            code = number[at:at + size]
            before, after = number[at - 1], number[at + size:at + size + 1]
            cut = after.isdigit() or (at > start and code[0].isdigit() and (before.isdigit() or before == "R"))
            if len(code) < size or cut or not re.fullmatch(value, code):
                continue
            near = number[max(0, at - 4):at] + number[at + size:at + size + 3]
            found += [(code, x) for x in dict.fromkeys(near) if re.fullmatch("[A-Z]", x)]
    return list(dict.fromkeys(found))


def split_number(ds, tables, part_number, model, name=""):
    """The AI's reading of the part number: {code name: characters}."""
    texts = {p.number: page_text(p) for p in tables.pages}
    best = sorted(texts, key=lambda n: (-len(re.findall(ORDERING, texts[n], re.I)), n))[:2]
    prompt = ("Datasheet text:\n" + "\n".join(texts[n][:7000] for n in sorted(best)) +
              f"\n\n---\nUsing the ordering information above, take apart the part number {part_number}\n"
              "Copy characters exactly from the part number.\n"
              "- series_code: the letters and digits naming the series\n"
              "- size_code: the code for the body size\n"
              "- resistance_value_code: the 3 or 4 characters giving the ohms, such as 103, 4701, 4R7 or 000\n"
              "- tolerance_code: the single letter for resistance tolerance in percent "
              "(not the temperature coefficient)\n"
              "- number_of_resistors_code: for arrays, the digit for how many resistors; otherwise empty\n"
              "- other_codes: everything else")
    text = {"type": "string"}
    schema = {"type": "object", "properties": {c: text for c in (*CODES, "other_codes")},
              "required": [*CODES, "other_codes"]}
    tidy = lambda answer: {c: str(answer.get(c, "")).strip(" -/").upper() for c in CODES}
    codes = tidy(ask(prompt, schema, model))
    number = clean(part_number).upper()
    options = possible_codes(number, len(name) if name and number.startswith(name) else 2)
    if options and (plain(codes["resistance_value_code"]), codes["tolerance_code"]) not in options:
        # The first answer cannot be right. Ask once more, with only the possible answers allowed.
        schema["properties"]["resistance_value_code"] = {"type": "string", "enum": sorted({o[0] for o in options})}
        schema["properties"]["tolerance_code"] = {"type": "string", "enum": sorted({o[1] for o in options})}
        hint = "\nThe value and tolerance codes are one of these pairs: " + \
            ", ".join(f"{v} with {t}" for v, t in options)
        second = tidy(ask(prompt + hint, schema, model))
        if (second["resistance_value_code"], second["tolerance_code"]) in options:
            codes = second
    return codes


CHOICES = {
    "voltage": "the maximum continuous working voltage (also called limiting element voltage); "
               "never an overload, pulse, proof or dielectric voltage",
    "power": "the rated power of one resistor at 70 degrees C; never the power of a whole package",
    "length": "the body length L in mm",
    "width": "the body width W in mm",
}


def pick_lines(lines, part_number, model):
    """The AI's choice of line for each value: {name: line}. Nothing is chosen when none fits."""
    if not lines:
        return {}
    listed, room = [], MOST_TEXT
    for i, e in enumerate(lines, 1):        # the part's own rows come first, so those always fit
        listed.append(f"{i}. {(e.heading or '(no heading)')[:200]} => {' '.join(e.cell.text.split())[:120]}")
        room -= len(listed[-1])
        if room < 0:
            break
    lines, listing = lines[:len(listed)], "\n".join(listed)
    prompt = (f"These lines come from the datasheet tables, for resistor {part_number}. "
              f"Each is: number. heading => value\n\n{listing}\n\n"
              "Give the number of the line that holds each of these, or 0 if no line does:\n" +
              "\n".join(f"- {k}: {v}" for k, v in CHOICES.items()))
    number = {"type": "integer"}
    schema = {"type": "object", "properties": {k: number for k in CHOICES}, "required": list(CHOICES)}
    answer = ask(prompt, schema, model)
    return {k: lines[answer[k] - 1] for k in CHOICES
            if isinstance(answer.get(k), int) and 0 < answer[k] <= len(lines)}


# ---------------------------------------------------------------- finding the part's rows

def plain(text):
    return re.sub(r"[^A-Z0-9]", "", clean(text).upper())


def names_in(text):
    """The part names a label stands for: "CAT16-F8, -J8" -> [CAT16, F8] and [CAT16, J8]."""
    names, stem = [], ""
    for piece in re.split(r"[\s,/;]+|(?<=\w)\(", clean(text).upper()):
        chunks = re.findall(r"[A-Z0-9]+", piece)
        if not chunks:
            continue
        if piece.startswith("-") and stem:
            chunks = [stem] + chunks
        else:
            if len(chunks) > 1 and chunks[0].isalpha() and chunks[1][0].isdigit():
                chunks = [chunks[0] + chunks[1]] + chunks[2:]       # CR-03 is one name, not CR and 03
            stem = chunks[0]
        names.append(chunks)
    return names


def match(chunks, number):
    """How many characters of the part number a label explains. 0 if it is another part's label."""
    if not number.startswith(chunks[0]):
        return 0
    at = len(chunks[0])
    for chunk in chunks[1:]:
        at = number.find(chunk, at)
        if at < 0:
            return 0
        at += len(chunk)
    return sum(map(len, chunks))


VALUE_CODE = r"(\d{1,3}[RKM]\d{0,3}|R\d{2,3}|\d{3,4})"
RATED = r"volt|power|watt|dissipation"


class Part:
    """Where one part number lives in the datasheet's tables."""

    def __init__(self, tables, part_number):
        self.tables, self.number, self.raw = tables, plain(part_number), clean(part_number).upper()
        self.codes, self.reading, self.size_labels = {}, None, []
        scored = []
        for cell in tables.cells:
            if not cell.ruled or len(cell.text) > 60 or \
                    re.match(r"\s*[±\d.]+\s*(V|W|A|%|Ω|ohm)", clean(cell.text)):
                continue        # a value that mentions a part, such as "50 V (25 V for CAY16-J8)"
            for chunks in names_in(cell.text):
                points, name = match(chunks, self.number), "".join(chunks)
                # A label has letters and digits, and is not a whole example part number. Some
                # makers use digits only: "742" for 742C083103JP.
                kind = re.search(r"\d", name) and (re.search(r"[A-Z]", name) or name == plain(cell.text))
                if 3 <= points < len(self.number) - 2 and kind and self._ends_cleanly(chunks):
                    scored.append((points, chunks, cell))
        best = max((s[0] for s in scored), default=0)
        self.name = next((s[1] for s in scored if s[0] == best), [""])
        # A shorter label counts only if its first name is the same: "CAT16/CAY16" covers
        # CAY16-J8, but a row "MCR03" does not cover part MCR03S.
        firsts = {s[1][0] for s in scored if s[0] == best}
        by_table, shorter = {}, {}
        for points, chunks, cell in scored:
            if chunks[0] in firsts:
                by_table.setdefault((cell.page, cell.table), {}).setdefault(points, []).append(cell)
            else:
                shorter.setdefault(points, []).append(cell)
        self.labels = [cell for found in by_table.values() for cell in found[max(found)]]
        if shorter and not any(re.search(RATED, e.heading, re.I) for e in self.lines(self.labels)):
            self.labels += self._family(shorter[max(shorter)])

    def _family(self, cells):
        """Rows for a whole family, "742" for 742C083, when the part's own rows hold no ratings.

        Not used when the part is also named somewhere the tables do not cover, beside ratings."""
        name = self.name[0]
        for page in self.tables.pages:
            loose = [clean(c.text) for c in page.cells if not c.ruled]
            if any(re.search(rf"\b{re.escape(name)}\b", l) for l in loose) and \
                    any(re.search(r"volt|watt", l, re.I) for l in loose):
                return []
        return cells

    def _ends_cleanly(self, chunks):
        """MCR10 is not a label for MCR100...: a name may not stop in the middle of a number."""
        first = chunks[0]
        loose = "[^A-Z0-9]*".join(map(re.escape, first))
        rest = self.raw[re.match(loose, self.raw).end():] if re.match(loose, self.raw) else ""
        if not (first[-1].isdigit() and rest[:1].isdigit()):
            return True
        # Digits may follow a name only when they are the resistance code, the only one there is.
        value = re.match(VALUE_CODE, rest)
        return bool(value) and not rest[value.end():][:1].isdigit() and not re.search(VALUE_CODE, rest[value.end():])

    def learn(self, codes, reading):
        """Take in how the part number splits. What the datasheet's own list of codes says comes first."""
        self.codes, self.reading = dict(codes), reading
        if reading:
            self.codes["resistance_value_code"] = reading.value
            self.codes["tolerance_code"] = reading.pick("is_tolerance")[1].code
        self.size_labels = self._size_labels()

    def _size_labels(self):
        """Rows labelled only by the size code, as dimension tables often are."""
        size = self.codes["size_code"]
        wanted = {size, size + self.codes["number_of_resistors_code"], self.codes["series_code"] + size}
        wanted = {w for w in wanted if len(w) >= 2 and w in self.number}
        found = []
        for cell in self.tables.cells:
            if cell.ruled and len(cell.text) <= 40 and cell not in self.labels:
                names = ["".join(n) for n in names_in(cell.text)]
                if names and names[0] in wanted:
                    found.append(cell)
        return found

    def lines(self, labels):
        """Every value in the rows of these labels. Each remembers its label."""
        seen, found = set(), []
        for label in labels:
            for entry in entries(self.tables, label)[1]:
                key = (entry.cell.page, entry.cell.rect)
                if key not in seen and len(entry.cell.text) < 200:
                    seen.add(key)
                    found.append(entry)
        return found


def cell_source(entry, where):
    cell, label = entry.cell, " ".join(entry.label.text.split())
    boxes = [cell.box, entry.label.box] + [h.box for h in entry.headings if len(h.text) < 80]
    return Source(cell.page, f'{where}, "{label}", "{entry.heading}"', " ".join(cell.text.split()), boxes)


# ---------------------------------------------------------------- reading values

def ohms(text):
    """'10k', '1.02MΩ', '1R0', '1 megohm', '50mΩ' -> ohms, or None."""
    text = text.strip()
    small = re.fullmatch(r"([\d.]+)\s*m(?:Ω|ohms?)", text)      # a small m is milli, a capital M is mega
    if small:
        return float(small[1]) / 1000 if small[1].count(".") < 2 and small[1] != "." else None
    m = re.fullmatch(r"([\d.]+)\s*(k|meg|m|r)?\s*(?:Ω|ohms?)?", text, re.I)
    if m and m[1].count(".") < 2 and m[1] != ".":
        return float(m[1]) * {"": 1, "r": 1, "k": 1e3, "m": 1e6, "meg": 1e6}[(m[2] or "").lower()]
    return units.decode_rkm(text)


def ranges(text, heading=""):
    """Resistance ranges in a cell as (low, high): '10Ω - 1MΩ', '1≤R<10', '1R0 – 10M'."""
    one = r"(\d+(?:\.\d+)?\s*(?:meg|[kmr])?\d*\s*(?:Ω|ohms?)?)"
    between = r"\s*([-–—~〜～]|to|[<≤]\s*R\s*[<≤])\s*"
    milli = re.search(r"\bm(Ω|ohm)|milli-?ohm", clean(heading))
    found = []
    for m in re.finditer(r"(?<![\d.±+-])" + one + between + one + r"(?![\d.])", clean(text), re.I):
        low, high = ohms(m[1]), ohms(m[3])
        if low is None or high is None or low > high:
            continue
        if milli and not re.search(r"[a-zΩ]", m[1] + m[3], re.I):
            low, high = low / 1000, high / 1000
        # "1 < R < 10" leaves out 1 and 10 themselves.
        found.append((low * (1 + 1e-9) if m[2].startswith("<") else low,
                      high * (1 - 1e-9) if m[2].endswith("<") else high))
    return found


def listed_ranges(lines):
    """[(entry, (low, high))] for the resistance ranges in these rows."""
    return [(e, r) for e in lines if re.search(r"resist|range|ohm|Ω", e.heading + clean(e.cell.text), re.I)
            and not re.search(r"dimension", e.heading, re.I)
            and (re.search(r"range", e.heading, re.I) or not re.search(r"toler.*%$", e.heading, re.I))
            for r in ranges(e.cell.text, e.heading)]


def for_this_value(found, lines, value):
    """Leave out entries whose row is only for other resistances, if another row is for this one."""
    if not value:
        return found
    listed = listed_ranges(lines)

    def fits(entry):
        mine = [low <= value <= high for e, (low, high) in listed if same_row(e, entry)]
        return any(mine) if mine else None

    if not any(low <= value <= high for _, (low, high) in listed):
        return found
    return [e for e in found if fits(e) is not False]


def volts(text, number):
    """Volts in a cell. Understands '50 V (25 V for CAY16-J8)'."""
    text = clean(text)
    for value, names in re.findall(r"\(\s*([\d.]+)\s*V\s*(?:for|:)\s*([^)]+)\)", text, re.I):
        if any(match(n, number) for n in names_in(names)):
            return float(value)
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(k?V)?(?:DC|AC)?\s*", re.sub(r"\([^)]*\)", "", text), re.I)
    return float(m[1]) * (1000 if (m[2] or "").lower() == "kv" else 1) if m else None


def watts(text, heading):
    """Watts in a cell such as '0.1W', '1/16W (.063W)', '0.063/Element' under 'Rated power (W)'."""
    text = re.sub(r"\(\s*([\d.]+\s*W?|(?![^)]*(package|total))[A-Za-z ]+)\s*\)", "", clean(text))
    text = re.sub(r"\(\s*[\d.]+\s*W\s*(/|per)?\s*(package|total)\s*\)", "", text, flags=re.I)   # its own unit
    text = re.sub(r"^\s*(\d+)\.\s+(\d+)(?=\s*W?\s*$)", r"\1.\2", text)      # "0. 25", with a stray space
    m = re.fullmatch(r"\s*(\d+\s*/\s*\d+|\d*\.?\d+)\s*(m?W)?\s*(?:/\s*(?:element|resistor|chip))?\s*", text, re.I)
    if not m:
        return None
    milli = (m[2] or "").lower() == "mw" or (not m[2] and re.search(r"\bmW\b", heading))
    if not m[2] and not milli and not re.search(r"\bW\b|(?i:watt)", heading):
        return None
    return units.watts(m[1]) / (1000 if milli else 1)


def power_name(value):
    """0.063 -> 1/16W, because 1/16 rounds to 0.063. 0.4 stays 0.4W."""
    digits = len(f"{value:g}".partition(".")[2])
    for exact, name in NAMED_POWER.items():
        rounded = math.floor(exact * 10 ** digits + 0.5) / 10 ** digits
        if abs(exact - value) < 1e-9 or (digits >= 2 and abs(rounded - value) < 1e-9):
            return name
    return f"{value:g}W"


def decode_value(code):
    """Ohms from a value code: 103, 1002, 4R7, 10K. None when it cannot be read."""
    if re.fullmatch(r"0+", code):
        return 0.0
    if re.fullmatch(r"\d{3,4}", code):
        return float(code[:-1]) * 10 ** int(code[-1])
    return units.decode_rkm(code)


def find_text(ds, pattern):
    """(line, match) for page text matching a pattern, with symbol-font letters repaired."""
    regex = re.compile(pattern, re.I)
    return [(line, m) for line in ds.lines for m in [regex.search(clean(line.text))] if m]


# ---------------------------------------------------------------- one function per field

def out_of_scope(ds):
    """The title line that says this is a part type the tool does not cover."""
    first = [l for l in ds.lines if l.page == 1 and re.search(r"[A-Za-z]{4}", l.text)]
    large = sorted({round(l.size, 1) for l in first}, reverse=True)[:3]
    return next((l for l in first if round(l.size, 1) in large
                 and re.search(OUT_OF_SCOPE, clean(l.text), re.I)), None)


def series_heading(ds, page, y):
    """The series named by the nearest heading above a spot, such as "MCR series features"."""
    best = None
    for line in ds.on(page):
        m = re.search(r"\b([A-Z][A-Z0-9-]{1,9})\s+[Ss](eries|ERIES)\b", clean(line.text))
        if m and len(line.text) < 45 and "," not in line.text and line.box[1] <= y + 1:
            if best is None or line.box[1] > best[0]:
                best = (line.box[1], m[1])
    return best[1] if best else None


def names_series(ds, part):
    """Is the part's series printed in the datasheet? Matters when only its size code was matched."""
    series = plain(part.codes["series_code"])
    letters = re.match(r"[A-Z]+", part.raw)
    if not series or not letters or not part.number.startswith(series):
        return False
    words = {plain(w) for l in ds.lines for w in re.split(r"[\s,;/()]+", clean(l.text).upper())}
    return any(w.startswith(series) for w in words) and \
        any(re.match(letters[0] + r"(?![A-Z])", w) for w in words)


def sizes_are_enough(ds, part):
    """May ratings be read from rows labelled only by body size, "0603"?

    Yes when the part number is the series, then that size, and it is the only series the datasheet names.
    CRGCQ is not CRG: its ratings can differ."""
    series, size = plain(part.codes["series_code"]), part.codes["size_code"]
    if not series or size not in ordering.SIZES or not part.number.startswith(series + size) or not codes_fit(part):
        return False
    named = {m[1] for l in ds.lines
             for m in re.finditer(r"\b([A-Z][A-Z0-9-]{1,9})\s+[Ss](?:eries|ERIES)\b", clean(l.text))}
    named = {plain(n) for n in named if not re.fullmatch(r"E\d{1,3}", n)}      # E24 and E96 are value series
    return named == {series}


def type_field(ds, part, lines, f):
    # The series is the one named above the part's ratings, not above a shared packaging table.
    rated = [e.label for e in lines if re.search(r"volt|power|watt", e.heading, re.I)] or part.labels
    here = {series_heading(ds, l.page, l.box[1]) for l in rated} - {None}
    kept, other = [], []
    for page, lines, text in ds.phrase(FILM):
        series = series_heading(ds, page, lines[0].box[1])
        # "MCR series: thick film" says nothing about a part listed under "MCRS series".
        elsewhere = series and any(series != h for h in here)
        (other if elsewhere else kept).append(Source(page, "text", text, [l.box for l in lines]))
    if not kept and not other:
        loose = [c for c in part.tables.cells if re.fullmatch(r"resistive\s+film", c.text, re.I)]
        pairs = [(a, b) for a in part.tables.cells for b in part.tables.cells
                 if a.page == b.page and a.text.lower() == "resistive" and b.text.lower() == "film"
                 and abs(a.box[0] - b.box[0]) < 15 and 0 < b.box[1] - a.box[1] < 15]
        kept = [Source(c.page, "drawing label", " ".join(c.text.split()), [c.box]) for c in loose]
        kept += [Source(a.page, "drawing label", f"{a.text} {b.text}", [a.box, b.box]) for a, b in pairs]
    clash = find_text(ds, r"metal[- ](strip|plate|foil|alloy)|wire[- ]?wound")
    if kept and clash:
        f.status, f.sources = CHECK, kept[:1] + [clash[0][0].source("text")]
        f.candidates = [Candidate("FLM", f'"{kept[0].quote}"'), Candidate("MTL", "metal strip, foil or plate"),
                        Candidate("WW", "wirewound")]
        f.how = "The datasheet uses wording for more than one type."
    elif kept:
        f.value, f.status, f.sources = "FLM", OK, kept[:3]
        f.how = f'The datasheet says "{kept[0].quote}", which your format writes as FLM.'
    elif other:
        f.status, f.sources = CHECK, other[:2]
        f.candidates = [Candidate("FLM", f'"{other[0].quote}" is said of another series in this datasheet')]
        f.how = "The film wording belongs to a different series, so it does not settle this part."
    else:
        f.how = "The datasheet never says film, metal strip or wirewound."


def tolerance_field(ds, part, f):
    """Returns the tolerance as text once the letter's meaning is found."""
    letter = part.codes["tolerance_code"]
    if not re.fullmatch(r"[A-Z]", letter):
        f.how = "The tolerance letter could not be picked out of the part number."
        return None
    if not codes_fit(part):
        f.how = "The tolerance letter could not be picked out of the part number with certainty."
        return None
    if part.reading:
        group, code = part.reading.pick("is_tolerance")
        m = re.match(r"±?\s*([\d.]+)\s*%", code.meaning)
        if m:
            f.value, f.status, f.sources = f"{float(m[1]):g}%", OK, [code.source]
            f.how = (f'Letter "{letter}" in the part number means ±{f.value}. The datasheet\'s list of codes '
                     f"explains every character: {explained(part.reading)}.")
            return f.value
    rivals = tolerance_rivals(ds, part)
    if rivals:
        f.status = CHECK
        choices = {v: l for x in [letter, *sorted(rivals)] for v, l in letter_meanings(ds, x).items()}
        f.candidates = [Candidate(v, f'"{s[0].quote[:40]}" on p.{s[0].page}') for v, s in choices.items()]
        f.sources = [s[0] for s in choices.values()]
        f.how = "More than one letter in the part number could be the tolerance, and nothing settles which."
        return None
    found = letter_meanings(ds, letter)
    if len(found) == 1:
        value, sources = next(iter(found.items()))
        f.value, f.status, f.sources = value, OK, sources[:2]
        f.how = f'Letter "{letter}" in the part number means ±{value}.'
        return value
    if found:
        f.status = CHECK
        f.candidates = [Candidate(v, f"p.{s[0].page}") for v, s in found.items()]
        f.sources = [s[0] for s in found.values()]
        f.how = f'The datasheet gives letter "{letter}" more than one meaning.'
    else:
        f.how = f'The datasheet text does not say what tolerance letter "{letter}" means.'
    return None


def tolerance_rivals(ds, part):
    """Other letters near the value that the datasheet also lists as a tolerance."""
    return {x for _, x in possible_codes(part.raw, len(part.name[0]) or 2)
            if x != part.codes["tolerance_code"] and letter_meanings(ds, x)}


def explained(reading):
    return ", ".join(f"{c.code} = {c.meaning[:30]}" for _, c in reading.codes if c and c.code)


def codes_fit(part):
    """Do the AI's value, tolerance and count codes sit in the part number without overlapping?"""
    if part.reading:
        return True
    rest = after_name(part)
    value, letter = plain(part.codes["resistance_value_code"]), part.codes["tolerance_code"]
    if len(value) < 3 or rest.count(value) != 1 or not letter:
        return False
    at = rest.find(value)
    before, after = rest[:at], rest[at + len(value):]
    if value.isdigit() and (before[-1:].isdigit() or before[-1:] == "R" or after[:1] in ("R", "M") or
                            (after[:1] == "K" and letter != "K") or
                            (after[:1].isdigit() and not part.codes["number_of_resistors_code"])):
        return False        # cut out of a longer number
    return letter in before[-3:] or letter in after[:2]


def worked_example(ds, length):
    """A line such as "8252 = 82.5k ohms" that proves how codes of this length are read."""
    found = []
    side = r"([\w.]+(?:\s*(?:Ω|ohms?|[kKM]Ω))?)"
    for line in ds.lines:
        for left, right in re.findall(side + r"\s*[=:]\s*" + side, clean(line.text)):
            for code, value in ((left, right), (right, left)):
                given = ohms(value)
                if re.fullmatch(rf"\d{{{length}}}", code.strip()) and given and not code.strip().endswith("0") \
                        and abs(given - decode_value(code.strip())) < 1e-6 * given:
                    found.append(line)
    return found


def mark_example(tables, mark):
    """A printed example that proves R, K or M marks the decimal point: "1K ohm (1000Ω) 1K0"."""
    codes = rf"(?<![A-Z0-9.])(?=[0-9R]*{mark})(\d{{1,3}}[RKM]\d{{0,3}}|R\d{{2,3}})(?![A-Z0-9Ω])(?!\s*(?:Ω|ohm))"
    for cell in tables.cells:
        if not cell.ruled or mark not in cell.text:
            continue
        beside = [c for c in tables.table(cell) if c is not cell and abs(c.cy - cell.cy) < 4]
        for line in cell.text.split("\n"):
            for text in [line] + [f"{line} {' '.join(c.text.split())}" for c in beside]:
                text = clean(text)
                for code in re.finditer(codes, text):
                    for value in re.finditer(r"(?<![\w.])([\d.]+\s*(?:k|M|meg)?)\s*(?:Ω|ohms?)", text):
                        if ohms(value[1]) == decode_value(code[1]):
                            return Source(cell.page, "example of the resistance code", text, [cell.box])
    return None


def after_name(part):
    """The part number after the part's name. Without a row of its own, that is its series and size: "ABC" + "0603"."""
    size = part.codes["size_code"] if part.codes["size_code"] in ordering.SIZES else ""
    name = part.name[0] or (size and plain(part.codes["series_code"]) + size)
    return part.number[len(name):] if name and part.number.startswith(name) else part.number


def jumper_code(part):
    """The code in this part number that the datasheet's own list calls a jumper: "JP = Chip jumper", "0 = 0Ω"."""
    rest = after_name(part)
    if rest == part.number or re.search(VALUE_CODE, rest):
        return None             # a part with a resistance code is read by that code
    for group in ordering.groups(part.tables):
        for c in group.codes:
            if c.code and re.match(r"(chip |zero[- ]ohm |0\s*Ω )?jumper|zero[- ]ohm|0\s*(Ω|ohm)", c.meaning, re.I) and (
                    re.fullmatch(rf".*[A-Z]{c.code}", rest) if c.code.isdigit() else rest.startswith(c.code)):
                return c
    return None


def resistance_field(ds, part, f):
    """Returns ohms once the code and the rule for reading it are both confirmed."""
    code, letter = plain(part.codes["resistance_value_code"]), part.codes["tolerance_code"]
    jumper = jumper_code(part)
    if jumper:
        f.value, f.status, f.sources = "0R", OK, [jumper.source]
        f.how = f'"{jumper.code}" in the part number is the code for a jumper: "{jumper.source.quote}".'
        return 0.0
    if not codes_fit(part):
        f.how = "The resistance code could not be picked out of the part number with certainty."
        return None
    if code.isdigit() and letter == "K" and not part.reading and f"{code}K" in part.number \
            and tolerance_rivals(ds, part):
        f.status, f.how = CHECK, f'"{code}K" could be {code}k, or the code {code} with a 10% tolerance.'
        f.candidates = [Candidate(units.format_resistance(float(code) * 1000), f'"{code}K" read as one code'),
                        Candidate(units.format_resistance(decode_value(code)), f'"{code}", with K as the tolerance')]
        return None
    lines_with = lambda pattern: [l for l, _ in find_text(ds, pattern)]
    if not re.fullmatch(r"0+", code):
        dummy = [l for l in lines_with(rf"(?<![A-Z0-9]){code}{letter}?(?![A-Z0-9])")
                 if re.search(r"jumper|zero[- ]ohm", clean(l.text), re.I)]
        if dummy:
            f.value, f.status, f.sources = "0R", OK, [dummy[0].source("jumper code")]
            f.how = f'The datasheet uses "{code}" as the code for a zero-ohm jumper.'
            return 0.0
    value = decode_value(code)
    if value is None:
        f.how = f'"{code}" is not a resistance code the tool can read.'
        return None
    f.value = units.format_resistance(value)
    if value == 0:
        rule = [l for l in lines_with(rf"(?<!\d){code}(?!\d)")
                if re.search(r"jumper|zero|\b0\s*Ω", clean(l.text), re.I)] or lines_with(r"jumper")
        f.how = f'"{code}" is the code for a zero-ohm jumper.'
    elif re.search(r"[RKM]", code):
        mark = re.search(r"[RKM]", code)[0]
        stated = {"R": r"[“\"'’]R[”\"'’]|\bR\b.*(decimal|ohm)", "K": r"\bK\s*=|kilo", "M": r"\bM\s*=|mega"}[mark]
        rule = lines_with(stated) or lines_with(rf"=\s*\d*{mark}\d+|\d+{mark}\d*\s*[=:]")
        f.how = f'"{code}" in the part number is {value:g} Ω: {mark} marks the decimal point.'
    else:
        count = {3: r"\b(two|2|3|three)", 4: r"\b(three|3|4|four)"}[len(code)]
        rule = worked_example(ds, len(code)) or lines_with(count + r"[- ]*(significant|digits?|sig\b)") \
            or lines_with(count + r".{0,30}(digit|significant|figure)")
        f.how = f'"{code}" is {code[:-1]} followed by {code[-1]} zeros: {value:g} Ω.'
    marked = re.search(r"[RKM]", code)
    example = mark_example(part.tables, marked[0]) if marked and value and not rule else None
    if not rule and not example:
        f.status = CHECK
        f.how += " The datasheet text does not state this rule."
        f.candidates = [Candidate(f.value, "usual meaning of the code, not confirmed here")]
        return value
    f.status, f.sources = OK, [example or rule[0].source("rule for the resistance code")]
    if value and not units.in_series(value, "E24/E96"):
        f.status = CHECK
        f.candidates = [Candidate(f.value, "as written in the part number")]
        f.how += " It is not a standard E24 or E96 value. Check the part number."
    return value


def fits_part(entry, lines, value, tolerance):
    """Does this rating line up with a resistance range, at this tolerance, that holds the value?"""
    if not value or not tolerance:
        return False
    percent = rf"(?<![\d.]){re.escape(tolerance.rstrip('%'))}\s*%"
    level = lambda l: same_row(entry, l)
    for line in filter(level, lines):
        if not any(low <= value <= high for low, high in ranges(line.cell.text, line.heading)):
            continue
        heading = clean(line.heading)
        if "%" in heading:
            if re.search(percent, heading):
                return True
            continue
        beside = [l for l in lines if same_row(l, line)
                  and re.search(r"toler", l.heading, re.I) and "%" in l.cell.text]
        if not beside or any(re.search(percent, clean(b.cell.text)) for b in beside):
            return True
    return False


WORDING = {
    "voltage": (r"volt|\bRCWV\b|\bLEV\b",
                r"over[-\s]*load|proof|withstand|dielectric|insulation|pulse|surge|test|noise|coefficient"),
    "power": (r"power|dissipation|watt", r"over[-\s]*load|pulse|surge|package|total"),
}


def reads(kind, number):
    """How a cell, or a piece of its text, is read and written for this kind of rating."""
    if kind == "voltage":
        return lambda e, text=None: volts(text or e.cell.text, number), units.format_volts
    return lambda e, text=None: watts(text or e.cell.text, clean(e.heading)), power_name


def rating_cells(lines, kind, number):
    """([(value, entry)] under a heading of this kind, [entries there that could not be read])."""
    good, bad = WORDING[kind]
    read, _ = reads(kind, number)
    found, unread = [], []
    for e in lines:
        heading = clean(e.heading)
        if not re.search(good, heading, re.I) or re.search(bad, heading, re.I):
            continue
        if re.fullmatch(r"(please )?(refer|see)( to)?( (section|clause|item|para\w*))?\s*\d+(\.\d+)+\W*",
                        " ".join(clean(e.cell.text).split()), re.I):
            continue            # "Refer 5.2" points to a section of the datasheet, it is not a rating
        value = read(e)
        if value is not None:
            found.append((value, e))
        elif re.search(r"\d", e.cell.text) and not re.search(
                r"\d\s*m?A\b|jumper|[√Ω%°]|ohm|ppm", clean(e.cell.text), re.I):
            unread.append(e)
    # "0.125, 0.1" adds nothing when both values were already found in rows of their own.
    known = {v for v, _ in found}
    adds = lambda e: any(read(e, piece) not in known for piece in re.split(r"[,;\n]", e.cell.text))
    return found, [e for e in unread if adds(e)]


def same_row(a, b):
    return a.label is b.label and (a is b or in_line(a.cell, b.cell, a.axis))


def narrow(tables, part, lines, f):
    """Leave out tables and rows that the part number says are for another variant.

    Returns (lines, the power the part number asks for or None, why power and voltage stay open)."""
    if not part.reading:
        groups = [g for g in ordering.groups(tables) if g.is_power]
        if groups:
            return lines, None, ("The datasheet lists power codes, and the tool could not tell for certain "
                                 "which one is in this part number.")
        return lines, None, ""
    # "L: Standard" in the part number, and a table called "Standard Electrical Specifications".
    ours, others = set(), set()
    for label in {id(e.label): e.label for e in lines}.values():
        heading = title(tables, label)
        for group, code in part.reading.codes if heading else []:
            if group.is_packing or group.is_tolerance or not code:
                continue
            chosen = ordering.title_choices(clean(heading.text), group)
            if chosen:
                (ours if any(c.code == code.code for c in chosen) else others).add(id(label))
    kept = [e for e in lines if id(e.label) in ours - others] or [e for e in lines if id(e.label) not in others]
    group, code = part.reading.pick("is_power")
    if not group or not code or not code.code:
        return kept, None, ""
    number = re.match(r"[\d./\s]+", code.meaning)
    wanted = units.watts(number[0])
    # The power code is more exact than a table title, so look for it in every table.
    for choice in (kept, lines):
        rows = [e for v, e in rating_cells(choice, "power", part.number)[0] if abs(v - wanted) < 0.02 * wanted]
        if rows:
            return [e for e in choice if any(same_row(e, r) for r in rows)], (wanted, code), ""
    f["power"].candidates = [Candidate(power_name(wanted), f'"{code.source.quote}" in the list of codes')]
    f["power"].sources, f["power"].status = [code.source], CHECK
    return kept, None, f"The part number asks for {power_name(wanted)}, but no row for this part lists that."


def rating(part, lines, picks, kind, value, tolerance, f, wanted=None, open_question=""):
    """Voltage or power. The wording and the AI must settle on the same value."""
    read, show = reads(kind, part.number)
    found, unread = rating_cells(lines, kind, part.number)
    listed = found
    right = {id(e) for e in for_this_value([e for _, e in found] + unread, lines, value)}
    found, unread = [(v, e) for v, e in found if id(e) in right], [e for e in unread if id(e) in right]
    if not found:
        f.how = f"No {kind} was found in this part's table rows." + (f" {open_question}" if open_question else "")
        return None
    why, rows = "", [e for _, e in listed]
    if len({show(n) for n, _ in found}) == 1 < len({show(n) for n, _ in listed}):
        why = " Several ratings are listed. This one is in the row for the part's resistance."
    elif len({show(n) for n, _ in found}) > 1:
        fitting = [(n, e) for n, e in found if fits_part(e, lines, value, tolerance)]
        if len({show(n) for n, _ in fitting}) != 1 or unread or open_question:
            f.status = CHECK
            f.sources = [cell_source(e, "table row") for _, e in found[:4]]
            f.candidates = list({show(n): Candidate(show(n), e.heading[:80]) for n, e in found}.values())
            f.how = open_question or (f"The datasheet lists more than one {kind} for this part, "
                                      "and the part number does not choose.")
            return None
        found = fitting
        why = " Several ratings are listed. This one lines up with the part's resistance and tolerance."
    number, entry = found[0]
    f.value, f.sources = show(number), [cell_source(e, "table row") for _, e in found[:3]]
    f.how = f'Table row "{" ".join(entry.label.text.split())}", under "{clean(entry.heading)}".' + why
    picked = picks.get(kind)
    theirs = read(picked) if picked else None
    # Where several values are listed, a different choice is accepted only within the same table.
    nearby = why and picked in rows and picked.label is entry.label
    if wanted and kind == "power":
        f.status = OK
        f.sources.append(wanted[1].source)
        f.how += f' The part number asks for it too: "{wanted[1].source.quote}".'
    elif theirs is not None and (show(theirs) == f.value or nearby):
        f.status = OK
    else:
        f.status = CHECK
        f.candidates = [Candidate(f.value, "found by its heading")]
        if theirs is not None and show(theirs) != f.value:
            f.candidates.append(Candidate(show(theirs), f"picked by the AI: {picked.heading[:60]}"))
        f.how += " The AI did not agree, so please confirm."
    doubt = open_question or (f'The same rows also hold "{" ".join(unread[0].cell.text.split())[:40]}", which the '
                              "tool could not read." if unread else "")
    if doubt and f.status == OK:
        f.status = CHECK
        f.candidates = [Candidate(f.value, "found by its heading")]
        f.how += f" {doubt} Please confirm."
    return entry


def millimetres(text):
    """The millimetre figure in a dimension cell; tolerances and inch figures are dropped."""
    text = re.sub(r"(±|\+\s*/\s*-|[+-])\s*\.?\d[\d.]*", " ", clean(text).replace("−", "-"))
    numbers = [float(n) for n in re.findall(r"(?<![\d.])(?:\d+\.?\d*|\.\d+)(?![\d.])", text)]
    for a in numbers:
        for b in numbers:
            if a and abs(a * 25.4 - b) < 0.06 * b:
                return b
    return numbers[0] if len(numbers) == 1 else None


def chip_size(length, width):
    for metric, (l, w) in METRIC.items():
        if abs(l - length) <= min(0.15, 0.1 * l) + 1e-6 and abs(w - width) <= min(0.12, 0.15 * w) + 1e-6:
            return metric
    return None


def body(lines, picks):
    """(length line, width line, length, width, marked L and W in print?) or None."""
    options = []
    # A "W" beside "Power rating" is watts, and a tape or a land pattern has an L and W of its own.
    other = r"\b(power|rating|volt|watt|tape|reel|carrier|pitch|land|pad)"      # not "derating"
    def title(e):
        if re.search(other, clean(e.heading), re.I):
            return ""
        named = [clean(h.text).upper() for h in e.headings
                 if not re.fullmatch(r"\W*(mm|inch(es)?|unit)\W*", h.text, re.I)]
        return named[-1] if named else ""

    for length in lines:
        marked_l = bool(re.match(r"L\b|LENGTH", title(length)))
        if not marked_l and picks.get("length") is not length:
            continue
        for width in lines:
            marked_w = bool(re.match(r"W\b|WIDTH", title(width)))
            if width is length or width.label is not length.label or \
                    not (marked_w or picks.get("width") is width):
                continue
            l, w = millimetres(length.cell.text), millimetres(width.cell.text)
            if l and w:
                options.append((not (marked_l and marked_w), len(options), length, width, l, w))
    if not options:
        return None
    unsure, _, length, width, l, w = min(options, key=lambda o: o[:2])
    return length, width, l, w, not unsure


def size_field(part, lines, picks, f, is_array):
    found = body(lines, picks)
    name, dims = None, []
    if found:
        length, width, l, w, marked = found
        name = chip_size(l, w)
        dims = [cell_source(length, "dimension table"), cell_source(width, "dimension table")]
    if is_array:
        if not found or not marked:
            f.how = "The length and width of the whole package were not found, so its size is not settled."
            if found:
                f.status, f.sources = CHECK, dims
                f.candidates = [Candidate(name or "SMT", f"if {l:g} x {w:g} mm is the whole package")]
                f.how = ("The AI picked these as the package length and width, but the table does not label them "
                         "L and W. Please check the drawing.")
            return
        f.value, f.status, f.sources = name or "SMT", OK, dims
        f.how = f"The whole package is {l:g} x {w:g} mm" + (
            f", the standard size {name}." if name else ", which is no standard chip size, so your format uses SMT.")
        return
    # Size names in print: "1608" beside "0603" in the part's row, or in its own label.
    cells = part.labels + part.size_labels
    cells += [e.cell for e in lines if re.search(r"size|inch|mm|eia|case", e.heading, re.I) and len(e.cell.text) < 30]
    # A label can name several parts, "RC1005 RC1608". Only this part's own name says something about it.
    other_part = lambda word: re.match(r"[A-Z]+-?\d", word) and not part.number.startswith(plain(word))
    printed = {}
    for cell in cells:
        words = [w for w in re.split(r"[\s,;]+", clean(cell.text)) if not other_part(w)]
        for code in re.findall(r"(?<!\d)(0\d{4}|\d{4})(?!\d)", " ".join(words)):
            printed.setdefault(code, cell)
    listed = size_meaning(part)
    if listed:                  # "10 - 0805(2012)" in the datasheet's list of size codes
        for code in re.findall(r"(?<!\d)(0\d{4}|\d{4})(?!\d)", listed.meaning):
            printed.setdefault(code, Cell(listed.source.page, listed.source.boxes[0], listed.source.quote,
                                          listed.source.boxes))
    codes = set(printed) | set(re.findall(r"\d{5}|\d{4}", part.codes["size_code"]))
    pairs = {INCH[i] for i in codes & set(INCH) for m in codes if m != i and OTHER_NAMES.get(m, m) == INCH[i]}
    f.sources = [Source(c.page, "size code", " ".join(c.text.split()), [c.box])
                 for c in {id(c): c for c in printed.values()}.values()][:2] + dims
    inch_for = {i for i, m in INCH.items() if m == name}
    # The part's own row gives its body, and its own label or name gives the code for that body. Rows that
    # only share a size number, such as "0402" in inches for one series and in mm for another, add nothing.
    own = set(re.findall(r"\d{5}|\d{4}", part.codes["size_code"])) | {
        code for code, cell in printed.items() if any(cell is label for label in part.labels)}
    if found and marked and any(length.label is label for label in part.labels) and (inch_for | {name}) & own:
        pairs &= {name}
    if found and name and (name in codes or inch_for & codes) and pairs <= {name}:
        f.value, f.status = name, OK
        f.how = f"The size code and the body, {l:g} x {w:g} mm, both give metric size {name}."
    elif found and name and marked and not codes and any(length.label is label for label in part.labels):
        f.value, f.status = name, OK
        f.how = (f"The part's own row gives a body of {l:g} x {w:g} mm, the standard size {name}. "
                 "The datasheet prints no size name for it.")
    elif len(pairs) == 1 and (not name or name in pairs):
        f.value, f.status = next(iter(pairs)), OK
        f.how = f"The datasheet prints both the inch and metric names for this part: {', '.join(sorted(printed))}."
    else:
        options = pairs | ({name} if name else set()) | {INCH[c] for c in codes & set(INCH)}
        if options:
            f.status = CHECK
            f.candidates = [Candidate(o, "possible size, not confirmed two ways") for o in sorted(options)]
            f.how = "The size code and the body dimensions could not be matched to one size."
        elif found:
            f.status, f.candidates = CHECK, [Candidate("SMT", f"the body is {l:g} x {w:g} mm, no standard chip size")]
            f.how = f"The body is {l:g} x {w:g} mm, which is no standard chip size. Your format would use SMT."
        else:
            f.how = "No size code or body dimensions were found for this part."
    if f.status == OK and f.value not in codes and set(OTHER_NAMES) & codes:
        f.how += f" Your library uses {f.value} for this size."


def size_meaning(part):
    """What the datasheet's list of size codes says about this part: "34 - 0603*4", straight after the letters."""
    fits = [c for g in ordering.groups(part.tables) if g.is_size for c in g.codes
            if c.code and re.match(rf"[A-Z]+[^A-Z0-9]*{c.code}(?!\d)", part.raw)]
    return fits[0] if len({c.meaning for c in fits}) == 1 else None


def count_in_name(ds, part):
    """(count, sources) when the type column says the name holds the number of elements, as in "RAVF324D".

    The digit must also be a number of resistors that the datasheet offers: "4 Resistors / 8 Terminations"."""
    for label in part.labels:
        digit = re.search(r"([2-9])[A-Z]?$", plain(label.text))
        heads = [c for c in part.tables.table(label) if c.cy < label.cy and abs(c.cx - label.cx) < 10
                 and re.search(r"(number|no\.?|#)\s*of\s*(resistor|element)", clean(c.text), re.I)]
        said = find_text(ds, rf"(?<![\d.]){digit[1]}\s+(isolated\s+)?(resistors|elements)\b") if digit else []
        if heads and said:
            row = Source(label.page, "table row", " ".join(label.text.split()), [label.box, heads[-1].box])
            return int(digit[1]), [row, said[0][0].source("number of resistors")]
    return None


def array_field(ds, part, lines, f):
    """Returns True for an array, False for a single resistor, None when it is not clear."""
    mentions = [l for l, _ in find_text(ds, ARRAY)]
    counts, stated = {}, set()      # stated: counts the datasheet names as a number of resistors
    listed = size_meaning(part)
    m = re.match(r"\d{4,5}\s*[xX×*]\s*(\d{1,2})(?!\d)", listed.meaning) if listed else None
    if m:
        counts[int(m[1])] = listed.source
        stated.add(int(m[1]))
    for cell in part.labels + part.size_labels + [e.cell for e in lines if len(e.cell.text) < 40]:
        for m in re.finditer(r"(?<!\d)\d{4}\s*[xX×*]\s*(\d{1,2})(?!\d)", clean(cell.text)):
            counts.setdefault(int(m[1]), Source(cell.page, "size and count", " ".join(cell.text.split()), [cell.box]))
    for entry in lines:
        m = re.fullmatch(r"\s*(\d{1,2})\s*", clean(entry.cell.text))
        if m and re.search(r"(number|no\.?|qty|#)\s*of\s*(resistor|element)|^(#\s*)?(elements?|resistors?)$",
                           clean(entry.heading), re.I):
            counts.setdefault(int(m[1]), cell_source(entry, "table row"))
            stated.add(int(m[1]))
    for group, c in part.reading.codes if part.reading else []:
        m = re.match(r"(\d{1,2})\s*(isolated\s+)?(resistors?|elements?|pieces|circuits)\b", c.meaning if c else "", re.I)
        if m and not group.is_packing:
            counts.setdefault(int(m[1]), c.source)
            stated.add(int(m[1]))
    code = part.codes["number_of_resistors_code"]
    if not code.isdigit():
        # The digit straight after the value and tolerance, if the datasheet lists it as a count below.
        ending = plain(part.codes["resistance_value_code"]) + part.codes["tolerance_code"]
        after = re.search(re.escape(ending) + r"(\d)(?!\d)", part.number) if len(ending) > 3 else None
        code = after[1] if after else ""
    if re.fullmatch(r"[1-9]\d?", code):
        for line, _ in find_text(ds, rf"(?<!\d){code}\s*[=:]\s*{code}\s+(isolated\s+)?(resistor|element)"):
            counts.setdefault(int(code), line.source("ordering code"))
    named = count_in_name(ds, part) if not counts else None
    if named:
        f.value, f.status, f.sources = f"A-{named[0]}", OK, named[1]
        f.how = (f'The name "{f.sources[0].quote}" holds the number of elements, as its column says, and the datasheet '
                 f"offers {named[0]} resistors.")
        return True
    if not mentions and not counts:
        f.status = NA
        f.how = f"Left out. Searched all {ds.page_count} pages for array or network and found neither."
        return False
    if len(counts) == 1:
        count, source = next(iter(counts.items()))
        f.value, f.status, f.sources = f"A-{count}", OK, [source]
        f.how = f"The datasheet gives {count} resistors for this part."
        if count not in (2, 4, 8) or (code.isdigit() and int(code) != count and count not in stated):
            f.status = CHECK
            f.candidates = [Candidate(f.value, "please confirm the number of resistors")]
            f.how += " That is an unusual count, or does not match the part number. Please confirm."
        return True
    if counts:
        f.status, f.sources = CHECK, list(counts.values())[:3]
        f.candidates = [Candidate(f"A-{n}", "listed for this part") for n in sorted(counts)]
        f.how = "More than one resistor count is listed."
        return True
    # In a catalogue, only the pages about this part count.
    pages = {c.page for c in part.labels}
    usual = sorted(l.size for l in ds.lines)[len(ds.lines) // 2]
    headline = [l for l in mentions if l.is_heading or (l.page == 1 and l.size >= 12)
                or (l.page in pages and l.size >= 1.5 * usual)]
    f.sources = [(headline or mentions)[0].source("text")]
    if not headline:
        f.status = NA
        f.how = ("Left out. Array or network appears only in small text, and neither a heading nor this "
                 "part's rows give a number of resistors.")
        return False
    f.status = CHECK
    f.candidates = [Candidate(f"A-{n}", f"array of {n}") for n in (2, 4, 8)]
    f.how = "The datasheet mentions arrays, but the number of resistors in this part was not found."
    return None


def check_range(lines, value, f):
    """Flag a resistance that the part's own rows do not offer."""
    if f.status != OK or not value:
        return
    listed = listed_ranges(lines)
    if listed and not any(low <= value <= high for _, (low, high) in listed):
        f.status = CHECK
        f.sources.append(cell_source(listed[0][0], "resistance range"))
        f.candidates = [Candidate(f.value, "as written in the part number")]
        f.how += " That is outside the resistance range listed for this part."


# ---------------------------------------------------------------- putting it together

_latest = {}


def tables_for(ds):
    """Table cells of the datasheet in use. Only the latest is kept in memory."""
    if _latest.get("data") is not ds.data:
        _latest.update(data=ds.data, tables=Tables(ds.data))
    return _latest["tables"]


def ask_person(f):
    """Until the reader is trusted, a value it settled is a suggestion for a person to confirm."""
    for field in f.values():
        if field.status == OK:
            field.status = CHECK
            field.candidates = [Candidate(field.value, "read from the datasheet, please check the source")]
            field.how += " Please confirm: the reader for this maker is still being tested."


def fill(ds, part_number, f, model=None):
    """Fill the fields for one part. Returns why it could not, or None."""
    if not ds.lines:
        return "This PDF has no readable text. It may be a scan."
    beyond = out_of_scope(ds)
    if beyond:
        return (f'Not supported. The datasheet says "{beyond.text}", and this tool covers only film chip '
                "resistors and arrays.")
    tables, model = tables_for(ds), model or MODEL
    if not any(c.ruled for c in tables.cells):
        return "No ruled tables were found in this PDF, so no value can be tied to this part."
    part = Part(tables, part_number)
    try:
        codes = split_number(ds, tables, part_number, model, part.name[0])
        part.learn(codes, ordering.read(tables, part.number, part.name[0]))
        if not part.labels and not part.size_labels:
            return f"No table row in this datasheet matches {part_number}. Is this the right datasheet?"
        if not part.labels and not names_series(ds, part):
            return f"This datasheet does not name the series of {part_number}. Is this the right datasheet?"
        lines = part.lines(part.labels)
        if not any(re.search(RATED, e.heading, re.I) for e in lines) and sizes_are_enough(ds, part):
            lines = part.lines(part.labels + part.size_labels)
        sizes = part.lines(part.labels + part.size_labels)
        rated, wanted, open_question = narrow(tables, part, lines, f)
        picks = pick_lines(rated, part_number, model)
        size_picks = picks if len(sizes) == len(rated) else pick_lines(sizes, part_number, model)
    except NoAI:
        return f"{NEEDS_AI} Start Ollama and install the model with: ollama pull {model}"
    type_field(ds, part, lines, f["type"])
    is_array = array_field(ds, part, sizes, f["array"])
    size_field(part, sizes, size_picks, f["size"], is_array is not False)
    value = resistance_field(ds, part, f["resistance"])
    if value == 0 and f["resistance"].status == OK:
        for key in ("tolerance", "voltage", "power"):
            f[key].status, f[key].how = NA, "Left out: this part is a zero-ohm jumper."
        current = [e for e in lines if re.search(r"rated current|jumper", e.heading + e.cell.text, re.I)
                   and re.search(r"\d\s*A\b|\bA$", e.cell.text + " " + e.heading)]
        if current:
            f["power"].sources = [cell_source(current[0], "jumper current")]
            amps = re.search(r"([\d.]+)\s*A\b", clean(current[0].cell.text)) or re.fullmatch(
                r"\s*([\d.]+)\s*", clean(current[0].cell.text))
            f["power"].detail = f"jumper, rated current {amps[1]} A" if amps else "jumper, see source for current"
        return None
    tolerance = tolerance_field(ds, part, f["tolerance"])
    rating(part, rated, picks, "voltage", value, tolerance, f["voltage"], wanted, open_question)
    chosen = rating(part, rated, picks, "power", value, tolerance, f["power"], wanted, open_question)
    if chosen and is_array is not False and not re.search(
            r"per\s*(resistor|element|chip)|/\s*(element|resistor)", clean(chosen.heading + " " + chosen.cell.text), re.I):
        power = f["power"]
        power.status = CHECK
        power.candidates = [Candidate(power.value, "does not say if this is per resistor or per package")]
        power.how += " The datasheet does not say whether this is per resistor or for the whole package."
    for key in ("voltage", "power"):
        if value is None and f[key].status == OK:       # it could be a jumper, which has neither
            f[key].status, f[key].candidates = CHECK, [Candidate(f[key].value, "if this part is not a jumper")]
            f[key].how += " The resistance could not be read from the part number, so please confirm."
    check_range(rated, value, f["resistance"])
    return None
