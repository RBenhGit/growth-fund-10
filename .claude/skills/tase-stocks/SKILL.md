---
name: tase-stocks
description: This skill should be used when working with TASE (Tel Aviv Stock Exchange) stocks, Israeli market data, IBI broker exports, agorot/shekel price conversions, numeric stock IDs, symbol mapping for Israeli stocks, NIS/ILS currency handling, or any TASE-related code.
version: 0.4.0
disable-model-invocation: false
---

# TASE Stocks

This project tracks both Israeli (TASE) and US stocks. TASE stocks have unique characteristics that differ from US stocks in how symbols, prices, and currencies are stored and displayed.

---

## 1. Stock Identification: Numeric IDs vs. Alphabetic Tickers

TASE stocks are stored as **5–8 digit numeric IDs** (e.g., `445015`). 

**Display rules differ by context:**

- **Charts and graphs** (pie slices, bar labels, treemap nodes): show only the ticker symbol with IBI ID in parentheses:
  ```
  SCOP (288019)
  MTRX (445015)
  MZTF (695437)
  ```

- **Tables and text** (position tables, statistics, any prose): show name and symbol separated by `|`:
  ```
  Name                    | Symbol
  Scope Metals Group      | SCOP (288019)
  Matrix IT               | MTRX (445015)
  Mizrahi Tefahot Bank    | MZTF (695437)
  ```

Never show the numeric ID alone — it has no meaning to users.

In code: `_display_label()` in `charts.py` is used for charts (returns `SCOP (288019)`). Tables use separate Name and Symbol columns via `_tase_name()` and `_tase_ticker()`.

The alphabetic ticker is the market ticker used on TASE (e.g., `MTRX`, `MZTF`). This is also what Twelvedata and yfinance use.

### Known IBI ID → Ticker Map

Defined in `src/market/symbol_mapper.py` lines 23–36 (`_KNOWN_TASE_MAP`):

| IBI ID  | Ticker | yfinance | Name |
|---------|--------|----------|------|
| 288019  | SCOP   | SCOP.TA  | Scope Metals Group |
| 445015  | MTRX   | MTRX.TA  | Matrix IT |
| 507012  | CMDR   | CMDR.TA  | Computer Direct |
| 695437  | MZTF   | MZTF.TA  | Mizrahi Tefahot Bank |
| 1176593 | NXSN   | NXSN.TA  | Next Vision Stabilized Systems |
| 315010  | FBRT   | FBRT.TA  | FMS Enterprises Migun |
| 1083955 | QLTU   | QLTU.TA  | QualiTau |
| 1080456 | RIMO   | RIMO.TA  | Rimoni Industries |
| 1080753 | ILX    | ILX.TA   | Ilex Medical |
| 1131523 | BOTI   | BOTI.TA  | Bonei Hatichon |
| 1141464 | MRIN   | MRIN.TA  | Y.D. More Investments |
| 1143718 | TCH.F139 | TCH-F139.TA | Tachlit TA-125 ETF |

To add a new TASE stock: add an entry to `_KNOWN_TASE_MAP` in `src/market/symbol_mapper.py`. For stocks not in the map, `resolve_tase_symbol()` (lines 64–103) will try the DB cache first, then call the Twelvedata symbol_search API.

---

## 2. Price Units: Agorot vs. Shekels

**100 agorot = 1 shekel (₪)**

TASE prices exist in two forms in this project:

### IBI Transaction Prices (always agorot)
IBI stores all TASE execution prices in **agorot**. Conversion is done at ingestion in `normalize_price()` (`src/classifiers/base_classifier.py` lines 21–29):
```python
if currency == "₪":
    return raw_price / 100.0
```

### API Prices (Twelvedata / yfinance — always agorot)
**All TASE prices returned by Twelvedata and yfinance are in agorot.** Always divide by 100 unconditionally to convert to shekels. 

```python
nis_price = raw_price / 100.0  # always agorot → shekels for any .TA symbol or numeric TASE ID
```

### Currency Unit Labels
- Prices already converted to shekels → display with `₪` (ILS)
- Prices still in agorot (raw, before conversion) → display with `ILA` (Israeli Agora)

Example: a raw IBI price of `3450` ILA = `34.50 ₪` after conversion.

---

## 3. Market Detection Logic

Defined in `detect_market()` (`src/market/symbol_mapper.py` lines 42–54):

| Symbol pattern | Currency | Market |
|---|---|---|
| 5–8 digit numeric | any | TASE |
| 1–6 uppercase letters | `$` | US |
| 1–6 uppercase letters | `₪` | US (dual-listed ETF/ADR) |
| anything else | `₪` | TASE |

Key point: **numeric ID = always TASE**, regardless of currency. Some TASE instruments are dollar-linked bonds or ETFs but still have numeric IDs.

**Dual-listed ETFs** (e.g., an S&P 500 ETF traded in Tel Aviv): alphabetic ticker + `₪` currency → classified as US market, not TASE.

---

## 4. API Integration

### Twelvedata
- Parameters: `symbol=MTRX, exchange=TASE`
- Helper: `twelvedata_params()` in `src/market/symbol_mapper.py` ensures correct symbol format for TASE stocks when calling Twelvedata API.

### yfinance
- Symbol format: `TICKER.TA` (e.g., `MTRX.TA`, `MZTF.TA`)
- The `.TA` suffix is the Tel Aviv Stock Exchange suffix on Yahoo Finance

---

## 5. Currency and FX

- TASE stocks: `₪` (ILS / NIS — New Israeli Shekel)
- US stocks: `$` (USD)
- FX conversion (USD → ILS): `repository.get_fx_rate(date)` — historical rate for the transaction date
- Fallback FX rate: `3.7` (used in `src/portfolio/builder.py` when no rate is available)

The portfolio tracks NIS and USD positions separately in `builder.py`:
- `positions_nis` — TASE stocks in shekels
- `positions_usd` — US stocks in dollars

Total portfolio value is always expressed in NIS using the FX rate.

---
