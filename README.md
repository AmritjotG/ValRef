# ValRef

**Turns a resistor part number into a library description, and shows exactly where every value came from.**

`CRCW0603270KJNTA` becomes `RES FLM 270k 5% 75V 1/10W 1608`

![A finished lookup: the description, its seven fields and the source of the rated voltage](docs/lookup.png)

*The app itself shows the datasheet page with the value highlighted. It is blurred here because datasheets belong to their manufacturers.*

> **Status: work in progress.** Yageo RC and Vishay D/CRCW datasheets are read by fixed rules. A general
> reader handles other makers. It has not yet passed its exam on unseen datasheets, so every value it finds is
> marked for you to confirm. See [Results so far](#results-so-far).

## Why

I was adding hundreds of parts to a component library and writing every description by hand. A tool should do
that. But a library has to be reliable, so an engineer will always need to check each part.

So ValRef, short for *value references*, doesn't try to replace the check. It makes the check fast: every value comes with its page,
section, table row and quoted text, highlighted on the datasheet.

## Never assume

Anything the tool can't find, or that can be read two ways, is flagged for a person to decide.

| Colour | Meaning |
| --- | --- |
| Green | Found, with its source |
| Yellow | Uncertain. It explains why, and you choose |
| Red | Not found. You may type it, and it is recorded as yours |
| Blue | Chosen or typed by you |
| Grey | Does not apply to this part |

For example, a Yageo `RC0603FR-0710KL` has two fair readings of "rated voltage". The tool shows both and leaves
a visible `[VOLTAGE?]` in the description until you pick one:

![The rated voltage is marked uncertain, offering 31.6 V or 75 V](docs/decision.png)

## Quick start

You need Python 3.10 or newer.

**Windows:** install Python with **Add python.exe to PATH** ticked, then double-click `run.bat`. The first run
installs what it needs, then your browser opens.

**Elsewhere:** `pip install -r requirements.txt && streamlit run app.py`

Then:

1. In the sidebar, save a datasheet once per series, for example maker `Yageo`, series `RC`.
2. Type a part number and manufacturer.
3. Check the sources and settle anything yellow or red.
4. Add the part to the list and export the CSV. Unresolved values stay marked in the file.

**For makers other than Yageo and Vishay**, also install [Ollama](https://ollama.com) and run
`ollama pull gemma4:12b` (about 8 GB). It is free and runs on your own computer. Development uses a graphics
card with 12 GB of memory.

## How it works

![Flow: part number and datasheet, to fixed rules or the general reader, to a value reference, to the engineer's check, to the description](docs/how-it-works.png)

- **Fixed rules** read the two datasheet styles the tool knows. No AI is involved.
- **The general reader** handles everything else:
  1. Code finds the part's rows in the tables and lists the values in them.
  2. A local AI picks which listed value is the voltage, power or body size. It cannot write a value of its own.
  3. Code makes the same choice separately and checks units, ranges and part number codes.
  4. If that doesn't settle the value, it is flagged.
- **Nothing leaves your computer.** The app and the AI model both run locally.

## Confirmed manufacturers

Checked on real part numbers, with nothing filled in wrong: **18 manufacturers, 26 datasheets.**

- **Fixed rules, values can turn green:** Vishay D/CRCW, Yageo RC
- **General reader, you confirm each value:** Bourns, CTS, Everohms, Kamaya, KOA, NIC Components, Panasonic, ROHM,
  Samsung, Stackpole, Susumu, TA-I, TE Connectivity, TT Electronics, Viking, Walsin

[The full list](docs/manufacturers.md) has the series, the datasheet version and what is still left to you.

## Results so far

The general reader is tested like a student. It practises on some datasheets, then its code is frozen and it sits an
exam, once, on datasheets from makers it has never seen. To pass, it must fill in at least 80% of the fields
correctly, with nothing wrong without a warning.

| | First exam | Second exam |
| --- | --- | --- |
| Fields filled in correctly | 27 of 73 (37%) | 84 of 111 (76%) |
| Wrong, without a warning | 5 | 2 |

**It has not passed yet, so nothing it reads turns green by itself.** Both wrong values in the second exam were on
one part, a jumper whose code the reader did not know.

What the exams exposed has since been fixed, with rules that name no maker. On all 24 datasheets used so far, the
reader now fills in 432 of 461 fields (94%) and flags the other 29, with none wrong. That shows the fixes work. It
does not predict a new maker, because those datasheets were used to make them.

The raw results, answer keys and frozen code hashes are in [`tests/key/`](tests/key).

## Description format

`RES [type] [resistance] [tolerance] [rated voltage] [rated power] [A-n] [size]`

- **Type:** `FLM` (any film), `MTL` (metal strip or foil), `WW` (wirewound)
- **Resistance:** `1k2`, `0R02`
- **Power:** a fraction, such as `1/10W`
- **A-n:** arrays only, the number of resistors
- **Size:** true metric, so imperial 0603 is `1608`. `SMT` or `THT` if it is not a standard chip size
- **Jumpers:** `RES FLM 0R 1608`, with no ratings

## Limits

- Resistors only for now. The general reader covers film chip resistors and arrays, not wirewound, through-hole,
  MELF or current-sense parts.
- The fixed rules were tested on two documents: Yageo RC_L (V.11) and Vishay D/CRCW (document 20008). Other series
  from those makers may not be read.
- An extra letter that the datasheet does not explain can be read as the shorter part number. Check that the part
  number is complete.
- Scanned pages, and values shown only in graphs or drawings, are not read.
- Your choices and export list last while the page is open. Export before closing it.

## For developers

| Path | What it does |
| --- | --- |
| `app.py` | The app |
| `describer/resistor.py` | Resistor fields, description format, and choice of reader |
| `describer/layout_yageo.py`, `layout_vishay.py` | Fixed rules, one file per datasheet style |
| `describer/general.py`, `tables.py`, `ordering.py` | The general reader, its tables and its part number codes |
| `describer/pdf.py` | PDF text with positions, and highlighting |
| `tests/score.py`, `tests/key/` | The exam scorer and answer keys |

Run the tests with `pip install pytest`, then `python -m pytest tests`. Datasheets are not included, so tests that
need one are skipped until you save it as `tests/data/rc.pdf` (Yageo) or `tests/data/crcw.pdf` (Vishay).

## Next

1. A third exam, on makers the reader has never seen.
2. Vishay's lead-free D/CRCW e3 datasheet.
3. Capacitors.

## Who made this

A personal project by A.G., containing no employer material. I set the requirements, rules and tests, and checked
the practice and exam answer keys. [Claude Code](https://claude.com/claude-code) helped write the code.

## Licence

[AGPL-3.0](LICENSE), to match [PyMuPDF](https://github.com/pymupdf/PyMuPDF), which reads the PDFs.
