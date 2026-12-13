"""Table cells by position, for any datasheet table, whichever way round it is.

Nothing here knows about a maker. A part's row (or column) is found from its label, and every
value in it is paired with the headings that sit over it (or beside it). Tables drawn with lines
between the columns are read from those lines. Tables drawn with only horizontal lines are read
from how their text lines up: a value belongs to a row only when it is printed level with it.
"""
import re
import unicodedata
from dataclasses import dataclass, field
from functools import cached_property

import pymupdf

# Letters some PDFs keep in the private "Symbol" font range, and look-alikes.
GLYPHS = str.maketrans({"\uf0b1": "±", "\uf057": "Ω", "\uf06d": "µ", "\uf0a3": "≤", "\uf0b3": "≥",
                        "\uf0b0": "°", "\uf0b4": "×", "≦": "≤", "≧": "≥", "￠": "", "△": "", "▲": ""})


def clean(text):
    return unicodedata.normalize("NFKC", text.translate(GLYPHS)).strip()


def squash(text):
    return "".join(clean(text).split()).casefold()


@dataclass
class Cell:
    page: int
    rect: tuple
    text: str
    boxes: list = field(default_factory=list)
    ruled: bool = True      # part of a table, not loose text
    table: int = -1
    words: list = field(default_factory=list, repr=False)   # only in tables without column lines
    in_row: bool = True     # False for text that is not level with any row label

    @property
    def cx(self):
        return (self.rect[0] + self.rect[2]) / 2

    @property
    def cy(self):
        return (self.rect[1] + self.rect[3]) / 2

    @property
    def box(self):
        return (min(b[0] for b in self.boxes), min(b[1] for b in self.boxes),
                max(b[2] for b in self.boxes), max(b[3] for b in self.boxes))


def _merge(segments, slack=1.2):
    """Join pieces of one drawn line. Each is (position, start, end)."""
    merged = []
    for pos, a, b in sorted((round(p, 1), a, b) for p, a, b in segments):
        same = next((m for m in reversed(merged) if pos - m[0] <= slack
                     and a <= m[2] + slack and b >= m[1] - slack), None)
        if same:
            same[1], same[2] = min(a, same[1]), max(b, same[2])
        else:
            merged.append([pos, a, b])
    return merged


def _line_shading(page, words):
    """Shading drawn behind each printed line of a cell, instead of behind the whole cell.

    Its edges would cut "Max Working / Voltage" in two. It counts only when it lies a little inside a
    cell with drawn borders, in one piece, and all the text of that cell is on it."""
    boxes = [(d["rect"], d["fill"]) for d in page.get_drawings()
             if d["type"] == "f" and len(d["items"]) == 1 and d["items"][0][0] == "re"
             and d["rect"].width >= 1.5 and d["rect"].height >= 1.5]
    across, down = _lines(page, skip=[r for r, _ in boxes])
    groups = {}
    for rect, fill in boxes:
        x, y = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
        covers = lambda line, at: line[1] - 1.5 <= at <= line[2] + 1.5
        left = max((l[0] for l in down if l[0] <= x and covers(l, y)), default=None)
        right = min((l[0] for l in down if l[0] > x and covers(l, y)), default=None)
        top = max((l[0] for l in across if l[0] <= y and covers(l, x)), default=None)
        bottom = min((l[0] for l in across if l[0] > y and covers(l, x)), default=None)
        if None not in (left, right, top, bottom) and 0.5 < rect.x0 - left < 6 and 0.5 < right - rect.x1 < 6:
            groups.setdefault((left, top, right, bottom), []).append((rect, fill))
    found = []
    for (x0, y0, x1, y1), pieces in groups.items():
        rects = sorted((r for r, _ in pieces), key=lambda r: r.y0)
        together = all(abs(a.y1 - b.y0) < 1 for a, b in zip(rects, rects[1:]))
        text = [(w[1] + w[3]) / 2 for w in words if x0 < (w[0] + w[2]) / 2 < x1 and y0 < (w[1] + w[3]) / 2 < y1]
        if len(rects) <= 5 and len({f for _, f in pieces}) == 1 and together and text and \
                all(rects[0].y0 - 1 < y < rects[-1].y1 + 1 for y in text):
            found += rects
    return found


def _lines(page, skip=()):
    across, down = [], []
    skip = {tuple(r) for r in skip}

    def add(x0, y0, x1, y1):
        if abs(y1 - y0) < 1.5 and abs(x1 - x0) > 3:
            across.append(((y0 + y1) / 2, min(x0, x1), max(x0, x1)))
        elif abs(x1 - x0) < 1.5 and abs(y1 - y0) > 3:
            down.append(((x0 + x1) / 2, min(y0, y1), max(y0, y1)))

    for drawing in page.get_drawings():
        if drawing["type"] == "f" and tuple(drawing["rect"]) in skip:
            continue
        for item in drawing["items"]:
            if item[0] == "l":
                add(item[1].x, item[1].y, item[2].x, item[2].y)
            elif item[0] == "re":
                r = item[1]
                if r.width < 1.5 or r.height < 1.5:
                    add(r.x0, r.y0, r.x1, r.y1)
                else:
                    for edge in ((r.x0, r.y0, r.x1, r.y0), (r.x0, r.y1, r.x1, r.y1),
                                 (r.x0, r.y0, r.x0, r.y1), (r.x1, r.y0, r.x1, r.y1)):
                        add(*edge)
    return _merge(across), _merge(down)


def _clipped_cells(page, across, down):
    """Lines for a table whose own lines are only a picture.

    Word processors cut the text of every table cell off at the cell's edge, and the PDF keeps those
    edges. They are used only where at least six such cells fit together and nothing is drawn."""
    clips = {tuple(round(v, 1) for v in d["scissor"]) for d in page.get_drawings(extended=True) if d["type"] == "clip"}
    clips = [c for c in clips if 8 < c[2] - c[0] < 0.6 * page.rect.width and 6 < c[3] - c[1] < 100]
    drawn = lambda c: any(c[1] - 2 < y < c[3] + 2 and a < c[2] and b > c[0] for y, a, b in across) or \
        any(c[0] - 2 < x < c[2] + 2 and a < c[3] and b > c[1] for x, a, b in down)
    clips = [c for c in clips if not drawn(c)]
    beside = lambda a, b: abs(a[2] - b[0]) < 1.5 and min(a[3], b[3]) - max(a[1], b[1]) > 4
    under = lambda a, b: abs(a[3] - b[1]) < 1.5 and min(a[2], b[2]) - max(a[0], b[0]) > 4
    touch = lambda a, b: beside(a, b) or beside(b, a) or under(a, b) or under(b, a)
    rows, columns = [], []
    while clips:
        block, todo = [], [clips.pop()]
        while todo:
            cell = todo.pop()
            block.append(cell)
            todo += [c for c in clips if touch(c, cell)]
            clips = [c for c in clips if not touch(c, cell)]
        if len(block) >= 6 and any(beside(a, b) for a in block for b in block) and \
                any(under(a, b) for a in block for b in block):
            rows += [(y, c[0], c[2]) for c in block for y in (c[1], c[3])]
            columns += [(x, c[1], c[3]) for c in block for x in (c[0], c[2])]
    return rows, columns


def _share(line, low, high):
    """How much of a stretch a drawn line covers, from 0 to 1."""
    return (min(line[2], high) - max(line[1], low)) / max(high - low, 1)


def _without_note_marks(words):
    """Leave out the small raised numbers that point to footnotes: "±5% ¹" is not "±5% 1"."""
    boxes = [w[:4] for w in words]

    def is_mark(word):
        x0, y0, x1, y1, text = word[:5]
        if not re.fullmatch(r"[\d,*]+\)?,?", text):
            return False
        # Beside larger text, and above its middle.
        return any((b[3] - b[1]) * 0.75 > y1 - y0 and -1 < x0 - b[2] < 10 and
                   b[1] - 4 < y0 and (y0 + y1) / 2 < (b[1] + b[3]) / 2 for b in boxes)

    return [w for w in words if not is_mark(w)]


class Page:
    """One page as cells. Text outside any ruled cell becomes one cell per printed line."""

    def __init__(self, page, number):
        self.number, self.width = number, page.rect.width
        words = _without_note_marks(page.get_text("words"))
        self.across, self.down = _lines(page, _line_shading(page, words))
        rows, columns = _clipped_cells(page, self.across, self.down)
        if rows:
            self.across, self.down = _merge(self.across + rows), _merge(self.down + columns)
        groups, loose, self.half_open = {}, {}, set()
        for x0, y0, x1, y1, word, block, line, _ in words:
            word = clean(word)
            if not word:
                continue
            rect = self._cell((x0 + x1) / 2, (y0 + y1) / 2)
            if rect:
                groups.setdefault(rect, []).append((word, (x0, y0, x1, y1), (block, line)))
            else:
                loose.setdefault((block, line), []).append((word, (x0, y0, x1, y1), (block, line)))
        # A "cell" that holds other cells is only a frame around a table, so its words are loose.
        # One small box inside a cell of a line or two is just a printed tag, such as "NEW".
        # Text in a table that has no lines between its columns is placed by how it lines up.
        size = lambda r: (r[2] - r[0]) * (r[3] - r[1])
        inside = lambda a, b: size(a) < size(b) and b[0] < (a[0] + a[2]) / 2 < b[2] and b[1] < (a[1] + a[3]) / 2 < b[3]
        tagged = lambda r, held: len(held) == 1 and r[3] - r[1] < 30 and size(held[0]) < 0.2 * size(r)
        held_by = {r: [other for other in groups if inside(other, r)] for r in groups}
        for rect in [r for r, held in held_by.items() if held and not tagged(r, held)]:
            for word, box, spot in groups.pop(rect):
                loose.setdefault(spot, []).append((word, box, spot))
        self.cells = [Cell(number, rect, *self._read(words)) for rect, words in groups.items()]
        self._number_tables()
        for grid in self._open_tables(loose, list(groups)):
            number_of = 1 + max((c.table for c in self.cells), default=-1)
            for cell in grid:
                cell.table = number_of
            self.cells += grid
        for words in filter(None, loose.values()):
            text, boxes = " ".join(w[0] for w in words), [w[1] for w in words]
            cell = Cell(number, (0, 0, 0, 0), text, boxes, ruled=False)
            cell.rect = cell.box
            self.cells.append(cell)

    def _cell(self, x, y, near=1.5):
        """The ruled rectangle around a point, skipping lines too short to be its border."""
        covers = lambda line, at: line[1] - near <= at <= line[2] + near
        left = max((l for l in self.down if l[0] <= x and covers(l, y)), key=lambda l: l[0], default=None)
        right = min((l for l in self.down if l[0] > x and covers(l, y)), key=lambda l: l[0], default=None)
        above = sorted((l for l in self.across if l[0] <= y and covers(l, x)), key=lambda l: -l[0])
        below = sorted((l for l in self.across if l[0] > y and covers(l, x)), key=lambda l: l[0])
        found = left and right and self._closed(left, right, above, below)
        if not found:
            # Many tables leave their outer sides open. There the ends of the lines are the side, and
            # the next upright line, if there is one, belongs to something else on the page.
            found = (right and self._open_side(None, right, above, below)) \
                or (left and self._open_side(left, None, above, below)) or None
            self.half_open.add(found)
        return found

    @staticmethod
    def _closed(left, right, above, below):
        wide = lambda l: _share(l, left[0], right[0]) >= 0.8
        top, bottom = next(filter(wide, above), None), next(filter(wide, below), None)
        if not (top and bottom):
            return None
        # A heading row is often not ruled off from the title above it, hence the low limit.
        if min(_share(left, top[0], bottom[0]), _share(right, top[0], bottom[0])) < 0.4:
            return None
        return left[0], top[0], right[0], bottom[0]

    @staticmethod
    def _open_side(left, right, above, below):
        real, end = left or right, 1 if right else 2
        reaches = lambda l: l[1] < real[0] - 8 and l[2] > real[0] - 2 if right else \
            l[2] > real[0] + 8 and l[1] < real[0] + 2
        top, bottom = next(filter(reaches, above), None), next(filter(reaches, below), None)
        if not (top and bottom) or abs(top[end] - bottom[end]) > 4 or _share(real, top[0], bottom[0]) < 0.8:
            return None
        sides = sorted((top[end], real[0]))
        return sides[0], top[0], sides[1], bottom[0]

    def _open_tables(self, loose, ruled=()):
        """Cells of tables with horizontal lines only. Takes the words it uses out of loose."""
        taken = lambda top, bottom, x0, x1: any(
            r[0] < x1 and r[2] > x0 and r[1] < bottom - 2 and r[3] > top + 2 for r in ruled)
        stacks = []
        for y, x0, x1 in sorted(self.across):
            if x1 - x0 < 60:
                continue
            same = next((s for s in stacks if abs(s[0][1] - x0) < 5 and abs(s[0][2] - x1) < 5), None)
            if same:
                same.append((y, x0, x1))
            else:
                stacks.append([(y, x0, x1)])
        made = []
        for stack in stacks:
            bands = []
            for (top, x0, x1), (bottom, _, _) in zip(stack, stack[1:]):
                words = [w for line in loose.values() for w in line
                         if x0 - 2 <= (w[1][0] + w[1][2]) / 2 <= x1 + 2 and top < (w[1][1] + w[1][3]) / 2 < bottom]
                bands.append((top, bottom, x0, x1, _rows(words)))
            table = []
            for band in bands + [None]:
                # Bands holding plain sentences, titles, notes or another table end a table.
                if band and max((len(chunks) for chunks in band[4]), default=0) > 1 and not taken(*band[:4]):
                    table.append(band)
                    continue
                cells = _grid(table, self.number)
                made += [cells] if cells else []
                used = {id(w) for c in cells for w in c.words}
                for spot in loose:
                    loose[spot] = [w for w in loose[spot] if id(w) not in used]
                table = []
        return made

    @staticmethod
    def _read(words):
        """Reading order inside a cell: printed lines from the top, then left to right."""
        rows = []
        for word, box, _ in sorted(words, key=lambda w: (w[1][1] + w[1][3]) / 2):
            middle = (box[1] + box[3]) / 2
            if rows and abs(middle - rows[-1][0]) < (box[3] - box[1]) * 0.45:
                rows[-1][1].append((word, box))
            else:
                rows.append([middle, [(word, box)]])
        ordered = [sorted(r, key=lambda w: w[1][0]) for _, r in rows]
        return "\n".join(" ".join(w for w, _ in r) for r in ordered), [b for r in ordered for _, b in r]

    def _number_tables(self):
        """Cells that touch, or nearly (shading is often drawn a little smaller), are one table."""
        near = lambda a, b: (a.rect[0] - 6 <= b.rect[2] and b.rect[0] - 6 <= a.rect[2]
                             and a.rect[1] - 6 <= b.rect[3] and b.rect[1] - 6 <= a.rect[3])

        def spread(todo, cells):
            while todo:
                a = todo.pop(0)
                for b in cells:
                    if b.table < 0 and near(a, b):
                        b.table = a.table
                        todo.append(b)

        # Cells with an open side join the table they touch, but never join two tables into one.
        closed = [c for c in self.cells if c.rect not in self.half_open]
        for cells in (closed, self.cells):
            spread([c for c in self.cells if c.table >= 0], cells)
            for start in cells:
                if start.table < 0:
                    start.table = 1 + max(c.table for c in self.cells)
                    spread([start], cells)


def _rows(words):
    """Words as printed lines, each a list of chunks: words with only a normal space between them."""
    rows = []
    for word in sorted(words, key=lambda w: (w[1][1] + w[1][3]) / 2):
        middle, height = (word[1][1] + word[1][3]) / 2, word[1][3] - word[1][1]
        if rows and abs(middle - rows[-1][0]) < 0.3 * height:
            rows[-1][1].append(word)
        else:
            rows.append((middle, [word]))
    lines = []
    for _, row in rows:
        row.sort(key=lambda w: w[1][0])
        chunks = [[row[0]]]
        for word in row[1:]:
            last = chunks[-1][-1]
            if word[1][0] - last[1][2] < 0.5 * (word[1][3] - word[1][1]):
                chunks[-1].append(word)
            else:
                chunks.append([word])
        lines.append(chunks)
    return lines


def _extent(words):
    return (min(w[1][0] for w in words), min(w[1][1] for w in words),
            max(w[1][2] for w in words), max(w[1][3] for w in words))


def _text(words):
    return " ".join(w[0] for w in words)


def _middle(box):
    return (box[1] + box[3]) / 2


def _split_band(rows):
    """(heading rows, value rows): values start at the first of two row labels of the same kind."""
    first = [_text(row[0]) for row in rows]
    for i, label in enumerate(first):
        if re.search(r"\d", label) and any(shape(label) == shape(other) for other in first[i + 1:]):
            while i and _row_of_values(first[i - 1], [_text(c) for c in rows[i - 1][1:]], label):
                i -= 1
            return rows[:i], rows[i:]
    return rows, []


def _heading_rows(rows):
    """Heading lines just above the values. Titles and sentences further up are left out."""
    kept = []
    for row in reversed(rows):
        box = _extent([w for chunk in row for w in chunk])
        if kept and _extent(kept[0][0])[1] - box[3] > 1.2 * (box[3] - box[1]):
            break
        if len(row) == 1 and len(_text(row[0])) > 40:
            break
        kept.insert(0, row)
    return kept


def _columns(rows):
    """Left and right limits of the columns. Narrow text makes them, so a note across cannot join two."""
    spans, bridges = [], []
    for box in sorted((b for row in rows for b in row), key=lambda b: b[2] - b[0]):
        hit = [s for s in spans if box[0] < s[1] and box[2] > s[0]]
        if len(hit) > 1:
            bridges.append(box)
        elif hit:
            hit[0][:] = min(hit[0][0], box[0]), max(hit[0][1], box[2])
        else:
            spans.append([box[0], box[2]])
    spans.sort()
    i = 0
    while i + 1 < len(spans):       # two columns that are mostly written across are really one
        a, b = spans[i], spans[i + 1]
        touch = lambda box, s: box[0] < s[1] and box[2] > s[0]
        over = sum(touch(box, a) and touch(box, b) for box in bridges)
        apart = sum(any(touch(x, a) and not touch(x, b) for x in row) and
                    any(touch(x, b) and not touch(x, a) for x in row) for row in rows)
        if over > apart:
            spans[i:i + 2] = [[min(a[0], b[0]), max(a[1], b[1])]]
        else:
            i += 1
    return spans


def _grid(bands, number):
    """Cells of one table without column lines. Each band is (top, bottom, x0, x1, rows)."""
    if not bands:
        return []
    heading, values = _split_band(bands[0][4])
    heading = _heading_rows(heading)
    body = [(bands[0][0], bands[0][1], values)] if values else []
    body += [(top, bottom, rows) for top, bottom, _, _, rows in bands[1:]]
    if not body:
        return []
    x0, x1 = bands[0][2], bands[0][3]
    spans = _columns([[_extent(c) for c in row] for _, _, rows in body for row in rows])
    if len(spans) < 2:
        return []
    middles = [(a[1] + b[0]) / 2 for a, b in zip(spans, spans[1:])]
    columns = list(zip([min(x0, spans[0][0])] + middles, middles + [max(x1, spans[-1][1])]))

    def under(chunk):
        """The columns a piece of text sits in: one, unless it clearly reaches over several."""
        box = _extent(chunk)
        reach = [min(box[2], c[1]) - max(box[0], c[0]) for c in columns]
        return [i for i, r in enumerate(reach) if r > 0.25 * (box[2] - box[0]) or r == max(reach)]

    cells = []

    def add(chunks, at, top, bottom, in_row=True):
        words = [w for chunk in chunks for w in chunk]
        cells.append(Cell(number, (columns[at[0]][0], top, columns[at[-1]][1], bottom),
                          "\n".join(map(_text, chunks)), [w[1] for w in words], words=words, in_row=in_row))

    for row in heading + [row for _, _, rows in body for row in rows]:
        single = [under(chunk)[0] for chunk in row if len(under(chunk)) == 1]
        if len(set(single)) < len(single):
            return []               # two pieces side by side in one column: the columns are wrong
    if heading:
        top = min(_extent(chunk)[1] for chunk in heading[0])
        bottom = min(_extent(chunk)[1] for chunk in values[0]) if values else bands[0][1]
        wide, stacks = [], {}
        for row in heading:
            for chunk in row:
                at = under(chunk)
                if len(at) > 1:
                    wide.append((chunk, at))
                else:
                    stacks.setdefault(at[0], []).append(chunk)
        for chunk, at in wide:
            add([chunk], at, top, _extent(chunk)[3])
        for i, chunks in stacks.items():
            above = [_extent(chunk)[3] for chunk, at in wide if i in at and _extent(chunk)[1] < _extent(chunks[0])[1]]
            add(chunks, [i], max(above, default=top), bottom)
    for top, bottom, rows in body:
        if rows is values and heading:
            top = min(_extent(chunk)[1] for chunk in rows[0])
        for place in _place(rows, under, top, bottom):
            add(place[1], place[0], *place[2:])
    return cells


def _place(rows, under, top, bottom):
    """(columns, text, top, bottom, in a row?) for the values between two drawn lines.

    A value is in a row only when it is printed level with that row's label."""
    labels, others = [], []
    for row in rows:
        for chunk in row:
            (labels if under(chunk) == [0] else others).append(chunk)
    y = lambda chunk: _middle(_extent(chunk))
    tall = lambda chunk: _extent(chunk)[3] - _extent(chunk)[1]
    level = lambda a, b: abs(y(a) - y(b)) < 0.3 * max(tall(a), tall(b))
    real = [l for l in labels if any(level(l, o) for o in others)]
    named = [l for l in labels if re.search(r"\d", _text(l))]
    twins = lambda a, b: a is not b and shape(_text(a)) == shape(_text(b))
    if any(twins(a, b) for a in named for b in named if len(real) < 2 or not any(a is l for l in real)):
        return [(under(c), [c], _extent(c)[1], _extent(c)[3], False) for c in labels + others]   # rows unclear
    if len(real) < 2:               # one row between the lines, however many printed lines it takes
        columns = {}
        for chunk in labels + others:
            columns.setdefault(tuple(under(chunk)), []).append(chunk)
        return [(list(at), chunks, top, bottom) for at, chunks in columns.items()]
    stacks = {id(l): [l] for l in real}
    for chunk in labels:            # a second printed line of a label joins the row it is nearest to
        if not any(chunk is l for l in real):
            near = sorted(real, key=lambda l: abs(y(l) - y(chunk)))[:2]
            close = abs(y(near[0]) - y(chunk)) < 0.7 * abs(y(near[1]) - y(chunk))
            for l in near[:1] if close else near:
                stacks[id(l)].append(chunk)
    edges = [top] + [(y(a) + y(b)) / 2 for a, b in zip(real, real[1:])] + [bottom]
    placed = [([0], sorted(stacks[id(l)], key=y), edges[i], edges[i + 1]) for i, l in enumerate(real)]
    for chunk in others:
        i = next((i for i, l in enumerate(real) if level(l, chunk)), None)
        box = _extent(chunk)
        placed.append((under(chunk), [chunk], box[1], box[3], False) if i is None
                      else (under(chunk), [chunk], edges[i], edges[i + 1]))
    return placed


def in_line(a, b, axis):
    """Do two cells share a row or column? Without column lines, the text itself must line up."""
    if not overlaps(a, b, axis) or (axis == 1 and not (a.in_row and b.in_row)):
        return False
    if axis == 1 or not (a.words and b.words):
        return True
    return abs(a.box[0] + a.box[2] - b.box[0] - b.box[2]) / 2 < 0.5 * max(a.box[2] - a.box[0], b.box[2] - b.box[0]) \
        and not (a.box[2] < b.box[0] or b.box[2] < a.box[0])


def overlaps(a, b, axis):
    """Do two cells share a row (axis 1) or a column (axis 0)? The smaller decides."""
    low, high = max(a.rect[axis], b.rect[axis]), min(a.rect[axis + 2], b.rect[axis + 2])
    size = min(a.rect[axis + 2] - a.rect[axis], b.rect[axis + 2] - b.rect[axis])
    return high - low > 0.5 * size


class Tables:
    def __init__(self, data):
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            self.pages = [Page(page, n) for n, page in enumerate(doc, 1)]

    @cached_property
    def cells(self):
        return [c for p in self.pages for c in p.cells]

    def running_head(self, cell):
        """Is this line printed at the same place on another page too?"""
        return any(p.number != cell.page and any(c.text == cell.text and abs(c.cy - cell.cy) < 3 for c in p.cells)
                   for p in self.pages)

    def table(self, cell):
        return [c for c in self.pages[cell.page - 1].cells if c.ruled and c.table == cell.table]


@dataclass
class Entry:
    """A value in a part's row, with the headings over it."""
    headings: list
    cell: Cell
    axis: int = 1           # 1 when the part has a row, 0 when it has a column
    label: Cell = None

    @property
    def heading(self):
        return " / ".join(" ".join(h.text.split()) for h in self.headings)


def shape(text):
    """'CR0603' and 'CR1206' have the same shape, so they are labels of the same kind."""
    first = re.split(r"[\s,(/]", text.strip())[0]
    if first.isdigit():         # "0603" is the same kind of label as "01005", but not as "1" or "100 V"
        if re.match(r"[A-Za-zΩ%°]", text.strip()[len(first):].strip()):
            return "9A"
        return "999" if len(first) > 2 else "9"
    return re.sub(r"[A-Z]+", "A", re.sub(r"\d+", "9", first.upper()))


def _kin(a, b):
    """Do two labels start with the same letters, then a digit? "MCR01" and "MCR03S" do."""
    first, second = (re.match(r"([A-Z]+)-?\d", x.text.strip().upper()) for x in (a, b))
    return bool(first and second and first[1] == second[1])


def _row_of_values(name, values, label):
    """Is this a part's row rather than a heading? "ERJXG | 0.40±0.02 | 0.20±0.02" beside "ERJ3G" is."""
    letters = re.match(r"[A-Z]{2,}", label.strip().upper())
    common = letters and next((n for n in range(len(letters[0]), 1, -1)
                               if name.strip().upper().startswith(letters[0][:n])), 0)
    # Digits, signs and units only. A tolerance such as "±1%" is often a heading, so it does not count.
    measured = r"(\d|[\s.,()±+\-–~/<>≤≥]|mm|m?W|k?V|m?A|[kKM]?Ω|°C)+"
    count = sum(bool(re.search(r"\d", v) and re.fullmatch(measured, clean(v))) for v in values)
    return bool(common) and count >= 2 and 2 * count >= len(values)


def _run(cells, axis):
    """The unbroken run of labels that the first one belongs to."""
    run, rest = [cells[0]], cells[1:]
    grew = True
    while grew:
        grew = False
        low, high = min(c.rect[axis] for c in run), max(c.rect[axis + 2] for c in run)
        for c in rest:
            gap = max(c.rect[axis] - high, low - c.rect[axis + 2])
            if gap < 1.5 * (c.rect[axis + 2] - c.rect[axis]):
                run.append(c)
                rest = [r for r in rest if r is not c]
                grew = True
                break
    return run


def _carried_over(tables, table, label):
    """Headings of a table that started on the page before and goes on here without repeating them."""
    page = tables.pages[label.page - 1]
    tops = [c.rect[1] for c in page.cells if c.ruled]
    if label.page < 2 or min(c.rect[1] for c in table) > min(tops) + 5:
        return []
    earlier = [c for c in tables.pages[label.page - 2].cells if c.ruled]
    if not earlier:
        return []
    last = max(earlier, key=lambda c: c.rect[3])
    table_before = tables.table(last)
    sides = lambda cells: {round(x) for c in cells for x in (c.rect[0], c.rect[2])}
    here, there = sides(table), sides(table_before)
    close = [x for x in here if any(abs(x - y) <= 2 for y in there)]
    kin = [c for c in table_before if _kin(c, label) and abs(c.rect[0] - label.rect[0]) <= 2]
    if len(close) < 0.9 * len(here) or not kin:
        return []
    top = min(kin, key=lambda c: c.rect[1])
    heads = [h for h in table_before if h.rect[3] <= top.rect[1] + 2]
    # Only the block of headings that touches the first row, not a title further up.
    kept, edge = [], top.rect[1]
    while layer := [h for h in heads if h not in kept and abs(h.rect[3] - edge) < 7]:
        kept += layer
        edge = min(h.rect[1] for h in layer)
    return kept


def title(tables, label):
    """The heading printed just above a table, also when the table began on the page before."""
    table, page = tables.table(label), tables.pages[label.page - 1]
    top, x0, x1 = min(c.rect[1] for c in table), min(c.rect[0] for c in table), max(c.rect[2] for c in table)
    above = [c for c in page.cells if not c.ruled and c.rect[3] <= top + 3 and top - c.rect[3] < 30
             and c.rect[0] < x1 and c.rect[2] > x0 and re.search(r"[A-Za-z]{3}", c.text) and len(c.text) < 80
             and not tables.running_head(c)]
    inside = [c for c in table if c.rect[1] <= top + 2 and c.rect[2] - c.rect[0] > 0.9 * (x1 - x0)]
    if above or inside:
        return max(above, key=lambda c: c.rect[3]) if above else inside[0]
    earlier = [c for c in tables.pages[label.page - 2].cells if c.ruled] if label.page > 1 else []
    others = [c for c in page.cells if c.ruled and c.table != label.table and c.rect[1] < top]
    if earlier and not others:
        last = max(earlier, key=lambda c: c.rect[3])
        kin = next((c for c in tables.table(last) if _kin(c, label) and abs(c.rect[0] - label.rect[0]) < 12), None)
        return title(tables, kin) if kin else None
    return None


def entries(tables, label):
    """Every value in the label's row, or in its column when labels run across the top."""
    table = tables.table(label)
    same = [c for c in table if c is not label and shape(c.text) == shape(label.text)]
    if not same:                # "CR-E5" above "CR-01": a different shape, but the same letters in front
        letters = re.match(r"[A-Z]{2,}", label.text.strip().upper())
        same = [c for c in table if letters and c is not label and
                re.match(letters[0] + r"[A-Z0-9-]*\d", c.text.strip().upper())]
    beside = [c for c in same if overlaps(c, label, 1)]
    under = [c for c in same if overlaps(c, label, 0)]
    axis = 0 if len(beside) > len(under) else 1      # the axis along which the values share a band
    if not beside and not under:
        # A lone label: its values run whichever way there are more of them.
        right = [c for c in table if c.rect[0] >= label.rect[2] - 2 and overlaps(c, label, 1)]
        below = [c for c in table if c.rect[1] >= label.rect[3] - 2 and overlaps(c, label, 0)]
        axis = 0 if len(below) > len(right) else 1
    run = _run([label] + (beside if axis == 0 else under), 0 if axis == 0 else 1)
    edge = 1 if axis == 1 else 0                     # headings lie above, or to the left
    while True:                                      # a part whose name looks different, above the others
        start = min(c.rect[edge] for c in run)
        above = next((c for c in table if c not in run and abs(c.rect[edge + 2] - start) < 7
                      and overlaps(c, label, 1 - axis) and _row_of_values(
                          c.text, [o.text for o in table if o is not c and in_line(o, c, axis)], label.text)), None)
        if not above:
            break
        run.append(above)
    level = [c.rect[edge] for c in table if c.rect[edge] <= start <= c.rect[edge + 2] and start - c.rect[edge] < 10]
    touching = lambda at: any(c.rect[edge + 2] <= at + 2 and abs(c.rect[edge + 2] - at) < 7 for c in table)
    if level and not touching(start) and touching(min(level)):
        start = min(level)                           # the label's own box is smaller than its row
    heads, frontier = [], start
    while True:                                      # climb through touching heading rows only
        layer = [c for c in table if c not in heads and c.rect[edge + 2] <= start + 2
                 and abs(c.rect[edge + 2] - frontier) < 7]
        if not layer:
            break
        heads += layer
        frontier = min(c.rect[edge] for c in layer)
        if not any(abs(c.rect[edge + 2] - frontier) < 7 for c in table if c not in heads):
            # Uneven heading rows: carry on from any heading that stops short of the others.
            short = [c for c in table if c not in heads and c.rect[edge + 2] <= start + 2
                     and any(abs(c.rect[edge + 2] - h.rect[edge]) < 3 for h in heads)]
            if not short:
                break
            heads += short
    # Rows of other parts that lie above this run are not headings.
    others = [c for c in (beside if axis == 0 else under) if c not in run]
    heads = [h for h in heads if not any(h is c or overlaps(h, c, axis) for c in others)]
    # Where another part's label stands in the same row, the values from there on are that part's.
    side = 1 - edge
    rivals = [c.rect[side] for c in table if c is not label and _kin(c, label) and overlaps(c, label, axis)]
    before = max((r for r in rivals if r < label.rect[side]), default=None)
    after = min((r for r in rivals if r > label.rect[side]), default=float("inf"))
    if not heads and axis == 1:
        heads = _carried_over(tables, table, label)
    found = []
    for cell in table:
        if cell.rect[side] >= after or (before is not None and cell.rect[side] < label.rect[side]):
            continue
        if cell is label or cell in heads or not in_line(cell, label, axis):
            continue
        if cell.rect[edge] < start - 2:
            continue
        over = [h for h in heads if h is not cell and overlaps(h, cell, 1 - axis)]
        over.sort(key=lambda h: (h.rect[1], h.rect[0]))
        found.append(Entry(over, cell, axis, label))
    found.sort(key=lambda e: (e.cell.rect[1], e.cell.rect[0]))
    return axis, found
