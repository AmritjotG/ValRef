"""pytest tests/

Tests marked `real` need Yageo's RC_L datasheet saved as tests/data/rc.pdf, and tests marked
`vishay` need Vishay's D/CRCW datasheet saved as tests/data/crcw.pdf (neither is in the repo).
"""
import csv
import io
from pathlib import Path

import pymupdf
import pytest

from describer import ai, export, library, resistor, units
from describer.model import CHECK, MISSING, NA, OK
from describer.pdf import Datasheet

REAL = Path(__file__).parent / "data" / "rc.pdf"
real = pytest.mark.skipif(not REAL.exists(), reason="tests/data/rc.pdf not present")
CRCW = Path(__file__).parent / "data" / "crcw.pdf"
vishay = pytest.mark.skipif(not CRCW.exists(), reason="tests/data/crcw.pdf not present")


def make_pdf(*lines):
    doc = pymupdf.open()
    page = doc.new_page()
    for i, text in enumerate(lines):
        page.insert_text((50, 60 + 30 * i), text)
    return Datasheet(doc.tobytes(), "made-up.pdf")


@pytest.mark.parametrize("ohms,text", [(1200, "1k2"), (0.02, "0R02"), (10_000, "10k"),
                                       (100, "100R"), (4.7, "4R7"), (1e6, "1M"), (0, "0R")])
def test_resistance_format(ohms, text):
    assert units.format_resistance(ohms) == text


def test_part_number_value():
    assert units.decode_rkm("9K76") == pytest.approx(9760)
    assert units.decode_rkm("100") is None      # no decimal letter: do not guess


def test_standard_values():
    assert units.in_series(10_000, "E24/E96")
    assert not units.in_series(10_300, "E24/E96")


def test_wrong_document_gives_nothing():
    result = resistor.analyze(make_pdf("Packing specification", "Reel sizes"), "RC0603FR-0710KL", "Yageo")
    assert all(f.status == MISSING for f in result.fields)
    assert "?" in resistor.describe(result)


def test_ai_answers_are_checked():
    ds = make_pdf("Tolerance 0.5%", "Maximum working voltage 75V")
    ok, _ = ai.verify(ds, "voltage", {"value": "75V", "page": 1, "quote": "working voltage 75V"})
    assert ok
    for key, answer in [
        ("voltage", {"value": "75V", "page": 1, "quote": "voltage 200V"}),       # invented quote
        ("voltage", {"value": "200V", "page": 1, "quote": "working voltage 75V"}),  # wrong value
        ("tolerance", {"value": "5%", "page": 1, "quote": "Tolerance 0.5%"}),      # 5% is not 0.5%
        ("voltage", {"value": "75V", "page": 9, "quote": "working voltage 75V"}),  # no such page
    ]:
        assert ai.verify(ds, key, answer)[0] is None, answer


def test_library_and_csv(tmp_path):
    library.add(b"%PDF-", "a.pdf", "Yageo", "rc", root=tmp_path)
    assert library.find("RC0603FR-0710KL", "yageo", root=tmp_path)["series"] == "RC"
    assert library.find("RC0603FR-0710KL", "Murata", root=tmp_path) is None
    result = resistor.analyze(make_pdf("nothing"), "=1+1", "Yageo")
    row = next(csv.DictReader(io.StringIO(export.to_csv([result]).decode("utf-8-sig"))))
    assert row["needs_review"] == "YES" and row["part_number"] == "'=1+1"


@pytest.fixture(scope="module")
def rc():
    return Datasheet(REAL.read_bytes(), "rc.pdf")


@real
@pytest.mark.parametrize("part,expected", [
    ("RC0603FR-0710KL", "RES FLM 10k 1% [VOLTAGE?] 1/10W 1608"),
    ("RC0603FR-071ML", "RES FLM 1M 1% 75V 1/10W 1608"),
    ("RC0603FR-7W10KL", "RES FLM 10k 1% [VOLTAGE?] 1/5W 1608"),
    ("RC0805JR-074R7L", "RES FLM 4R7 5% [VOLTAGE?] 1/8W 2012"),
    ("RC1206FR-071K2L", "RES FLM 1k2 1% [VOLTAGE?] 1/4W 3216"),
    ("RC1210FR-7W10KL", "RES FLM 10k 1% [VOLTAGE?] [POWER?] 3225"),
    ("RC0603JR-070RL", "RES FLM 0R 1608"),                         # jumper
])
def test_real_descriptions(rc, part, expected):
    assert resistor.describe(resistor.analyze(rc, part, "Yageo")) == expected


@real
def test_real_every_value_has_a_source_on_the_page(rc):
    result = resistor.analyze(rc, "RC0603FR-0710KL", "Yageo")
    for f in result.fields:
        if f.status in (OK, CHECK):
            assert f.sources, f.key
        assert f.status != NA or f.key == "array"
        for s in f.sources:
            assert s.boxes and 1 <= s.page <= rc.page_count


@real
def test_real_odd_value_is_flagged(rc):
    assert resistor.analyze(rc, "RC0603FR-0710K3L", "Yageo").get("resistance").status == CHECK


def test_maker_names(tmp_path):
    library.add(b"%PDF-", "d.pdf", "Vishay", "CRCW", root=tmp_path)
    assert library.find("CRCW0603270KJNTA", "Vishay Dale", root=tmp_path)
    assert library.find("CRCW0603270KJNTA", "Dale", root=tmp_path) is None


@pytest.fixture(scope="module")
def crcw():
    return Datasheet(CRCW.read_bytes(), "crcw.pdf")


@vishay
@pytest.mark.parametrize("part,expected", [
    ("CRCW0603270KJNTA", "RES FLM 270k 5% 75V 1/10W 1608"),
    ("CRCW0805562RFKTA", "RES FLM 562R 1% [VOLTAGE?] 1/8W 2012"),
    ("CRCW040210K0FKTD", "RES FLM 10k 1% [VOLTAGE?] [POWER?] 1005"),
    ("CRCW12184M70JNTK", "RES FLM [4M7?] 5% 200V 1W 3246"),        # above the 2M2 limit for 1218
    ("CRCW251210K0FKTG", "RES FLM 10k 1% [VOLTAGE?] 1W 6332"),
    ("CRCW08050000ZSTA", "RES FLM 0R 2012"),                       # jumper
])
def test_vishay_descriptions(crcw, part, expected):
    assert resistor.describe(resistor.analyze(crcw, part, "Vishay Dale")) == expected


@vishay
def test_vishay_jumper_current(crcw):
    power = resistor.analyze(crcw, "CRCW08050000ZSTA", "Vishay").get("power")
    assert power.status == NA and power.detail == "Jumper, Imax. = 2.5 A" and not power.value


@real
def test_yageo_jumper_current(rc):
    power = resistor.analyze(rc, "RC0603JR-070RL", "Yageo").get("power")
    assert power.status == NA and power.detail == "jumper, Rated Current 1.0A" and not power.value


@vishay
def test_vishay_sources(crcw):
    result = resistor.analyze(crcw, "CRCW0603270KJNTA", "Vishay Dale")
    assert not result.notes
    for f in result.fields:
        if f.key != "array":
            assert f.sources and all(s.boxes for s in f.sources), f.key
    voltage = " ".join(map(str, result.get("voltage").sources))
    assert "column D11/CRCW0603" in voltage and "test 7.1" in voltage


@vishay
def test_vishay_bad_part_numbers(crcw):
    lead_free = resistor.analyze(crcw, "CRCW0603270KJNEA", "Vishay")
    assert all(f.status == MISSING for f in lead_free.fields)
    assert "not a packaging code" in lead_free.notes[0] and "D/CRCW e3" in lead_free.notes[0]
    odd = resistor.analyze(crcw, "CRCW0603270KJKTA", "Vishay")      # 5% is not offered at 100 ppm/K
    assert odd.get("tolerance").status == CHECK
