"""Reading tables and lists of codes, on made-up pages. Every page is drawn here, none is real."""
import pymupdf
import pytest

from describer import ordering
from describer.general import Part
from describer.tables import Tables, entries, title

HELV = pymupdf.Font("helv")
COLUMNS = (40, 130, 220, 310, 400)


class Sheet:
    def __init__(self):
        self.doc = pymupdf.open()
        self.page = None
        self.add_page()

    def add_page(self):
        self.page = self.doc.new_page(width=600, height=700)

    def text(self, x, y, text, size=8):
        writer = pymupdf.TextWriter(self.page.rect)
        writer.append((x, y), text, font=HELV, fontsize=size)
        writer.write_text(self.page)

    def rule(self, y, x0=36, x1=480):
        self.page.draw_line((x0, y), (x1, y))

    def row(self, y, values, columns=COLUMNS):
        for x, value in zip(columns, values):
            if value:
                self.text(x, y, value)

    def boxes(self, top, rows, height=20, width=90):
        for r, values in enumerate(rows):
            for c, value in enumerate(values):
                box = pymupdf.Rect(40 + width * c, top + height * r, 40 + width * (c + 1), top + height * (r + 1))
                self.page.draw_rect(box)
                self.text(box.x0 + 4, box.y0 + 13, value)

    def tables(self):
        return Tables(self.doc.tobytes())


def row_of(tables, name, page=None):
    label = next(c for c in tables.cells if c.ruled and c.text.startswith(name) and page in (None, c.page))
    return {e.heading: e.cell.text for e in entries(tables, label)[1]}


def lines_only():
    """A table with three horizontal lines and nothing between its columns."""
    s = Sheet()
    s.rule(100)
    s.row(112, ["Type", "Rated", "Max. Working", "Max. Overload"])
    s.row(122, ["", "Power (W)", "Voltage (V)", "Voltage (V)"])
    s.rule(128)
    s.row(140, ["AB03", "0.1", "75", "150"])
    s.row(154, ["AB05", "0.125", "150", "300"])
    s.row(168, ["AB06", "0.25", "200", "400"])
    s.rule(175)
    return s


def test_table_without_column_lines():
    assert row_of(lines_only().tables(), "AB05") == {
        "Rated Power (W)": "0.125", "Max. Working Voltage (V)": "150", "Max. Overload Voltage (V)": "300"}


def test_value_printed_between_two_rows_belongs_to_neither():
    s = lines_only()
    s.row(200, ["AB10", "", "", ""])
    tables = s.tables()
    assert "AB10" not in [c.text for c in tables.cells if c.ruled]      # outside the table
    s = Sheet()
    s.rule(100)
    s.row(112, ["Type", "Power (W)", "Voltage (V)"])
    s.rule(118)
    s.row(130, ["AB03", "0.1", ""])
    s.row(137, ["", "", "75"])
    s.row(144, ["AB05", "0.125", ""])
    s.rule(150)
    tables = s.tables()
    assert "75" not in row_of(tables, "AB03").values() and "75" not in row_of(tables, "AB05").values()


def test_two_headings_over_one_column_are_refused():
    s = Sheet()
    s.rule(100)
    s.row(112, ["Type", "Power (W)", "Voltage (V)"], (40, 130, 180))
    s.rule(118)
    s.row(130, ["AB03", "0.1 and 75 in one wide line"])
    s.row(144, ["AB05", "0.2 and 150 in one wide line"])
    s.rule(150)
    assert not [c for c in s.tables().cells if c.ruled]


def test_open_outer_sides():
    s = Sheet()
    for y in (100, 120, 140, 160):
        s.rule(y, 36, 306)
    for x in (126, 216):
        s.page.draw_line((x, 100), (x, 160))
    for i, values in enumerate((["Type", "Power (W)", "Voltage (V)"], ["AB03", "0.1", "75"], ["AB05", "0.125", "150"])):
        s.row(113 + 20 * i, values)
    assert row_of(s.tables(), "AB03") == {"Power (W)": "0.1", "Voltage (V)": "75"}


def test_table_goes_on_over_the_page():
    s = Sheet()
    s.text(40, 95, "High Power Ratings", 12)
    s.boxes(100, [["Type", "Power (W)", "Voltage (V)"], ["AB03", "0.1", "75"]])
    s.add_page()
    s.boxes(60, [["AB05", "0.125", "150"], ["AB06", "0.25", "200"]])
    tables = s.tables()
    assert row_of(tables, "AB06") == {"Power (W)": "0.25", "Voltage (V)": "200"}
    label = next(c for c in tables.cells if c.text == "AB06")
    assert title(tables, label).text == "High Power Ratings"


def test_a_row_stops_at_the_next_part():
    s = Sheet()
    s.boxes(100, [["Type", "Power (W)", "Type", "Power (W)"], ["AB03", "0.1", "AB03S", "0.25"],
                  ["AB05", "0.125", "AB05S", "0.5"]])
    assert list(row_of(s.tables(), "AB03").values()) == ["0.1"]


def test_footnote_marks_are_not_part_of_a_value():
    s = Sheet()
    s.boxes(100, [["Type", "Tolerance"], ["AB03", "5%"], ["AB05", "1%"]])
    s.text(146, 129, "1", 4.5)
    assert row_of(s.tables(), "AB03") == {"Tolerance": "5%"}


def legend(power=True):
    """T means both 0.01% and 1 W, depending on its place."""
    s = Sheet()
    lists = [("Size", ["03: 0603", "12: 2512"]), ("Tolerance", ["T: ±0.01%", "F: ±1%"]),
             ("Packaging", ["T: Tape", "B: Bulk"])]
    if power:
        lists.append(("Power", [": Standard", "X: 1/10W", "T: 1W"]))
    for i, (name, lines) in enumerate(lists):
        box = pymupdf.Rect(40 + 100 * i, 100, 130 + 100 * i, 160)
        s.page.draw_rect(box)
        s.text(box.x0 + 4, 95, name)
        for n, line in enumerate(lines):
            s.text(box.x0 + 4, 115 + 14 * n, line)
    return s.tables()


@pytest.mark.parametrize("number,tolerance,power", [
    ("AB12FTT1000", "±1%", "1W"), ("AB12TTT1000", "±0.01%", "1W"), ("AB03FBX1001", "±1%", "1/10W"),
    ("AB03FT1001", "±1%", "Standard")])
def test_every_character_is_read_in_its_own_place(number, tolerance, power):
    reading = ordering.read(legend(), number, "")
    assert reading.value == number[-4:]
    assert reading.pick("is_tolerance")[1].meaning == tolerance and reading.pick("is_power")[1].meaning == power


def test_an_unexplained_character_means_no_reading():
    assert ordering.read(legend(), "AB12FTTZ1000", "") is None
    assert ordering.read(legend(power=False), "AB12FTT1000", "") is None


def test_table_titles_name_the_variant():
    group = ordering.Group("Function", [ordering.Code(c, m, None) for c, m in
                                        (("L", "Standard & High Precision"), ("P", "High Power"), ("H", "Ultra High Power"))],
                           1, (0, 0, 1, 1))
    chosen = lambda text: [c.code for c in ordering.title_choices(text, group)]
    assert chosen("Standard Electrical Specifications") == ["L"]
    assert chosen("High Precision Electrical Specifications") == ["L"]
    assert chosen("High Power Ratings") == ["P"]
    assert chosen("High Power & Ultra High Power Ratings") == ["P", "H"]
    assert chosen("Dimensions") == []


def test_another_size_with_the_same_digits_is_not_this_part():
    s = Sheet()
    s.boxes(100, [["Type", "Power"], ["CR-03", "1/10W"], ["CR-10", "1/3W"]])
    assert [c.text for c in Part(s.tables(), "CR-03FL7---10R").labels] == ["CR-03"]


def test_a_part_with_a_different_looking_name_is_not_a_heading():
    s = Sheet()
    s.boxes(100, [["Type", "L", "W"], ["ABXG", "0.40±0.02", "0.20±0.02"], ["AB1G", "0.60±0.03", "0.30±0.03"],
                  ["AB2G", "1.00±0.05", "0.50±0.05"]])
    assert row_of(s.tables(), "AB2G") == {"L": "1.00±0.05", "W": "0.50±0.05"}


def test_tolerances_over_columns_stay_headings():
    s = Sheet()
    s.boxes(100, [["Type", "Range", "Range"], ["Type", "±1%", "±5%"], ["AB1G", "10Ω-1MΩ", "1Ω-10MΩ"],
                  ["AB2G", "10Ω-1MΩ", "1Ω-10MΩ"]])
    assert list(row_of(s.tables(), "AB2G")) == ["Range / ±1%", "Range / ±5%"]


def test_shading_behind_each_line_does_not_split_a_heading():
    s = Sheet()
    for c, lines in enumerate((["Type"], ["Max Working", "Voltage"], ["Max Overload", "Voltage"])):
        x = 41.5 + 90 * c
        for n, line in enumerate(lines):
            s.page.draw_rect(pymupdf.Rect(x, 106 + 12 * n, x + 87, 118 + 12 * n), color=None, fill=(0.8, 0.9, 1))
            s.text(x + 5, 115 + 12 * n, line)
    for y in (100, 140, 160, 180):
        s.rule(y, 40, 310)
    for x in (40, 130, 220, 310):
        s.page.draw_line((x, 100), (x, 180))
    for y, values in ((153, ["AB03", "75V", "150V"]), (173, ["AB05", "150V", "300V"])):
        s.row(y, values, (46, 136, 226))
    assert row_of(s.tables(), "AB05") == {"Max Working Voltage": "150V", "Max Overload Voltage": "300V"}


def test_a_small_tag_inside_a_cell_does_not_hide_its_text():
    s = Sheet()
    s.boxes(100, [["Type", "Power (W)"], ["AB03", "0.1"], ["", "0.125"]])
    s.page.draw_rect(pymupdf.Rect(43, 146, 57, 152))
    s.text(44, 151, "NEW", 4)
    s.text(70, 153, "AB05")
    assert row_of(s.tables(), "AB05")["Power (W)"] == "0.125"


def test_sizes_across_the_top_with_one_small_table_each():
    s = Sheet()
    s.boxes(100, [["Chip Size", "0603"], ["Tolerance", "1"], ["Max Voltage", "100 V"], ["Rated Power", "0.1 W"]])
    assert row_of(s.tables(), "0603") == {"Tolerance": "1", "Max Voltage": "100 V", "Rated Power": "0.1 W"}


def test_grid_that_is_only_a_picture_is_read_from_the_cell_edges():
    s = Sheet()
    parts = []
    for r, values in enumerate((["Type", "Power", "Voltage"], ["AB03", "0.1W", "75V"], ["AB05", "0.125W", "150V"])):
        for c, value in enumerate(values):
            x, y = 40 + 90 * c, 700 - 120 - 20 * r       # PDF coordinates run upwards
            parts.append(f"q {x} {y} 89.6 19.6 re W n BT /helv 8 Tf {x + 4} {y + 6} Td ({value}) Tj ET Q")
    s.page.insert_font(fontname="helv")
    xref = s.doc.get_new_xref()
    s.doc.update_object(xref, "<<>>")
    s.doc.update_stream(xref, "\n".join(parts).encode())
    s.page.set_contents(xref)
    assert row_of(s.tables(), "AB05") == {"Power": "0.125W", "Voltage": "150V"}


def scattered_legend(example="AB 0603 D 100R D 1"):
    """D is a tolerance and a temperature coefficient, and the boxes are not in part number order."""
    s = Sheet()
    s.text(40, 60, example)
    for x, y, name, rows in ((40, 100, "Size", [["0402", "0603"], ["0805", "1206"]]),
                             (40, 200, "Tolerance", [["D", "±0.5%"], ["F", "±1%"]]),
                             (300, 100, "Packaging", [["1", "1K REEL"], ["Blank", "Standard reel"]]),
                             (300, 200, "TCR", [["D", "15PPM"], ["E", "25PPM"]])):
        s.text(x, y - 5, name)
        for r, (a, b) in enumerate(rows):
            for c, value in enumerate((a, b)):
                box = pymupdf.Rect(x + 60 * c, y + 20 * r, x + 60 * (c + 1), y + 20 * (r + 1))
                s.page.draw_rect(box)
                s.text(box.x0 + 3, box.y0 + 13, value)
    return s.tables()


@pytest.mark.parametrize("number,value,tolerance", [
    ("AB0603D100RD1", "100R", "D"), ("AB0603F10KD", "10K", "F"), ("AB0603F5K1D", "5K1", "F"), ("AB1206D47RE", "47R", "D")])
def test_the_printed_example_gives_the_order(number, value, tolerance):
    reading = ordering.read(scattered_legend(), number, "")
    assert reading.value == value and reading.pick("is_tolerance")[1].code == tolerance


def test_without_an_example_the_order_is_not_guessed():
    assert ordering.read(scattered_legend(example="Ordering"), "AB0603F5K1D", "") is None
    assert ordering.read(scattered_legend(), "AB0603F5K1X", "") is None


def test_codes_with_a_dash_but_not_ranges():
    assert ordering._read(["F - ±1%"], 1, (0, 0, 1, 1))[0].code == "F"
    assert not ordering._read(["10 - 1M", "10R - 1M0"], 1, (0, 0, 1, 1))


def test_dashes_without_spaces_in_code_lists():
    read = lambda *lines: [(c.code, c.meaning) for c in ordering._read(list(lines), 1, (0, 0, 1, 1))]
    assert read("J-±5%", "T- Paper Tape") == [("J", "±5%"), ("T", "Paper Tape")]
    assert read("34-0603*4", "10-0805(2012) 1/8W") == [("34", "0603*4"), ("10", "0805(2012) 1/8W")]
    assert read("E-24", "55-155", "10-100K") == []


def test_headings_above_a_gap_left_by_small_label_boxes():
    """The shaded box behind a label can be shorter than its row."""
    s = Sheet()
    for c, name in enumerate(("Type", "L", "W")):
        s.page.draw_rect(pymupdf.Rect(40 + 70 * c, 100, 108 + 70 * c, 114), fill=(.8, .8, .8))
        s.text(45 + 70 * c, 111, name)
    for r, values in enumerate((("AB03", "1.60", "0.80"), ("AB05", "2.00", "1.25"))):
        top = 119 + 27 * r
        s.page.draw_rect(pymupdf.Rect(40, top + 7, 108, top + 21), fill=(.8, .8, .8))
        s.text(45, top + 17, values[0])
        for c in (1, 2):
            s.page.draw_rect(pymupdf.Rect(40 + 70 * c, top, 110 + 70 * c, top + 27))
            s.text(45 + 70 * c, top + 17, values[c])
    assert row_of(s.tables(), "AB05") == {"L": "2.00", "W": "1.25"}
    assert row_of(s.tables(), "AB03") == {"L": "1.60", "W": "0.80"}


def test_one_code_for_several_rows():
    s = Sheet()
    for x0, y0, x1, y1, value in ((40, 100, 130, 120, "Code"), (130, 100, 220, 120, "Description"), (40, 120, 130, 160, "T"),
                                  (130, 120, 220, 140, "Paper Tape"), (130, 140, 220, 160, "Plastic Tape"),
                                  (40, 160, 130, 180, "G"), (130, 160, 220, 180, "Large Reel")):
        s.page.draw_rect(pymupdf.Rect(x0, y0, x1, y1))
        s.text(x0 + 4, (y0 + y1) / 2 + 3, value)
    assert {"T": "Paper Tape", "G": "Large Reel"} in [{c.code: c.meaning for c in g.codes} for g in ordering.groups(s.tables())]
