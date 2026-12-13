"""The general reader, on a made-up datasheet and a pretend AI. Needs neither Ollama nor a real PDF."""
import pymupdf
import pytest

from describer import general, resistor
from describer.model import CHECK, MISSING, NA, OK
from describer.pdf import Datasheet

TEXT = ["Ordering", "ABC03-103J: size, resistance code, tolerance", "J = ±5%", "F = ±1%",
        "103 = 10k ohms", "1002 = 10k ohms", "000 = jumper", "R marks the decimal point, 4R7 = 4.7 ohms"]
HEAD = ["Type", "Size (inch)", "L (mm)", "W (mm)", "Max. working voltage", "Max. overload voltage",
        "Rated power (W)", "Range"]
ROWS = [["ABC03", "0603", "1.60±0.10", "0.80±0.10", "75V", "150V", "0.1", "1R - 1M"],
        ["ABC10", "0805", "2.00±0.10", "1.25±0.10", "150V", "300V", "0.125", "1R - 1M"]]


def analyze(ds, part_number, manufacturer):
    """What the reader settles by itself, before the app turns it yellow."""
    return resistor.analyze(ds, part_number, manufacturer, trust=True)


def sheet(title="Thick film chip resistors", head=HEAD, rows=ROWS, text=TEXT):
    doc = pymupdf.open()
    page = doc.new_page(width=800)
    page.insert_text((50, 50), title, fontsize=16)
    writer = pymupdf.TextWriter(page.rect)
    helv = pymupdf.Font("helv")
    for i, line in enumerate(text):
        writer.append((50, 260 + 16 * i), line, font=helv, fontsize=9)
    for r, row in enumerate([head, *rows]):
        for c, value in enumerate(row):
            box = pymupdf.Rect(40 + 90 * c, 80 + 25 * r, 130 + 90 * c, 105 + 25 * r)
            page.draw_rect(box)
            writer.append((box.x0 + 4, box.y0 + 16), value, font=helv, fontsize=7)
    writer.write_text(page)
    return Datasheet(doc.tobytes(), "made-up.pdf")


def pretend(monkeypatch, codes, wanted):
    """An AI that splits the part number as told and picks the lines whose headings are named."""
    def ask(prompt, schema, model):
        if "voltage" not in schema["properties"]:
            return dict(zip(general.CODES, codes), other_codes="")
        listing = [l for l in prompt.splitlines() if " => " in l]
        line = lambda words: next((int(l.split(".")[0]) for l in listing if words in l.split(" => ")[0]), 0)
        return {k: line(words) for k, words in wanted.items()}
    monkeypatch.setattr(general, "ask", ask)


RIGHT = {"voltage": "working", "power": "Rated power", "length": "L (mm)", "width": "W (mm)"}


def test_a_part_is_read_with_sources(monkeypatch):
    pretend(monkeypatch, ("ABC", "03", "103", "J", ""), RIGHT)
    ds = sheet()
    result = analyze(ds, "ABC03-103J", "")
    assert resistor.describe(result) == "RES FLM 10k 5% 75V 1/10W 1608"
    for f in result.fields:
        if f.status == OK:
            assert f.sources and all(s.boxes and s.quote for s in f.sources), f.key


def test_nothing_is_green_until_the_reader_is_trusted(monkeypatch):
    pretend(monkeypatch, ("ABC", "03", "103", "J", ""), RIGHT)
    monkeypatch.setattr(general, "TRUSTED", False)
    result = resistor.analyze(sheet(), "ABC03-103J", "")
    assert resistor.describe(result) == "RES [FLM?] [10k?] [5%?] [75V?] [1/10W?] [1608?]"
    for f in result.open_fields:
        assert [c.value for c in f.candidates] == [f.value] and f.sources and "confirm" in f.how


def test_a_wrong_ai_choice_is_never_green(monkeypatch):
    pretend(monkeypatch, ("ABC", "03", "103", "J", ""),
            {"voltage": "overload", "power": "working", "length": "Rated power", "width": "Range"})
    result = analyze(sheet(), "ABC03-103J", "")
    assert result.get("voltage").status == CHECK and result.get("power").status == CHECK
    assert "150V" in [c.value for c in result.get("voltage").candidates]


def test_invented_codes_are_not_accepted(monkeypatch):
    pretend(monkeypatch, ("ABC", "03", "472", "J", ""), RIGHT)
    result = analyze(sheet(), "ABC03-103J", "")
    assert result.get("resistance").status == MISSING and result.get("tolerance").status == MISSING


def test_undefined_tolerance_letter_stays_red(monkeypatch):
    pretend(monkeypatch, ("ABC", "03", "103", "G", ""), RIGHT)
    assert analyze(sheet(), "ABC03-103G", "").get("tolerance").status == MISSING


def test_a_longer_number_is_another_part(monkeypatch):
    pretend(monkeypatch, ("ABC", "100", "103", "J", ""), RIGHT)
    result = analyze(sheet(), "ABC100-103J", "")
    assert all(f.status == MISSING for f in result.fields)


def test_another_series_is_refused(monkeypatch):
    pretend(monkeypatch, ("XYZ", "0603", "103", "J", ""), RIGHT)
    assert all(f.status == MISSING for f in analyze(sheet(), "XYZ0603-103J", "").fields)


def test_jumper(monkeypatch):
    pretend(monkeypatch, ("ABC", "03", "000", "J", ""), RIGHT)
    result = analyze(sheet(), "ABC03-000J", "")
    assert resistor.describe(result) == "RES FLM 0R 1608"
    assert result.get("power").status == NA


def test_out_of_range_is_flagged(monkeypatch):
    pretend(monkeypatch, ("ABC", "03", "106", "J", ""), RIGHT)
    assert analyze(sheet(), "ABC03-106J", "").get("resistance").status == CHECK


def test_several_powers_are_all_offered(monkeypatch):
    head = HEAD[:6] + ["Power low (W)", "Power high (W)"]
    rows = [row[:6] + ["0.063", "0.1"] for row in ROWS]
    pretend(monkeypatch, ("ABC", "03", "103", "J", ""), {**RIGHT, "power": "Power low"})
    power = analyze(sheet(head=head, rows=rows), "ABC03-103J", "").get("power")
    assert power.status == CHECK and [c.value for c in power.candidates] == ["1/16W", "1/10W"]


@pytest.mark.parametrize("title", ["Current sensing chip resistors", "Wirewound resistors", "MELF resistors",
                                   "Metal strip chip resistors", "Through-hole film resistors"])
def test_not_supported(title):
    result = analyze(sheet(title), "ABC03-103J", "")
    assert all(f.status == MISSING for f in result.fields) and "Not supported" in result.notes[0]


def test_without_ollama_it_says_so(monkeypatch):
    monkeypatch.setattr(general, "HOST", "http://127.0.0.1:9")
    result = analyze(sheet(), "ABC03-103J", "")
    assert general.NEEDS_AI in result.notes[0] and all(f.status == MISSING for f in result.fields)


@pytest.mark.parametrize("watts,name", [(0.063, "1/16W"), (0.0625, "1/16W"), (0.1, "1/10W"), (0.125, "1/8W"),
                                        (0.031, "1/32W"), (0.4, "0.4W"), (2, "2W"), (0.33, "1/3W")])
def test_power_names(watts, name):
    assert general.power_name(watts) == name


@pytest.mark.parametrize("text,found", [("10Ω - 1MΩ", (10, 1e6)), ("1≤R<10", (1, 10)), ("1R0 – 10M", (1, 1e7)),
                                        ("10 ohms - 1 megohm", (10, 1e6)), ("1Ω~10MΩ", (1, 1e7))])
def test_ranges(text, found):
    assert general.ranges(text) == [pytest.approx(found)]


def test_voltage_exception_for_one_part():
    assert general.volts("50 V (25 V for CAY16-J8)", "CAY16472J8LF") == 25
    assert general.volts("50 V (25 V for CAY16-J8)", "CAY16103J4LF") == 50
    assert general.volts("100V, 200V", "X") is None


def test_an_ai_suggestion_never_replaces_what_the_datasheet_gave(monkeypatch):
    from describer import ai
    from describer.model import Candidate, Field, Source

    class Reply:
        raise_for_status = staticmethod(lambda: None)
        json = staticmethod(lambda: {"message": {"content": '{"value": "150V", "page": 1, "quote": "150V"}'}})

    monkeypatch.setattr(ai, "_pages_text", lambda *a: "")
    monkeypatch.setattr(ai, "verify", lambda *a: (Source(1, "text", "150V", []), ""))
    monkeypatch.setattr(ai.requests, "post", lambda *a, **k: Reply)
    field = Field("voltage", "Rated voltage", value="75V", status=CHECK,
                  candidates=[Candidate("75V", "read from the datasheet")])
    ai.suggest(None, field, "AB03", "model")
    assert field.status == CHECK and field.value == ""
    assert [c.value for c in field.candidates] == ["75V", "150V"]


def test_milliohm_ranges():
    assert general.ranges("100≤R≤330", "Resistance Range / (mΩ)") == [(0.1, 0.33)]
    assert general.ranges("10mΩ - 50mΩ") == [(0.01, 0.05)]
    assert general.ranges("10MΩ - 50MΩ") == [(1e7, 5e7)]
    (low, high), = general.ranges("1Ω≤R<10Ω")
    assert low == 1 and 9.999 < high < 10


def test_power_per_resistor_with_the_package_rating_in_brackets():
    assert general.watts("0.063\n(0.25 W / package)", "Power rating (W/element)") == 0.063
    assert general.watts("0.25 W (package)", "Power rating") is None


def test_a_rating_for_other_resistances_is_left_out():
    from describer.tables import Cell, Entry
    label = Cell(1, (0, 0, 10, 40), "AB03", [(0, 0, 10, 10)])

    def entry(heading, text, top):
        head = Cell(1, (20, -10, 30, 0), heading, [(20, -10, 30, 0)])
        return Entry([head], Cell(1, (20, top, 30, top + 20), text, [(20, top, 30, top + 10)]), 1, label)

    low, high = entry("Power (W)", "0.1", 0), entry("Power (W)", "0.25", 20)
    lines = [low, high, entry("Resistance Range", "1Ω - 1kΩ", 0), entry("Resistance Range", "1.1kΩ - 1MΩ", 20)]
    assert general.for_this_value([low, high], lines, 10e3) == [high]
    assert general.for_this_value([low, high], lines, 100) == [low]
    assert general.for_this_value([low, high], lines, 1e9) == [low, high]      # no row fits: leave it open


def by_size(title="ABC Series thick film chip resistors"):
    """A sheet whose rows are named only by body size, with the series in the title."""
    return sheet(title, rows=[["0603", "0603", *ROWS[0][2:]], ["0805", "0805", *ROWS[1][2:]]])


def test_rows_named_by_size_belong_to_the_only_series(monkeypatch):
    pretend(monkeypatch, ("ABC", "0603", "103", "J", ""), RIGHT)
    assert resistor.describe(analyze(by_size(), "ABC0603-103J", "")) == "RES FLM 10k 5% 75V 1/10W 1608"


@pytest.mark.parametrize("number,series,title", [
    ("ABCQ0603-103J", "ABCQ", "ABC Series thick film chip resistors"),      # a different series
    ("ABCQ0603-103J", "ABC", "ABC Series thick film chip resistors"),       # the AI cut its name short
    ("ABC0603-103J", "ABC", "ABC Series and ABH Series thick film")])       # the sheet covers two
def test_rows_named_by_size_are_not_used_for_another_series(monkeypatch, number, series, title):
    pretend(monkeypatch, (series, "0603", "103", "J", ""), RIGHT)
    result = analyze(by_size(title), number, "")
    assert result.get("voltage").status == MISSING and result.get("power").status == MISSING


def test_a_long_list_is_cut_to_what_the_ai_can_take(monkeypatch):
    from describer.tables import Cell, Entry
    asked = []
    monkeypatch.setattr(general, "ask", lambda prompt, schema, model: asked.append(prompt) or {"voltage": 1, "power": 4999})
    cell = Cell(1, (0, 0, 1, 1), "75V", [(0, 0, 1, 1)])
    lines = [Entry([Cell(1, (0, 0, 1, 1), f"Heading {n}", [(0, 0, 1, 1)])], cell) for n in range(5000)]
    picks = general.pick_lines(lines, "AB03", "model")
    assert len(asked[0]) < general.MOST_TEXT + 2000
    assert picks == {"voltage": lines[0]}


def test_a_refused_question_is_not_called_missing_ai(monkeypatch):
    class Refused:
        status_code = 400
    monkeypatch.setattr(general.requests, "post", lambda *a, **k: Refused)
    assert general.ask("too long", {}, "model") == {}


JUMPERS = TEXT + ["JP = Chip jumper", "TP = Paper tape"]


@pytest.mark.parametrize("number,text", [("ABC03JPTP", JUMPERS), ("ABC03JTN0", TEXT + ["0 = 0Ω"])])
def test_a_jumper_code_from_the_datasheets_own_list(monkeypatch, number, text):
    pretend(monkeypatch, ("ABC", "03", "", "", ""), RIGHT)
    result = analyze(sheet(text=text), number, "")
    assert resistor.describe(result) == "RES FLM 0R 1608"
    assert {result.get(k).status for k in ("tolerance", "voltage", "power")} == {NA}


def test_ratings_are_not_settled_when_the_resistance_is_unknown(monkeypatch):
    """It could be a jumper the datasheet does not explain, and a jumper has no voltage or power."""
    pretend(monkeypatch, ("ABC", "03", "", "", ""), RIGHT)
    result = analyze(sheet(), "ABC03XQTP", "")
    assert result.get("resistance").status == MISSING
    assert result.get("voltage").status == result.get("power").status == CHECK


def test_a_jumper_code_does_not_hide_a_resistance(monkeypatch):
    pretend(monkeypatch, ("ABC", "03", "103", "J", ""), RIGHT)
    assert analyze(sheet(text=JUMPERS), "ABC03JP103J", "").get("resistance").value != "0R"


def test_split_overload_heading_and_a_pointer_to_another_section(monkeypatch):
    pretend(monkeypatch, ("ABC", "03", "103", "J", ""), RIGHT)
    head = HEAD[:5] + ["Max. Over- Load Voltage", *HEAD[6:], "Rating voltage"]
    result = analyze(sheet(head=head, rows=[r + ["Refer 5.2"] for r in ROWS]), "ABC03-103J", "")
    assert (result.get("voltage").status, result.get("voltage").value) == (OK, "75V")


@pytest.mark.parametrize("line,status", [("Tolerance code: M=20%, K=10%, J=5%", OK), ("Humidity J=5%", MISSING)])
def test_tolerance_letters_without_a_sign(monkeypatch, line, status):
    pretend(monkeypatch, ("ABC", "03", "103", "J", ""), RIGHT)
    text = [t for t in TEXT if "±" not in t] + [line]
    assert analyze(sheet(text=text), "ABC03-103J", "").get("tolerance").status == status


def test_size_from_the_parts_own_row_when_no_size_name_is_printed(monkeypatch):
    pretend(monkeypatch, ("ABC", "03", "103", "J", ""), RIGHT)
    no_names = [[r[0], "-", *r[2:]] for r in ROWS]
    size = analyze(sheet(rows=no_names), "ABC03-103J", "").get("size")
    assert (size.status, size.value) == (OK, "1608")
    clash = [[r[0], "1206", *r[2:]] for r in ROWS]          # a printed name that disagrees still needs a person
    assert analyze(sheet(rows=clash), "ABC03-103J", "").get("size").status == CHECK


def array_sheet(first="Type", text=(), name="ABC34"):
    rows = [[name, "-", "3.20±0.10", "1.60±0.10", "50V", "100V", "0.1", "1R - 1M"],
            [name.replace("34", "22"), "-", "1.00±0.10", "1.00±0.10", "25V", "50V", "0.1", "1R - 1M"]]
    return sheet("Thick film chip resistor arrays", head=[first, *HEAD[1:6], "Power/element (W)", "Range"],
                 rows=rows, text=TEXT + list(text))


def test_number_of_resistors_from_the_list_of_size_codes(monkeypatch):
    pretend(monkeypatch, ("ABC", "34", "103", "J", ""), {**RIGHT, "power": "element"})
    ds = array_sheet(text=["22-0402*2", "34-0603*4"])
    assert resistor.describe(analyze(ds, "ABC34-103J", "")) == "RES FLM 10k 5% 50V 1/10W A-4 3216"


def test_number_of_resistors_from_the_name_when_its_column_says_so(monkeypatch):
    pretend(monkeypatch, ("ABC", "34D", "103", "J", ""), RIGHT)
    said = ["ABC - 2 Resistors / 4 Terminations", "ABC - 4 Resistors / 8 Terminations"]
    told = analyze(array_sheet("Type, # of Elements", said, "ABC34D"), "ABC34D-103J", "").get("array")
    assert (told.status, told.value) == (OK, "A-4")
    assert analyze(array_sheet("Type", said, "ABC34D"), "ABC34D-103J", "").get("array").status == CHECK


@pytest.mark.parametrize("split", [("560", "J"), ("560", "K")])
def test_a_k_is_never_cut_off_the_resistance_code(monkeypatch, split):
    """ABC03J560K is 560k. Read as "560" it would be 56 ohms."""
    pretend(monkeypatch, ("ABC", "03", *split, ""), RIGHT)
    result = analyze(sheet(text=TEXT + ["Tolerance: J = 5%, K = 10%"]), "ABC03J560K", "").get("resistance")
    assert result.status in (CHECK, MISSING) or result.value == "560k"


def test_a_value_outside_every_listed_range_is_flagged(monkeypatch):
    pretend(monkeypatch, ("ABC", "03", "107", "J", ""), RIGHT)
    for heading in ("Range", "Ohmic Range and Tolerance 5%"):
        ds = sheet(head=HEAD[:-1] + [heading])
        assert analyze(ds, "ABC03-107J", "").get("resistance").status == CHECK, heading


def test_a_stray_space_in_a_rating():
    assert general.watts("0. 25", "Rated dissipation (W)") == 0.25
    assert general.watts("0. 25 1", "Rated dissipation (W)") is None
