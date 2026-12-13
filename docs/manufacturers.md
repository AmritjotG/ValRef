# Confirmed manufacturers

**18 manufacturers, 26 datasheets.** For each one, the tool was run on real part numbers and compared with the
datasheet, and nothing it filled in was wrong.

This is true of the datasheet version listed, not of everything the maker sells. Datasheets are not included here:
download them from the maker.

## Fixed rules: values can turn green

| Manufacturer | Series | Datasheet tested | You still decide |
| --- | --- | --- | --- |
| Vishay | D/CRCW | Document 20008, 9 July 2024 | A few values, such as 1/16 W printed as 0.063 W |
| Yageo | RC_L | V.11 | Rated voltage, when the formula and the maximum differ |

## General reader: every value is yellow until you confirm it

The score counts the fields in that datasheet's answer key that the reader settles by itself.

| Manufacturer | Series | Datasheet tested | Score | You still decide |
| --- | --- | --- | --- | --- |
| Bourns | CR | Rev. 03/21 | 15 of 15 | |
| Bourns | CAT, CAY (arrays) | Rev. 09/14 | 15 of 21 | Type (not stated), package size |
| CTS | 74x (arrays) | Rev. T | 21 of 21 | |
| Everohms | CR ¹ | 4 February 2026 | 23 of 24 | Voltage below 1 Ω (no maximum given) |
| Kamaya | RMC | 9 December 2024 | 15 of 15 | |
| KOA | RK73H | 26 October 2025 | 18 of 18 | |
| KOA | CN (arrays) | 28 March 2019 | 21 of 21 | |
| NIC Components | NRCP | 15 May 2026 | 18 of 18 | |
| Panasonic | ERJ ¹ | | 21 of 21 | |
| Panasonic | EXB (arrays) ¹ | | 25 of 25 | |
| ROHM | MCR, MCRS | Rev. 002, September 2026 | 17 of 18 | Type of MCRS (stated only for MCR) |
| ROHM | MNR (arrays) | Rev. 001, October 2025 | 12 of 18 | Type and package size (not stated) |
| Samsung | RC and arrays | March 2022 | 15 of 19 | Type (not stated), array power and, for some, voltage |
| Stackpole | RMCF, RMCP | 24 November 2026 | 18 of 18 | |
| Stackpole | RAVF (arrays) | 30 November 2026 | 21 of 21 | |
| Susumu | RG | | 13 of 18 | Power (three ratings listed), some tolerances |
| TA-I | RM | 10 March 2026 | 18 of 18 | |
| TA-I | CN (arrays) | 13 November 2025 | 18 of 21 | Power (per resistor or package is not stated) |
| TE Connectivity | CRG ¹ | Rev. K, February 2025 | 24 of 24 | |
| TE Connectivity | CPF ¹ | Rev. P | 24 of 24 | |
| TT Electronics | WCR | | 12 of 15 | Type (not stated) |
| Viking | CR | Rev. C6, 10 March 2021 | 15 of 15 | |
| Viking | AR | Rev. F5, 22 May 2024 | 18 of 18 | |
| Walsin | WR | V34, October 2025 | 15 of 15 | |
| **Total** | | | **432 of 461** | **29 flagged, 0 wrong** |

¹ Answer key written and checked against the datasheet by Claude only. A.G. checked all the others.

Where the date is blank, the datasheet does not clearly print one.

## How far to trust this

- About 270 more part numbers were run on the same 24 datasheets, with nothing wrong. Claude checked those, not A.G.
- **These datasheets were used to improve the reader, so the scores are not a forecast for a new maker.** On makers
  it had never seen, its latest exam score was 84 of 111 fields (76%), with 2 wrong. See
  [Results](../README.md#results-so-far).
- Other series from these makers, and other makers, may work too. They have not been tried.
