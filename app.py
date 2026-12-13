"""Run with:  streamlit run app.py"""
import copy
import html

import streamlit as st

from describer import ai, general, library, resistor
from describer.export import to_csv
from describer.model import CHECK, MISSING, NA, OK, USER, Candidate
from describer.pdf import Datasheet

# status -> (label, background, highlight colour on the page)
STYLE = {
    OK: ("✓ Found", "#d9f2d9", (0.2, 0.75, 0.3)),
    USER: ("✎ Set by you", "#d6e8ff", (0.25, 0.55, 1.0)),
    CHECK: ("⚠ Uncertain", "#fff1a8", (1.0, 0.82, 0.0)),
    MISSING: ("✗ Not found", "#ffd6d6", (1.0, 0.3, 0.3)),
    NA: ("– Not applicable", "#e8e8e8", (0.6, 0.6, 0.6)),
}

st.set_page_config(page_title="ValRef", layout="wide")
state = st.session_state
state.setdefault("parts", {})     # added to the export list: key -> Result
state.setdefault("choices", {})   # your decisions, kept per part: key -> {field: value}
state.setdefault("ai", {})        # AI suggestions per part: key -> {field: Field}
state.setdefault("results", {})   # what the datasheet said, so each part is read once: key -> Result


@st.cache_resource(show_spinner="Reading datasheet…")
def load(filename, name):
    return Datasheet((library.ROOT / filename).read_bytes(), name)


@st.cache_data(show_spinner=False)
def page_image(filename, page, boxes, colour, crop):
    return load(filename, filename).render(page, boxes, colour, crop=crop)


def banner(text, colour, mono=False):
    font = "font-family:monospace;font-size:1.3rem;" if mono else ""
    st.markdown(f'<div style="background:{colour};color:#111;{font}padding:.45rem .7rem;'
                f'border-radius:6px;margin-bottom:.35rem">{html.escape(text)}</div>',
                unsafe_allow_html=True)


# ------------------------------------------------------------- datasheet library
with st.sidebar:
    st.header("Datasheets")
    st.caption("Upload once per series. After that, a part number and maker are enough.")
    with st.form("upload", clear_on_submit=True):
        upload = st.file_uploader("Datasheet PDF", type="pdf")
        maker = st.text_input("Manufacturer", placeholder="Yageo, Vishay, KOA...")
        series = st.text_input("Series (start of the part number)", placeholder="RC, CRCW, RK73H...")
        if st.form_submit_button("Save datasheet"):
            if not (upload and maker.strip() and series.strip()):
                st.error("Add the PDF, the manufacturer and the series.")
            else:
                library.add(upload.getvalue(), upload.name, maker, series)
                st.success(f"Saved {maker} {series.upper()}.")
    for number, entry in enumerate(library.entries()):
        left, right = st.columns([4, 1])
        left.write(f"**{entry['manufacturer']} {entry['series']}**  \n{entry['name']}")
        if right.button("✕", key=f"remove{number}", help="Remove this datasheet"):
            library.remove(entry)
            st.rerun()

# ------------------------------------------------------------- look up a part
st.title("ValRef")
st.caption("Resistors. Every value shows where it came from; nothing uncertain is filled in silently.")
with st.form("lookup"):
    a, b = st.columns(2)
    part_number = a.text_input("Part number", placeholder="RC0603FR-0710KL or CRCW0603270KJNTA")
    manufacturer = b.text_input("Manufacturer", placeholder="Yageo")
    if st.form_submit_button("Look up", type="primary"):
        state.query = (part_number.strip().upper(), manufacturer.strip())
        state.pop("selected", None)

if "query" in state:
    pn, mfr = state.query
    entry = library.find(pn, mfr) if pn and mfr else None
    if not (pn and mfr):
        st.warning("Enter both a part number and a manufacturer.")
    elif not entry:
        st.warning(f"No saved datasheet for {mfr} {pn}. Upload it in the sidebar.")
    else:
        ds = load(entry["file"], entry["name"])
        key = f"{mfr.lower()}|{pn}|{entry['file']}"
        if key not in state.results:
            with st.spinner("Reading the datasheet. Makers other than Yageo and Vishay use the local AI, "
                            "which can take a minute the first time..."):
                state.results[key] = resistor.analyze(ds, pn, mfr)
        result = copy.deepcopy(state.results[key])
        if any(general.NEEDS_AI in note for note in result.notes):
            del state.results[key]      # try again once Ollama is running
        suggestions = state.ai.get(key, {})
        result.fields = [copy.deepcopy(suggestions.get(f.key, f)) for f in result.fields]
        found = {f.key: copy.deepcopy(f) for f in result.fields}   # before your choices
        for field in result.fields:
            chosen = state.choices.get(key, {}).get(field.key)
            if chosen:
                field.value, field.status = chosen, USER
                offered = {c.value: c.why for c in field.candidates}
                field.how = (f"You picked {chosen} ({offered[chosen]}). " if chosen in offered
                             else f"You typed {chosen}. It was not read from the datasheet. ") + field.how

        for note in result.notes:
            banner(note, STYLE[CHECK][1])
        banner(resistor.describe(result), STYLE[CHECK][1] if result.open_fields else STYLE[OK][1], mono=True)

        left, right = st.columns([2, 3], gap="large")
        with left:
            for field in result.fields:
                label, colour, _ = STYLE[field.status]
                row, button = st.columns([3, 1])
                shown = field.value or " or ".join(c.value for c in field.candidates
                                                   if field.status == CHECK) or field.detail or "—"
                with row:
                    banner(f"{field.label}: {shown}    {label}", colour)
                if button.button("Source", key=f"show{field.key}"):
                    state.selected = field.key

        with right:
            first_open = result.open_fields[0].key if result.open_fields else "resistance"
            selected = state.get("selected", first_open)
            field = result.get(selected)

            st.subheader(f"{field.label}: {STYLE[field.status][0]}")
            st.write(field.how)
            original = found[selected]
            if original.status in (CHECK, MISSING):
                if original.candidates:
                    pick = st.radio(
                        "Choose a value (nothing is pre-selected)", original.candidates, index=None,
                        format_func=lambda c: f"{c.value}  ({c.why})", key=f"pick{key}{selected}")
                else:
                    pick = None
                typed = st.text_input("Or type a value yourself", key=f"type{key}{selected}")
                use, undo = st.columns(2)
                if use.button("Use this value"):
                    value = typed.strip() or (pick.value if isinstance(pick, Candidate) else "")
                    if value:
                        state.choices.setdefault(key, {})[selected] = value
                        state.selected = selected
                        st.rerun()
                    st.error("Choose or type a value first.")
                if field.status == USER and undo.button("Undo my choice"):
                    del state.choices[key][selected]
                    st.rerun()
            if field.status in (CHECK, MISSING) and selected in ai.QUESTIONS:
                models = ai.installed_models()
                if models:
                    model = st.selectbox("Local AI model", models)
                    if st.button("Ask the local AI"):
                        with st.spinner("Asking…"):
                            trial = copy.deepcopy(original)
                            state.message = ai.suggest(ds, trial, pn, model)
                        state.ai.setdefault(key, {})[selected] = trial
                        state.selected = selected
                        st.rerun()
                else:
                    st.caption("Optional: start Ollama to ask a local AI about this field.")
            if "message" in state:
                st.info(state.pop("message"))

            if field.sources:
                index = st.radio("Where it came from", range(len(field.sources)),
                                 format_func=lambda i: str(field.sources[i]), key=f"src{key}{selected}")
                source = field.sources[index or 0]
                colour = STYLE[field.status][2]
                st.image(page_image(entry["file"], source.page, source.boxes, colour, True),
                         caption=f"Page {source.page} of {entry['name']}, zoomed to the source", width="stretch")
                with st.expander("Show the whole page"):
                    st.image(page_image(entry["file"], source.page, source.boxes, colour, False),
                             width="stretch")
            else:
                st.info("No source in this datasheet.")

        if st.button("Add to export list", type="primary"):
            state.parts[key] = result
        elif key in state.parts:
            state.parts[key] = result   # keep the list in step with later choices

# ------------------------------------------------------------- export
if state.parts:
    st.divider()
    st.subheader("Export list")
    st.dataframe([{"Part number": r.part_number, "Description": resistor.describe(r),
                   "Needs review": ", ".join(f.label for f in r.open_fields)}
                  for r in state.parts.values()], hide_index=True)
    st.download_button("Export CSV", to_csv(state.parts.values()), "descriptions.csv",
                       "text/csv", type="primary")
    if st.button("Clear list"):
        state.parts = {}
        st.rerun()
