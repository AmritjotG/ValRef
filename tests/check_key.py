"""Check that every quote in an answer key really is in its datasheet, beside its row and column.

    python tests/check_key.py tests/key/practice.json tests/data/practice [--html review/practice.html]

The optional page shows each quote highlighted on the datasheet, for a person to check.
It contains pictures of the datasheets, so never publish it.
"""
import argparse
import base64
import html
import json
import sys
import unicodedata
from pathlib import Path

import pymupdf

# Letters that some PDFs store in the private "Symbol" font range, and look-alikes.
GLYPHS = str.maketrans({"\uf0b1": "±", "\uf057": "Ω", "\uf0a3": "≤", "\uf0b3": "≥",
                        "\uf0b0": "°", "\uf0b4": "×", "≦": "≤", "≧": "≥"})


def squash(text):
    return "".join(unicodedata.normalize("NFKC", text.translate(GLYPHS)).split()).casefold()


class Page:
    def __init__(self, page):
        self.page, self.text, self.owner, self.words = page, "", [], []
        for word in page.get_text("words"):
            part = squash(word[4])
            if part:
                self.owner += [len(self.words)] * len(part)
                self.text += part
                self.words.append(pymupdf.Rect(word[:4]))

    def find(self, quote):
        """Boxes of every place the quote appears as whole words."""
        wanted, found, at = squash(quote), [], -1
        while wanted and (at := self.text.find(wanted, at + 1)) >= 0:
            end = at + len(wanted)
            starts = at == 0 or self.owner[at - 1] != self.owner[at]
            ends = end == len(self.text) or self.owner[end] != self.owner[end - 1]
            found.append((starts and ends, [self.words[i] for i in dict.fromkeys(self.owner[at:end])]))
        whole = [boxes for clean, boxes in found if clean]
        return whole or [boxes for _, boxes in found]


def union(boxes):
    total = pymupdf.Rect(boxes[0])
    for box in boxes[1:]:
        total |= box
    return total


def locate(page, item):
    """(quote boxes, row box, column box, problem). Picks the copy nearest its row and column."""
    quotes = page.find(item["quote"])
    if not quotes:
        return None, None, None, f'"{item["quote"]}" is not on page {item["page"]}'
    rows = [union(b) for b in page.find(item["row"])] if "row" in item else [None]
    cols = [union(b) for b in page.find(item["col"])] if "col" in item else [None]
    if not rows or not cols:
        return None, None, None, f'row "{item.get("row")}" or column "{item.get("col")}" is not on page {item["page"]}'
    middle = lambda r: ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)

    def distance(choice):
        quote, row, col = choice
        x, y = middle(union(quote))
        total = 0
        if row:
            total += abs(middle(row)[1] - y) + (500 if row.x0 > x else 0)
            total += 0.02 * abs(middle(row)[0] - x)
        if col:
            total += abs(middle(col)[0] - x) + (500 if middle(col)[1] > y else 0)
            total += 0.02 * abs(middle(col)[1] - y)
        return total

    best = min(((q, r, c) for q in quotes for r in rows for c in cols), key=distance)
    return *best, ""


def picture(doc, number, quote, row, col):
    copy = pymupdf.open()
    copy.insert_pdf(doc, from_page=number - 1, to_page=number - 1)
    page = copy[0]
    for rect, colour in [(b, (1, .8, 0)) for b in quote] + [(b, (.2, .5, 1)) for b in (row, col) if b]:
        page.draw_rect(rect + (-2, -1, 2, 1), color=colour, fill=colour, fill_opacity=.3, width=1)
    area = union(quote + [b for b in (row, col) if b])
    clip = pymupdf.Rect(0, area.y0 - 25, page.rect.width, area.y1 + 25) & page.rect
    return base64.b64encode(page.get_pixmap(dpi=110, clip=clip).tobytes("png")).decode()


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ask = argparse.ArgumentParser()
    ask.add_argument("key", type=Path)
    ask.add_argument("datasheets", type=Path)
    ask.add_argument("--html", type=Path)
    args = ask.parse_args()
    key = json.loads(args.key.read_text(encoding="utf-8"))
    docs, pages, problems, checked, out = {}, {}, [], 0, []
    for part in key["parts"]:
        name = part["datasheet"]
        doc = docs.setdefault(name, pymupdf.open(args.datasheets / name))
        shown = [f["value"] if f.get("value") else f"[{k.upper()}?]"
                 for k, f in part["fields"].items() if f.get("expect") != "absent"]
        out.append(f'<section><h2>{html.escape(part["manufacturer"])} {html.escape(part["part_number"])}</h2>'
                   f'<p class=d>RES {html.escape(" ".join(shown))}</p>')
        for field, answer in part["fields"].items():
            if answer.get("expect") == "absent":
                continue
            if answer.get("value") and not answer["evidence"]:
                problems.append(f'{part["part_number"]} {field}: no evidence')
            out.append(f'<details><summary><b>{field}</b> {html.escape(answer.get("value") or "should be flagged")}'
                       f' <i>{html.escape(answer.get("why", ""))}</i></summary>')
            for item in answer["evidence"]:
                page = pages.setdefault((name, item["page"]), Page(doc[item["page"] - 1]))
                quote, row, col, problem = locate(page, item)
                checked += 1
                if problem:
                    problems.append(f'{part["part_number"]} {field}: {problem}')
                    continue
                if args.html:
                    out.append(f'<p>Page {item["page"]}: “{html.escape(item["quote"])}” {html.escape(item.get("note", ""))}</p>'
                               f'<img loading=lazy src="data:image/png;base64,{picture(doc, item["page"], quote, row, col)}">')
            out.append("</details>")
        out.append("</section>")
    if args.html:
        args.html.parent.mkdir(exist_ok=True)
        args.html.write_text(
            "<!doctype html><meta charset=utf-8><title>Answer key check</title><style>body{font:16px system-ui;"
            "max-width:1000px;margin:2rem auto;padding:0 1rem;color:#111;background:#fff}section{border-top:2px solid #ccc}"
            ".d{font:18px monospace;background:#eef;padding:.5rem}img{max-width:100%;border:1px solid #bbb}summary{cursor:pointer;"
            "padding:.3rem 0}i{color:#555}</style><h1>Answer key check</h1><p>Open a field to see its source. Yellow is the "
            "quote; blue is its row and column.</p>" + "\n".join(out), encoding="utf-8")
    print(f"{len(key['parts'])} parts, {checked} quotes checked, {len(problems)} problems")
    for problem in problems:
        print("  ", problem)
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main())
