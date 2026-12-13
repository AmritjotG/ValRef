"""Optional local AI helper (Ollama). It may only SUGGEST, and it is never trusted.

A suggestion is kept only if the quote it gives really is on the page it names and the
value really is supported by that quote. Even then the field is yellow, not green.
"""
import json
import re

import requests

from .model import CHECK, Candidate, Source

HOST = "http://localhost:11434"
SCHEMA = {
    "type": "object",
    "properties": {"value": {"type": "string"}, "page": {"type": "integer"}, "quote": {"type": "string"}},
    "required": ["value", "page", "quote"],
}
QUESTIONS = {
    "type": ("resistor technology. Answer FLM for any film type, MTL for metal strip or foil, "
             "WW for wirewound", r"film|metal|wire"),
    "tolerance": ("resistance tolerance, such as 1%", r"%|tolerance"),
    "voltage": ("maximum working voltage, such as 75V", r"volt|\d\s*V\b"),
    "power": ("rated power, such as 1/10W", r"power|\d\s*W\b"),
}
TYPE_EVIDENCE = {"FLM": r"film", "MTL": r"metal", "WW": r"wire"}


def installed_models():
    """Models Ollama has on this computer. Empty when Ollama is not running."""
    try:
        reply = requests.get(f"{HOST}/api/tags", timeout=2)
        reply.raise_for_status()
        return [m["name"] for m in reply.json().get("models", [])]
    except (requests.RequestException, ValueError):
        return []


def _pages_text(ds, keywords, limit=24000):
    chunks, size = [], 0
    for page in range(1, ds.page_count + 1):
        text = "\n".join(l.text for l in ds.on(page))
        if re.search(keywords, text, re.I) and size + len(text) <= limit:
            chunks.append(f"=== PAGE {page} ===\n{text}")
            size += len(text)
    return "\n".join(chunks)


def verify(ds, key, answer):
    """Return (Source, "") if the answer holds up, else (None, why it was thrown away)."""
    value = str(answer.get("value", "")).strip()
    quote = str(answer.get("quote", "")).strip()
    page = answer.get("page")
    if not value or not quote:
        return None, "The model found nothing."
    if not isinstance(page, int) or not 1 <= page <= ds.page_count:
        return None, "The model named a page that does not exist."
    boxes = ds.quote_boxes(page, quote)
    if not boxes:
        return None, f'The model quoted "{quote}", which is not on page {page}.'
    squash = lambda s: re.sub(r"\s+|±|\.0(?=%)", "", s).lower()
    if key == "type":
        supported = value in TYPE_EVIDENCE and re.search(TYPE_EVIDENCE[value], quote, re.I)
    else:
        # Whole-number match, so "5%" is not accepted on the strength of "0.5%".
        supported = re.search(rf"(?<![\d./]){re.escape(squash(value))}", squash(quote))
    if not supported:
        return None, f'The quote "{quote}" does not show the value "{value}".'
    return Source(page, "suggested by local AI", quote, boxes), ""


def suggest(ds, field, part_number, model):
    """Fill one unresolved field with a verified suggestion. Returns a message for the user."""
    question, keywords = QUESTIONS[field.key]
    prompt = (f"Datasheet text follows. For part number {part_number}, find the {question}. "
              "Reply with the value, the page number, and a short quote copied exactly from that page "
              "that shows the value. If it is not there, reply with empty strings and page 0.\n\n"
              + _pages_text(ds, keywords))
    try:
        reply = requests.post(f"{HOST}/api/chat", timeout=300, json={
            "model": model, "stream": False, "format": SCHEMA,
            "messages": [{"role": "user", "content": prompt}],
            "options": {"temperature": 0, "num_ctx": 8192},
        })
        reply.raise_for_status()
        answer = json.loads(reply.json()["message"]["content"])
    except (requests.RequestException, KeyError, ValueError) as error:
        return f"Could not get an answer from Ollama: {error}"
    source, why = verify(ds, field.key, answer)
    if not source:
        return why
    value = str(answer["value"]).strip()
    others = [c for c in field.candidates if c.value != value]
    field.status = CHECK
    field.value = "" if others else value       # never push aside what the datasheet reader found
    field.sources = field.sources + [source]
    field.candidates = others + [Candidate(value, "suggested by local AI; check the highlighted text")]
    field.how = (f"The local AI suggests {value}. The quoted text is on that page, but nothing proves it "
                 "applies to your part. Please confirm." + (f" Before that: {field.how}" if others else ""))
    return "The AI made a suggestion. It is marked yellow until you confirm it."
