"""PDF text with positions, so every value can be traced back to a spot on a page."""
import re
from dataclasses import dataclass

import pymupdf

from .model import Source


@dataclass(frozen=True)
class Line:
    page: int      # 1-based, as a person counts
    text: str
    box: tuple
    block: int
    font: str = ""
    size: float = 0.0

    @property
    def is_heading(self):
        t = self.text
        return (len(t) >= 5 and t == t.upper() and any(c.isalpha() for c in t)
                and "=" not in t and "XX" not in t and self.size >= 9.5
                and any(w in self.font for w in ("Shadow", "Bold", "Blk", "Black", "Heavy")))

    @property
    def cx(self):
        return (self.box[0] + self.box[2]) / 2

    @property
    def cy(self):
        return (self.box[1] + self.box[3]) / 2

    def source(self, where, quote=None):
        return Source(self.page, where, quote or self.text, [self.box])


class Datasheet:
    def __init__(self, data: bytes, name: str = "datasheet.pdf"):
        self.data, self.name = data, name
        self.lines, self.rules = [], {}
        self.words, self.hlines, self.vlines = {}, {}, {}
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            self.page_count = len(doc)
            for number, page in enumerate(doc, 1):
                for b, block in enumerate(page.get_text("dict")["blocks"]):
                    for raw in block.get("lines", []):
                        text = "".join(s["text"] for s in raw["spans"]).strip()
                        if text:
                            first = raw["spans"][0]
                            self.lines.append(Line(number, text, tuple(raw["bbox"]), b,
                                                   first["font"], first["size"]))
                self.words[number] = [(tuple(w[:4]), w[4]) for w in page.get_text("words")]
                rects = [d["rect"] for d in page.get_drawings()]
                self.rules[number] = [(r.y0, r.x0, r.x1) for r in rects if r.height < 2 and r.width > 40]
                self.hlines[number] = [(r.y0, r.x0, r.x1) for r in rects if r.height < 2 and r.width > 4]
                self.vlines[number] = [(r.x0, r.y0, r.y1) for r in rects if r.width < 2 and r.height > 4]

    def on(self, page):
        return [l for l in self.lines if l.page == page]

    def cell(self, page, x, y):
        """The ruled table cell around a point as (left, top, right, bottom), or None."""
        near = 0.5
        left = [a for a, y0, y1 in self.vlines[page] if a <= x and y0 - near <= y <= y1 + near]
        right = [a for a, y0, y1 in self.vlines[page] if a >= x and y0 - near <= y <= y1 + near]
        top = [a for a, x0, x1 in self.hlines[page] if a <= y and x0 - near <= x <= x1 + near]
        bottom = [a for a, x0, x1 in self.hlines[page] if a >= y and x0 - near <= x <= x1 + near]
        if not (left and right and top and bottom):
            return None
        return max(left), max(top), min(right), min(bottom)

    def cell_text(self, page, cell):
        """(text, box) of the words whose centre is inside a cell, in reading order."""
        x0, y0, x1, y1 = cell
        inside = [(box, word) for box, word in self.words[page]
                  if x0 < (box[0] + box[2]) / 2 < x1 and y0 < (box[1] + box[3]) / 2 < y1]
        if not inside:
            return "", None
        boxes = [box for box, _ in inside]
        union = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                 max(b[2] for b in boxes), max(b[3] for b in boxes))
        return " ".join(word for _, word in inside), union

    def search(self, pattern, page=None):
        """Yield (line, match) for every line that matches."""
        regex = re.compile(pattern, re.I)
        for line in self.lines:
            if page in (None, line.page):
                match = regex.search(line.text)
                if match:
                    yield line, match

    def section(self, page, box):
        """Heading that a spot falls under, looking at its own column and then earlier pages."""
        x, y = box[0], box[1]
        for number in range(page, 0, -1):
            heads = [l for l in self.on(number) if l.is_heading and l.box[0] <= x + 5
                     and (number < page or l.box[1] <= y + 1)]
            if heads:
                column = max(l.box[0] for l in heads)
                best = max((l for l in heads if l.box[0] >= column - 30), key=lambda l: l.box[1])
                return best.text.capitalize()
        return ""

    def table_section(self, caption):
        """Heading above the first "Table N" caption, so continued tables keep their section."""
        first = next(self.search(rf"^{caption}\b"), None)
        return self.section(first[0].page, first[0].box) if first else ""

    def phrase(self, pattern):
        """Like search, but a phrase may wrap over several lines of one paragraph.

        Returns a list of (page, lines_touched, matched_text).
        """
        regex = re.compile(pattern, re.I)
        blocks = {}
        for line in self.lines:
            blocks.setdefault((line.page, line.block), []).append(line)
        hits = []
        for (page, _), lines in blocks.items():
            text, spans = "", []
            for line in lines:
                start = len(text)
                text += line.text + " "
                spans.append((start, len(text), line))
            for m in regex.finditer(text):
                touched = [l for s, e, l in spans if s < m.end() and e > m.start()]
                hits.append((page, touched, m.group(0)))
        return hits

    def quote_boxes(self, page, quote):
        """Boxes of the lines holding `quote` on `page`. Empty list means it is not there."""
        squash = lambda s: re.sub(r"\s+", "", s).lower()
        wanted = squash(quote)
        if not wanted:
            return []
        text, spans = "", []
        for line in self.on(page):
            start = len(text)
            text += squash(line.text)
            spans.append((start, len(text), line.box))
        at = text.find(wanted)
        if at < 0:
            return []
        return [box for s, e, box in spans if s < at + len(wanted) and e > at]

    def render(self, page, boxes, rgb=(1.0, 0.85, 0.0), zoom=2.0, crop=False):
        """PNG of one page with the source boxes highlighted, optionally cut to that area."""
        with pymupdf.open(stream=self.data, filetype="pdf") as doc:
            target = doc[page - 1]
            for box in boxes:
                rect = pymupdf.Rect(box) + (-3, -2, 3, 2)
                target.draw_rect(rect, color=rgb, fill=rgb, fill_opacity=0.3, width=1.2)
            clip = None
            if crop and boxes:
                clip = pymupdf.Rect(0, min(b[1] for b in boxes) - 80,
                                    target.rect.width, max(b[3] for b in boxes) + 60) & target.rect
            return target.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip).tobytes("png")
