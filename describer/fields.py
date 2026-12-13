"""Fields that are read the same way from any resistor datasheet."""

from .model import CHECK, NA, OK, Candidate, Source

TYPE_WORDS = {
    "FLM": r"\b(thick|thin|metal|carbon|metal[- ]oxide)[- ]+film\b",
    "MTL": r"\bmetal[- ]+(strip|foil|plate|alloy)\b",
    "WW": r"\bwire[- ]?wound\b",
}
ARRAY_WORDS = r"\b(arrays?|networks?|convex|concave|\d+P\d+R)\b"


def type_field(ds, f):
    found = {}
    for label, pattern in TYPE_WORDS.items():
        for page, lines, text in ds.phrase(pattern):
            found.setdefault(label, []).append(
                Source(page, "text", text, [l.box for l in lines]))
    if len(found) == 1:
        label, sources = next(iter(found.items()))
        f.value, f.status, f.sources = label, OK, sources[:3]
        f.how = f'The datasheet says "{sources[0].quote}", which your format writes as {label}.'
    elif found:
        f.status = CHECK
        f.sources = [s[0] for s in found.values()]
        f.candidates = [Candidate(k, f'found "{v[0].quote}" on p.{v[0].page}') for k, v in found.items()]
        f.how = "The datasheet uses wording for more than one type."
    else:
        f.how = "No film, metal strip/foil or wirewound wording found on any page."


def array_field(ds, f):
    hits = ds.phrase(ARRAY_WORDS)
    if hits:
        page, lines, text = hits[0]
        f.status = CHECK
        f.sources = [Source(page, "text", text, [l.box for l in lines])]
        f.candidates = [Candidate(f"A-{n}", f"array of {n}") for n in (2, 4, 8)]
        f.how = f'The datasheet mentions "{text}". Confirm the number of resistors, if this is an array.'
    else:
        f.status = NA
        f.how = (f"Left out. Searched all {ds.page_count} pages for array, network, convex, "
                 "concave and 4P2R-style codes and found none.")
