"""Draws the part numbers for the second exam at random, so that nobody picks the easy or the hard ones.

Every table here is copied by hand from the datasheets. One draw, with a seed fixed beforehand, and no redraws:
three different sizes per datasheet, a random tolerance code (a jumper counts as one), a random listed value in range.
"""
import math
import random

E6 = "10 15 22 33 47 68".split()
E12 = "10 12 15 18 22 27 33 39 47 56 68 82".split()
E24 = "10 11 12 13 15 16 18 20 22 24 27 30 33 36 39 43 47 51 56 62 68 75 82 91".split()
E96 = [str(round(100 * 10 ** (i / 96))) for i in range(96)]
draw = random.Random(20261213)


def value(series, low, high):
    """(digits, power of ten) of a random listed value from low to high ohms."""
    fits = [(d, p) for d in series for p in range(-4, 7) if low * 0.9999 <= int(d) * 10.0 ** p <= high * 1.0001]
    return draw.choice(fits)


def coded(digits, power):
    """103, 1002, 4R7, 43R2: significant digits and the number of zeros, R for a decimal point."""
    return f"{digits}{power}" if power >= 0 else digits[:power] + "R" + digits[power:]


def marked(digits, power):
    """Stackpole's four characters, the multiplier as the decimal point: 4K70, 10K0, R100, 1M00."""
    ohms = int(digits) * 10.0 ** power
    if ohms < 1:
        return f"R{round(ohms * 1000):03d}"
    letter, scale = ("M", 1e6) if ohms >= 1e6 else ("K", 1e3) if ohms >= 1e3 else ("R", 1)
    whole = math.floor(ohms / scale + 1e-9)
    text = f"{ohms / scale:.{3 - len(str(whole))}f}"
    return text.replace(".", letter) if "." in text else text + letter


def tai_rm(size):
    code = draw.choice("JGFDB0")
    pack = "E" if size in ("20", "25") else "T"
    if code == "0":
        return f"RM{size}J{pack}N0"
    if size == "01":
        code = code if code in "JGF" else "F"
        low, high = (10 if code == "G" else 1), 1e6
    elif size == "02":
        code = code if code != "B" else "D"
        low, high = {"D": (100, 1e4), "F": (1, 3e6), "G": (1, 3e6), "J": (1, 1e7)}[code]
    else:
        low, high = {"B": (10, 499e3 if size == "04" else 560e3), "D": (10, 1e6), "F": (1, 1e7),
                     "G": (1, 1e7), "J": (1, 2e7)}[code]
    return f"RM{size}{code}{pack}N" + coded(*value(E24 if code in "JG" else E96, low, high))


def tai_cn(size):
    code = draw.choice("JGF0")
    if code == "0":
        return f"CN{size}JTN0"
    return f"CN{size}{code}TN" + coded(*value(E96 if code == "F" else E24, 3 if code == "J" else 10, 1e6))


KAMAYA = {"06": {"B": (100, 510e3), "D": (10, 1e6), "F": (1, 1e7), "G": (10, 1e6), "J": (1, 1e7)},
          "10": {"B": (100, 510e3), "D": (10, 3.3e6), "F": (1, 1e7), "G": (10, 3.3e6), "J": (1, 1e7)},
          "16": {"B": (100, 510e3), "D": (10, 3.3e6), "F": (1, 1e7), "G": (1, 1e7), "J": (1, 22e6)},
          "20": {"B": (100, 510e3), "D": (10, 3.3e6), "F": (1, 1e7), "G": (1, 1e7), "J": (1, 22e6)},
          "32": {"B": (100, 510e3), "D": (10, 1e6), "F": (1, 1e7), "G": (1, 1e7), "J": (1, 24e6)},
          "35": {"B": (100, 9760), "D": (10, 9760), "F": (1, 9760), "G": (10, 9100), "J": (1, 9100)},
          "50": {"F": (1, 9760), "G": (10, 9100), "J": (1, 9100)}, "63": {"F": (1, 9760), "G": (10, 9100), "J": (1, 9100)}}
K_UP_TO = {"06": 0, "10": 1e6, "16": 1e7, "20": 2.2e6, "32": 1e6, "35": 9760, "50": 9760, "63": 9760}


def kamaya(size):
    pack = {"06": "PA", "10": "TH", "16": "TP", "20": "TP", "32": "TP"}.get(size, "TE")
    code = draw.choice([*KAMAYA[size], "JP"])
    if code == "JP":
        return f"RMC{size}JP{pack}"
    digits, power = value(E24 if code in "GJ" else E96, *KAMAYA[size][code])
    k = code in "BDF" and 10 <= int(digits) * 10.0 ** power <= K_UP_TO[size]
    return f"RMC{size}{'K' if k else '-'}{coded(digits, power)}{code}{pack}"


def nic(size):
    code = draw.choice("JKM")
    return f"NRCP{size}{code}{coded(*value({'J': E24, 'K': E12, 'M': E6}[code], 10, 1e6))}TRQF"


def stackpole(name):
    code = draw.choice("FJZ")
    if code == "Z":
        return f"{name}ZT0R00"
    small = name[4:]
    low = 10 if small == "01005" else 0.1 if name[:4] == "RMCF" and small not in ("0201", "0402") else 1
    high = 1e6 if small == "01005" else 22e6 if name in ("RMCF0402", "RMCF0603", "RMCF0805", "RMCF1206") else 1e7
    return f"{name}{code}T" + marked(*value(E24 if code == "J" else E96, low, high))


def ravf(name):
    code = draw.choice("FGJZ")
    if code == "Z":
        return f"{name}ZT0R00"
    if name[-1] in "NR" and code == "F":
        code = "J"
    low = {"102D": 1, "104D": 1, "162D": 1, "164D": 1, "324D": 10}.get(name[4:], 22)
    low = low if code != "F" else 22 if name == "RAVF324D" else 10
    return f"{name}{code}T" + marked(*value(E24, low, 1e6))


SHEETS = [("tai_rm", tai_rm, "01 02 04 06 10 12 13 20 25"), ("tai_cn", tai_cn, "22 24 34"),
          ("kamaya_rmc", kamaya, " ".join(KAMAYA)), ("nic_nrcp", nic, "06 10 12 25 50 100"),
          ("stackpole_rcm-rmcp", stackpole, "RMCF01005 RMCF0201 RMCF0402 RMCF0603 RMCF0805 RMCF1206 RMCF1210 RMCF2010 "
           "RMCF2512 RMCP0201 RMCP0402 RMCP0603 RMCP0805 RMCP1206 RMCP1210 RMCP2010 RMCP2512"),
          ("stackpole_ravf", ravf, "RAVF102D RAVF104D RAVF162D RAVF164D RAVF324D RAVF328N RAVF328R")]

if __name__ == "__main__":
    for sheet, make, sizes in SHEETS:
        print(sheet, *[make(size) for size in draw.sample(sizes.split(), 3)])
