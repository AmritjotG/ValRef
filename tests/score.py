"""Score the tool against an answer key: each field is correct, flagged or wrong.

    python tests/score.py tests/key/practice.json tests/data/practice [--model NAME] [--json out.json]

correct  filled without help, and it matches the key
flagged  left for a person (yellow or red)
wrong    shown as settled, but it does not match the key. This includes leaving out a field
         that applies, and filling one the datasheet does not settle.
Fields that do not apply to a part are not counted, unless the tool fills one: that is wrong.

This scores what the general reader settles by itself. The app shows those values in yellow until
the reader passes a final exam (general.TRUSTED).
"""
import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from describer import resistor  # noqa: E402
from describer.model import CHECK, MISSING, NA  # noqa: E402
from describer.pdf import Datasheet  # noqa: E402


def judge(answer, field):
    """One of correct, flagged, wrong, extra flag, or None when nothing applies."""
    asked = field.status in (CHECK, MISSING)
    if answer.get("expect") == "absent":
        return None if field.status == NA else "extra flag" if asked else "wrong"
    if asked:
        return "flagged"
    if answer.get("expect") == "flag" or field.status == NA:
        return "wrong"
    return "correct" if field.value == answer["value"] else "wrong"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ask = argparse.ArgumentParser()
    ask.add_argument("key", type=Path)
    ask.add_argument("datasheets", type=Path)
    ask.add_argument("--model")
    ask.add_argument("--only", default="", help="only datasheets whose name contains this")
    ask.add_argument("--json", type=Path)
    args = ask.parse_args()
    total, by_field, by_sheet, sheets, rows = Counter(), {}, {}, {}, []
    for part in json.loads(args.key.read_text(encoding="utf-8"))["parts"]:
        name = part["datasheet"]
        if args.only not in name:
            continue
        if name not in sheets:
            sheets[name] = Datasheet((args.datasheets / name).read_bytes(), name)
        started = time.time()
        result = resistor.analyze(sheets[name], part["part_number"], part["manufacturer"], model=args.model, trust=True)
        took = time.time() - started
        print(f'\n{part["manufacturer"]} {part["part_number"]}  ({took:.0f} s)\n   {resistor.describe(result)}')
        for key, answer in part["fields"].items():
            field = result.get(key)
            verdict = judge(answer, field)
            rows.append({"part": part["part_number"], "field": key, "verdict": verdict, "got": field.value,
                         "status": field.status, "key": answer.get("value"), "how": field.how})
            if not verdict:
                continue
            if verdict == "extra flag":
                total[verdict] += 1
                continue
            for counter in (total, by_field.setdefault(key, Counter()), by_sheet.setdefault(name, Counter())):
                counter[verdict] += 1
            unavoidable = answer.get("expect") == "flag" and verdict == "flagged"
            total["unavoidable"] += unavoidable
            if verdict != "correct" and not unavoidable:
                print(f'   {verdict.upper():8}{key}: got {field.value or "nothing"}, key {answer.get("value") or "flag"}. {field.how[:230]}')
    print()
    for title, table in (("field", by_field), ("datasheet", by_sheet)):
        print(f"{title:20}{'correct':>9}{'flagged':>9}{'wrong':>9}")
        for name, c in table.items():
            print(f"{name:20}{c['correct']:9}{c['flagged']:9}{c['wrong']:9}")
        print()
    count = total["correct"] + total["flagged"] + total["wrong"]
    print(f"{count} fields: {total['correct']} correct, {total['flagged']} flagged "
          f"({total['unavoidable']} the datasheet does not settle), {total['wrong']} WRONG")
    print(f"Filled correctly without help: {100 * total['correct'] / max(count, 1):.1f}%   "
          f"Unneeded flags on fields that do not apply: {total['extra flag']}")
    if args.json:
        args.json.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return total["wrong"]


if __name__ == "__main__":
    sys.exit(bool(main()))
