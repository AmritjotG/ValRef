"""Small, exact conversions. No datasheet reading happens here."""
import math
import re
from fractions import Fraction

E24 = [1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0,
       3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1]
E96 = [round(10 ** (i / 96), 2) for i in range(96)]

# Industry naming: imperial code -> (metric code, nominal length mm, nominal width mm).
# This is a convention, not something a datasheet prints, so callers check it against the
# body dimensions in the datasheet before trusting it.
CHIP_SIZES = {
    "0075": ("03015", 0.30, 0.15), "0100": ("0402", 0.40, 0.20),
    "0201": ("0603", 0.60, 0.30), "0402": ("1005", 1.00, 0.50),
    "0603": ("1608", 1.60, 0.80), "0805": ("2012", 2.00, 1.25),
    "1206": ("3216", 3.20, 1.60), "1210": ("3225", 3.20, 2.50),
    "1218": ("3246", 3.20, 4.60), "2010": ("5025", 5.00, 2.50),
    "2512": ("6332", 6.30, 3.20),
}

_MULTIPLIER = {"R": 1.0, "K": 1e3, "M": 1e6}


def decode_rkm(code):
    """'9K76' -> 9760.0. Returns None when the code has no single R, K or M."""
    m = re.fullmatch(r"(\d*)([RKM])(\d*)", code.upper())
    if not m or not (m[1] or m[3]):
        return None
    return float(f"{m[1] or 0}.{m[3] or 0}") * _MULTIPLIER[m[2]]


def format_resistance(ohms):
    """1200 -> '1k2', 0.02 -> '0R02'."""
    if ohms == 0:
        return "0R"
    unit, value = ("M", ohms / 1e6) if ohms >= 1e6 else ("k", ohms / 1e3) if ohms >= 1e3 else ("R", ohms)
    whole, _, fraction = f"{value:.6f}".rstrip("0").rstrip(".").partition(".")
    return f"{whole}{unit}{fraction}"


def format_volts(v):
    return f"{v:.0f}V" if v >= 100 else f"{v:.3g}V"


def watts(text):
    """'1/10 W' -> 0.1"""
    return float(Fraction(re.sub(r"[^\d/.]", "", text)))


def in_series(ohms, series):
    """Is the value a standard E24 (or E24/E96) value?"""
    mantissa = round(ohms / 10 ** math.floor(math.log10(ohms) + 1e-9), 2)
    allowed = E24 + (E96 if "E96" in series else [])
    return any(abs(mantissa - a) < 0.001 for a in allowed)
