"""The ordering legend: what each character of a part number means, in the datasheet's own words.

Most datasheets list codes beside their meaning ("J: ±5%", "T = 1W"), one group per position, in
the same order as in the part number. Going through the groups in that order explains every
character, so a letter that means two things in two positions is read in the right one.
"""
import re
from dataclasses import dataclass

from . import units
from .model import Source
from .tables import clean

ENTRY = re.compile(r"^[^\w:=±(]*([A-Z0-9]{0,5})\s*[:=]\s*(\S.*)$")
SIZES = {"01005", *units.CHIP_SIZES, *(size[0] for size in units.CHIP_SIZES.values())}
# "F - ±1%", "J-±5%", "T- Paper Tape" or "34-0603*4", but not a range such as "10 - 1M"
DASHED = re.compile(r"^(?:([A-Z][A-Z0-9]{0,4})\s+[-–]\s+(\S.*)|([A-Z]{1,2})\s*[-–]\s*(±\s*[\d.]+\s*%.*)|"
                    r"([A-Z]{1,2})[-–]\s+(\S.*)|([A-Z0-9]{1,3})\s*[-–]\s*((?:" + "|".join(sorted(SIZES)) + r")\b.*))$")
VALUE = r"(?!0\d+[RKM])(?:\d{1,3}[RKM]\d{0,3}|R\d{1,3}|\d{4}|\d{3})"
PACKING = r"pack|tap(e|ing)|reel|bulk|terminat|marking|plat(e|ing)|solder|\bpcs"
IGNORED = {"the", "and", "for", "see", "code", "type", "of", "or"}


@dataclass
class Code:
    code: str
    meaning: str
    source: Source


@dataclass
class Group:
    heading: str
    codes: list
    page: int
    rect: tuple

    def find(self, code):
        return next((c for c in self.codes if c.code == code), None)

    def share(self, pattern):
        """Does this pattern fit at least half of the meanings?"""
        fits = sum(bool(re.search(pattern, c.meaning, re.I)) for c in self.codes)
        return fits > 0 and 2 * fits >= len(self.codes)

    @property
    def is_tolerance(self):
        return self.share(r"^±?\s*[\d.]+\s*%")

    @property
    def is_power(self):
        return len(self.codes) > 1 and self.share(r"^[\d./\s]+W\b")

    @property
    def is_value(self):
        return all(re.fullmatch(VALUE + "|0", c.code) for c in self.codes) and self.share(r"\d\s*[kKM]?(Ω|ohm)")

    @property
    def is_size(self):
        return all(re.match(rf"({'|'.join(SIZES)})\b", c.meaning) for c in self.codes)

    @property
    def is_packing(self):
        return bool(re.search(PACKING, self.heading, re.I)) or self.share(PACKING)


@dataclass
class Reading:
    """A part number taken apart: [(Group, Code or None)] and the characters of its value."""
    codes: list
    value: str

    def pick(self, kind):
        return next(((g, c) for g, c in self.codes if getattr(g, kind)), (None, None))


def _cells_with_codes(page):
    """(rect, [Code], heading cells allowed above) for every list of codes on a page."""
    found = []
    for cell in page.cells:
        if not cell.ruled:
            continue
        codes = _read(cell.text.split("\n"), page.number, cell.box)
        if codes:
            found.append((cell.rect, codes))
    loose = [c for c in page.cells if not c.ruled and (ENTRY.match(clean(c.text)) or DASHED.match(clean(c.text)))]
    while loose:                # lines under one another, starting or centred at the same place
        block = [loose.pop(0)]
        grew = True
        while grew:
            grew = False
            for c in loose:
                last = min(block, key=lambda b: abs(b.cy - c.cy))
                height = last.rect[3] - last.rect[1]
                level = abs(c.rect[0] - last.rect[0]) < 6 or abs(c.cx - last.cx) < 3
                if level and abs(c.cy - last.cy) < 2.2 * height:
                    block.append(c)
                    loose = [l for l in loose if l is not c]
                    grew = True
                    break
        block.sort(key=lambda c: c.cy)
        codes = [x for c in block for x in _read([c.text], page.number, c.box)]
        rect = (min(c.rect[0] for c in block), block[0].rect[1], max(c.rect[2] for c in block), block[-1].rect[3])
        if codes:
            found.append((rect, codes))
    found += _code_columns(page)
    return found + _bare_columns(page, found) + _size_lists(page)


def _read(lines, page, box):
    codes = []
    for line in lines:
        m = ENTRY.match(clean(line)) or DASHED.match(clean(line))
        if m:
            code, meaning = [g for g in m.groups() if g is not None]
            codes.append(Code(code, meaning.strip(), Source(page, "ordering code", " ".join(line.split()), [box])))
    return codes if any(c.code for c in codes) else []


def _code_columns(page):
    """Small tables with the code in one column and its meaning in the next."""
    found = []
    for head in page.cells:
        if not head.ruled or not re.fullmatch(r"(code|symbol)s?", clean(head.text), re.I):
            continue
        column = [c for c in page.cells if c.ruled and c.table == head.table and c.rect[1] >= head.rect[3] - 2
                  and abs(c.cx - head.cx) < 8 and re.fullmatch(r"[A-Z0-9]{1,4}", clean(c.text))]
        codes, boxes = [], []
        for cell in column:
            right = [c for c in page.cells if c.ruled and c.table == head.table and c.rect[0] >= cell.rect[2] - 2]
            beside = [c for c in right if abs(c.cy - cell.cy) < 4]
            if cell.rect[3] - cell.rect[1] > 1.8 * (head.rect[3] - head.rect[1]):
                # One code for several rows: its meaning is in the cells that touch it.
                beside = [c for c in right if c.rect[0] < cell.rect[2] + 3
                          and cell.rect[1] < c.cy < cell.rect[3]] or beside
            if beside:
                meaning = min(beside, key=lambda c: (round(c.rect[0]), c.rect[1]))
                text = " ".join(meaning.text.split())
                codes.append(Code(clean(cell.text), clean(text), Source(
                    page.number, "ordering code", f"{cell.text} {text}", [cell.box, meaning.box])))
                boxes += [cell.rect, meaning.rect]
        if codes:
            found.append(((min(b[0] for b in boxes), head.rect[1], max(b[2] for b in boxes),
                           max(b[3] for b in boxes)), codes))
    return found


def _bare_columns(page, found):
    """Two-column tables with a code and its meaning on every row, and no heading that says so."""
    lists = []
    for number in sorted({c.table for c in page.cells if c.ruled}):
        table = [c for c in page.cells if c.ruled and c.table == number]
        left = sorted((c for c in table if abs(c.rect[0] - min(t.rect[0] for t in table)) < 3), key=lambda c: c.cy)
        right = [c for c in table if not any(c is l for l in left)]
        pairs = [(l, [r for r in right if abs(r.cy - l.cy) < 4]) for l in left]
        if len(left) < 2 or len(right) != len(left) or any(len(beside) != 1 for _, beside in pairs):
            continue
        codes = []
        for cell, (meaning,) in pairs:
            code, text = clean(cell.text), " ".join(clean(meaning.text).split())
            if re.fullmatch(r"blank|none|nil|omit", code, re.I):
                code = ""
            elif not re.fullmatch(r"[A-Z0-9]{1,5}", code) or not re.search(r"[A-Za-z%]", text):
                break
            codes.append(Code(code, text, Source(page.number, "ordering code", f"{cell.text} {text}",
                                                 [cell.box, meaning.box])))
        rect = (min(c.rect[0] for c in table), min(c.rect[1] for c in table),
                max(c.rect[2] for c in table), max(c.rect[3] for c in table))
        if len(codes) == len(left) and not any(r == rect for r, _ in found):
            lists.append((rect, codes))
    return lists


def _size_lists(page):
    """Bare lists of body sizes, "0402 0603 0805 1206", in one cell or in a small table of their own."""
    lists = []
    for number in sorted({c.table for c in page.cells if c.ruled}):
        table = [c for c in page.cells if c.ruled and c.table == number]
        for cells in [table] + [[c] for c in table]:
            sizes = [(w, c) for c in cells for w in clean(c.text).split()]
            if len(sizes) >= 3 and all(w in SIZES for w, _ in sizes):
                rect = (min(c.rect[0] for c in cells), min(c.rect[1] for c in cells),
                        max(c.rect[2] for c in cells), max(c.rect[3] for c in cells))
                lists.append((rect, [Code(w, w, Source(page.number, "size list", w, [c.box])) for w, c in sizes]))
                break
    return lists


def groups(tables):
    """Every list of codes in the datasheet, with the heading printed over it."""
    made = []
    for page in tables.pages:
        for rect, codes in _cells_with_codes(page):
            above = [c for c in page.cells if c.rect[3] <= rect[1] + 4 and rect[1] - c.rect[3] < 14
                     and c.rect[0] < rect[2] and c.rect[2] > rect[0] and len(c.text) < 60]
            heading = " ".join(" ".join(c.text.split()) for c in sorted(above, key=lambda c: c.rect[1]))
            made.append(Group(clean(heading), codes, page.number, rect))
    return made


def _sequences(found):
    """Groups in reading order around each tolerance group: side by side, or under one another."""
    for anchor in (g for g in found if g.is_tolerance):
        here = [g for g in found if g.page == anchor.page]
        apart = lambda a, b, axis: a.rect[axis] >= b.rect[axis + 2] - 2 or b.rect[axis] >= a.rect[axis + 2] - 2
        for axis in (0, 1):
            line = [g for g in here if g is anchor or (apart(g, anchor, axis) and not apart(g, anchor, 1 - axis))]
            line.sort(key=lambda g: (round(g.rect[axis]), g.rect[1 - axis]))
            if len(line) > 1:
                yield line


def _readings(number, start, line):
    """Every way to explain all characters from start on. Each is (skipped groups, Reading)."""
    place = next((i for i, g in enumerate(line) if g.is_value), None)
    done = []

    def step(i, at, value, codes, skipped):
        if len(done) > 400:
            return
        if not value and (place is None or place == i):
            for size in range(5, 1, -1):
                piece = number[at:at + size]
                if len(piece) == size and re.fullmatch(VALUE, piece):
                    step(i + (place is not None), at + size, piece, codes, skipped)
        if i == len(line):
            if at == len(number) and value:
                done.append((skipped, Reading(codes, value)))
            return
        if place == i:
            return
        group = line[i]
        for code in group.codes:
            if code.code and number.startswith(code.code, at):
                step(i + 1, at + len(code.code), value, codes + [(group, code)], skipped)
        blank = group.find("")
        if blank:
            step(i + 1, at, value, codes + [(group, blank)], skipped)
        else:                       # groups before the start are part of the series name
            step(i + 1, at, value, codes + [(group, None)], skipped + bool(value or any(c for _, c in codes)))

    step(0, start, "", [], 0)
    return done


def _example_orders(page, lists):
    """The order of the lists, from a printed example: "CPF 0603 B 100R E 1".

    For legends that are not laid out in the order of the part number."""
    value = Group("value", [Code("100R", "100Ω", None)], page.number, (0, 0, 0, 0))

    def place(tokens, left, orders):
        if not tokens:
            return [[]]
        token, rest = tokens[0], tokens[1:]
        if value in left and re.fullmatch(VALUE, token):
            orders += [[value] + o for o in place(rest, [g for g in left if g is not value], [])]
        for group in left:
            if group is not value and token and group.find(token):
                orders += [[group] + o for o in place(rest, [g for g in left if g is not group], [])]
        return orders

    for cell in page.cells:
        for line in cell.text.split("\n"):
            tokens = clean(line).split()
            if not 4 <= len(tokens) <= 10 or not re.match(r"[A-Z]", tokens[0]) or \
                    any(not re.fullmatch(r"[A-Z0-9]{1,5}", token) for token in tokens):
                continue
            for order in place(tokens[1:], [value] + [g for g in lists if not g.is_value], []):
                if value in order and any(g.is_tolerance for g in order):
                    yield order


def read(tables, number, name):
    """The one way the legend explains the whole part number, or None if it is not certain.

    number is the part number without punctuation, name the part's row label at its start."""
    letters = len(re.match(r"[A-Z]*", number)[0])
    answers, every = [], groups(tables)
    key = lambda r: (r.value, r.pick("is_tolerance")[1].code, (r.pick("is_power")[1] or Code("?", "", None)).code)
    for line in _sequences(every):
        if not any(g.is_tolerance for g in line):
            continue
        for start in dict.fromkeys((0, letters, len(name))):
            found = _readings(number, start, line)
            found = [(s, r) for s, r in found if r.pick("is_tolerance")[1]]
            if not found:
                continue
            fewest = min(s for s, _ in found)
            best = [r for s, r in found if s == fewest]
            # Leaving out a position is a guess, so then every possible reading has to agree.
            same = best if fewest == 0 else [r for _, r in found]
            if len({key(r) for r in same}) == 1:
                answers.append((fewest, key(best[0]), best[0]))
            else:
                answers.append((fewest, None, None))
            break
    if not any(a[1] for a in answers):
        for page in tables.pages:
            here = [g for g in every if g.page == page.number]
            if not any(g.is_tolerance for g in here):
                continue
            for start in dict.fromkeys(n for n in (letters, len(name)) if n):
                found = [r for order in _example_orders(page, here) for skipped, r in _readings(number, start, order)
                         if skipped == 0 and r.pick("is_tolerance")[1]]
                if found and len({key(r) for r in found}) == 1:
                    return found[0]
        return None
    fewest = min(a[0] for a in answers)
    best = [a for a in answers if a[0] == fewest]
    # Several lists may agree. The one that explains the most positions says the most.
    fullest = max(best, key=lambda a: sum(bool(c) for _, c in a[2].codes) if a[2] else 0)
    return fullest[2] if len({a[1] for a in best}) == 1 else None


def words(text):
    return {w for w in re.findall(r"[a-z0-9]+", re.sub(r"\([^)]*\)", " ", text.lower())) if w not in IGNORED}


def title_choices(title, group):
    """The codes whose meaning a table title spells out: "High Power Ratings" for "P: High Power"."""
    chosen = []
    for piece in re.split(r"[&,/;]|\band\b", title):
        said, best = words(piece), (0, None)
        for code in group.codes:
            for part in re.split(r"[&,/;]|\band\b", code.meaning):
                wanted = {w for w in words(part) if re.search("[a-z]", w)}
                if wanted and wanted <= said and len(wanted) > best[0]:
                    best = (len(wanted), code)
        if best[1]:
            chosen.append(best[1])
    return chosen
