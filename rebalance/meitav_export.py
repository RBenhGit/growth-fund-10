# -*- coding: utf-8 -*-
"""
קריאת ייצוא "טבלת ההחזקות שלי" של מיטב (גמל / השתלמות / תיק ניירות)

הקובץ (xlsx, גיליון Data) נראה כך:

    טבלת ההחזקות שלי
    מספר חשבון: 000000   |   שם לקוח: ...   |   תאריך: 21/12/2026
    שווי נוכחי במטבע הנייר | אחוז מהתיק | כמות נוכחית | שער אחרון | מטבע | שם נייר
    2262 | 1.00% | 10 | 226.2 | USD | Arista Networks Inc, 00105155
    793.7 | 0.40% | 10 | 7937 | ש"ח | וואן טכנולוגיות, 161018
    3321 | 1.50% | 1000 | 332.1 | ש"ח | דולר ארה"ב, 99028

העמודות מזוהות לפי שם, לא לפי מיקום. גם העתק טקסט של הגיליון (עמודות מופרדות
בטאב) או CSV נקראים.

מה שאומת מול ייצואים אמיתיים (דצמבר 2026):

* ``שער אחרון`` של נייר ת"א נקוב ב**אגורות**, ``שווי נוכחי`` בשקלים.
* שורת ``דולר ארה"ב`` היא יתרת מזומן: ``כמות נוכחית`` = סכום הדולרים,
  ``שער אחרון`` = שער הדולר באגורות, והשווי בשקלים.
* לניירות זרים אין טיקר בקובץ, רק שם ומספר נייר פנימי של מיטב. הטיקר נמצא חי
  בחיפוש לפי שם ב-Twelve Data דרך marketcore (rebalance/core_market.py).
* יש שורות עם ``שער אחרון`` = 0. המחיר לחישוב תמיד מהליבה; מחיר הקובץ
  משמש רק לבדיקת סבירות (אזהרה על פער גדול), לעולם לא כגיבוי.

מה לא נכנס לתקציב:

* קרנות ותעודות סל קיימות. נייר זר מסווג כקרן לפי "ETF" בשמו או לפי סוג הנייר
  שמחזיר החיפוש ב-Twelve Data (ETF / Fund). נייר ת"א נחשב מניה רק אם מספר הנייר נמצא
  ברשימות המדדים של TASE Data Hub (ת"א-125, יתר-60, כל המניות). נייר שאינו שם
  מוחרג ומדווח, ואם שמו אינו נראה כשם קרן נוספת אזהרה (למשל מניה שנמחקה).
* כשל כללי של Data Hub (אין מפתח, השירות לא זמין) אינו מסווג ניירות כקרנות:
  הוא עוצר את הריצה, כמו בייצוא IBI.
"""

import csv
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from models.portfolio import Holding

COL_VALUE = "שווי נוכחי במטבע הנייר"
COL_QTY = "כמות נוכחית"
COL_PRICE = "שער אחרון"
COL_CURRENCY = "מטבע"
COL_NAME = "שם נייר"

EXCEL_SUFFIXES = {".xlsx", ".xlsm"}

# שם נייר שנראה כקרן / תעודת סל / מחקה. משמש רק כדי להחליט אם להוסיף אזהרה
# על נייר ת"א שלא נמצא ברשימות המניות; הסיווג עצמו נעשה לפי Data Hub.
_TASE_FUND_NAME = re.compile(r"(^|\s)תכ\.|קסם|סל|מחקה|אינדקס|קרן|MTF|ETF", re.IGNORECASE)
# נייר זר שהוא קרן לפי שמו (לפני חיפוש)
_FOREIGN_FUND_NAME = re.compile(r"\bETF\b|\bETN\b|\bUCITS\b", re.IGNORECASE)


@dataclass
class ExcludedHolding:
    """נייר שאינו נכנס לתקציב (קרן / תעודת סל / לא מניה)"""
    name: str
    security_id: str
    quantity: float
    value: float          # בשווי במטבע הנייר כפי שבקובץ (USD לזרים, ₪ לת"א)
    currency: str         # "USD" / "ILS"
    reason: str


@dataclass
class MeitavExport:
    """תוצאת קריאת הייצוא"""
    account: Optional[str]
    report_date: Optional[str]
    holdings: Dict[str, List[Holding]]
    cash_usd: float
    cash_ils: float
    excluded: List[ExcludedHolding]
    file_prices: Dict[str, float]     # סימול קנוני -> מחיר בקובץ (USD / אגורות), לבדיקת סבירות בלבד
    warnings: List[str]
    unresolved: List[str]


# ---------------------------------------------------------------------------
# קריאת השורות
# ---------------------------------------------------------------------------

def _cell(value) -> str:
    if value is None:
        return ""
    text = str(value)
    # סימני כיווניות שהייצוא מכניס לפני אחוזים
    return text.replace("\u200e", "").replace("\u200f", "").replace("\ufeff", "").strip()


def _read_rows(filepath: Path) -> List[List[str]]:
    """כל שורות הגיליון הראשון כרשימות מחרוזות"""
    if filepath.suffix.lower() in EXCEL_SUFFIXES:
        from openpyxl import load_workbook

        wb = load_workbook(filepath, read_only=True, data_only=True)
        try:
            ws = wb["Data"] if "Data" in wb.sheetnames else wb.worksheets[0]
            return [[_cell(v) for v in row] for row in ws.iter_rows(values_only=True)]
        finally:
            wb.close()

    text = filepath.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    if any("\t" in line for line in lines):
        return [[_cell(c) for c in line.split("\t")] for line in lines]
    return [[_cell(c) for c in row] for row in csv.reader(lines)]


def _find_header(rows: List[List[str]]) -> Tuple[int, Dict[str, int]]:
    for i, row in enumerate(rows):
        if COL_NAME in row and COL_QTY in row:
            cols = {}
            for key, wanted in (("value", COL_VALUE), ("qty", COL_QTY), ("price", COL_PRICE),
                                ("currency", COL_CURRENCY), ("name", COL_NAME)):
                if wanted in row:
                    cols[key] = row.index(wanted)
            return i, cols
    return -1, {}


def detect_meitav_format(filepath: Path) -> bool:
    """מזהה ייצוא "טבלת ההחזקות שלי" של מיטב"""
    try:
        rows = _read_rows(Path(filepath))
    except Exception:  # noqa: BLE001 - קובץ שלא נקרא אינו ייצוא מיטב
        return False
    index, cols = _find_header(rows[:30])
    return index >= 0 and "price" in cols and "currency" in cols


def _to_float(text: str) -> Optional[float]:
    text = (text or "").replace(",", "").replace("%", "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _split_name(raw: str) -> Tuple[str, str]:
    """'Arista Networks Inc, 00105155' -> ('Arista Networks Inc', '00105155')"""
    if "," in raw:
        name, _, number = raw.rpartition(",")
        number = number.strip()
        if number.isdigit():
            return name.strip(), number
    return raw.strip(), ""


def _header_info(rows: List[List[str]]) -> Tuple[Optional[str], Optional[str]]:
    account = report_date = None
    for row in rows[:10]:
        line = " ".join(row)
        m = re.search(r"מספר חשבון:\s*([0-9\-]+)", line)
        if m:
            account = m.group(1)
        m = re.search(r"תאריך:\s*([0-9/.\-]+)", line)
        if m:
            report_date = m.group(1)
    return account, report_date


# ---------------------------------------------------------------------------
# המרה לטיקר
# ---------------------------------------------------------------------------

def default_lookup():
    """המרה חיה ממספר נייר ת"א לטיקר (marketcore). מוחלף בבדיקות."""
    from marketcore.sources.tase_datahub import TaseTickerLookup

    return TaseTickerLookup()


def _resolve_tase(ids: List[str], lookup) -> Tuple[Dict[str, str], List[str], Optional[str]]:
    """
    מחזיר (מספר -> TICKER.TA, מספרים שאינם ברשימות המניות, סיבת כשל כללי).

    כשל כללי מחזיר סיבה ורשימה ריקה של "לא נמצאו": אף נייר לא מסווג כקרן
    רק משום שהשירות לא ענה.
    """
    if not ids:
        return {}, [], None
    try:
        from marketcore.sources.base import MissingCredentials
        from marketcore.sources.tase_datahub import TaseDataHubError, TaseTickerError
    except ImportError:
        return {}, [], ("marketcore אינו מותקן, ולכן אי אפשר לזהות את מניות ת\"א. "
                        "יש להריץ pip install -r requirements-marketcore.txt")
    try:
        lookup = lookup if lookup is not None else default_lookup()
        found = lookup.resolve(ids)
        return {k: v.ticker for k, v in found.items()}, [], None
    except TaseTickerError as exc:
        missing = [i for i in ids if i in set(exc.unmapped)]
        rest = [i for i in ids if i not in set(missing)]
        try:
            found = lookup.resolve(rest) if rest else {}
        except (TaseDataHubError, MissingCredentials) as inner:
            return {}, [], f"לא ניתן להמיר מספרי נייר לטיקר מ-TASE Data Hub: {inner}"
        return {k: v.ticker for k, v in found.items()}, missing, None
    except (TaseDataHubError, MissingCredentials) as exc:
        return {}, [], f"לא ניתן להמיר מספרי נייר לטיקר מ-TASE Data Hub: {exc}"


# ---------------------------------------------------------------------------
# הפרסר
# ---------------------------------------------------------------------------

def parse_meitav_export(
    filepath: Path,
    lookup=None,
    ticker_search=None,
    ticker_overrides: Optional[Dict[str, str]] = None,
) -> MeitavExport:
    """
    קורא ייצוא מיטב ומחזיר אחזקות לפי מדד, מזומן, ניירות מוחרגים ואזהרות.

    Args:
        lookup: ממיר מספר נייר ת"א -> טיקר (ברירת מחדל: TaseTickerLookup)
        ticker_search: name -> TickerMatch|None (ברירת מחדל: Twelve Data דרך marketcore)
        ticker_overrides: {מספר נייר: טיקר} מהדגל --ticker, גובר על החיפוש

    Raises:
        FileNotFoundError, ValueError
    """
    from .core_market import search_us_ticker

    filepath = Path(filepath)
    if not filepath.is_file():
        raise FileNotFoundError(f"קובץ התיק לא נמצא: {filepath}")

    rows = _read_rows(filepath)
    header_index, cols = _find_header(rows)
    missing = [k for k in ("qty", "currency", "name") if k not in cols]
    if header_index < 0 or missing:
        raise ValueError(
            f"ייצוא מיטב חסר עמודות: נדרשות '{COL_NAME}', '{COL_QTY}', '{COL_CURRENCY}'"
        )
    account, report_date = _header_info(rows[:header_index])
    overrides = {k.lstrip("0") or "0": v.strip().upper()
                 for k, v in (ticker_overrides or {}).items()}

    result = MeitavExport(
        account=account, report_date=report_date,
        holdings={"SP500": [], "TASE125": []}, cash_usd=0.0, cash_ils=0.0,
        excluded=[], file_prices={}, warnings=[], unresolved=[],
    )
    tase_rows = []   # (מספר, שם, כמות, מחיר בקובץ באגורות, שווי ₪)

    def get(row, key):
        idx = cols.get(key)
        return row[idx] if idx is not None and idx < len(row) else ""

    for row_num, row in enumerate(rows[header_index + 1:], start=header_index + 2):
        raw_name = get(row, "name")
        if not raw_name:
            continue
        name, security_id = _split_name(raw_name)
        quantity = _to_float(get(row, "qty")) or 0.0
        value = _to_float(get(row, "value")) or 0.0
        price = _to_float(get(row, "price")) or 0.0
        currency = get(row, "currency").upper()

        # --- יתרות מזומן ---
        if "דולר" in name:
            result.cash_usd += quantity
            continue
        if "שקל" in name or "מזומן" in name:
            result.cash_ils += value
            continue

        if quantity <= 0:
            continue
        if not float(quantity).is_integer():
            result.warnings.append(
                f"שורה {row_num} ({name}): כמות שברית {quantity} - עוגלה למטה"
            )
        shares = int(quantity)
        key = security_id.lstrip("0") or security_id

        # --- ניירות זרים (דולר) ---
        if currency == "USD":
            file_price = price if price > 0 else (value / quantity if quantity else 0.0)
            if _FOREIGN_FUND_NAME.search(name):
                result.excluded.append(ExcludedHolding(
                    name, security_id, quantity, value, "USD", "תעודת סל / קרן (לפי השם)"))
                continue
            if key in overrides:
                symbol = overrides[key]
            else:
                match = (ticker_search or search_us_ticker)(name)
                if match is None:
                    result.unresolved.append(
                        f"{security_id} ({name}): לא נמצא טיקר אמריקאי. "
                        f"אפשר לקבוע ידנית: --ticker {security_id}=TICKER")
                    continue
                if match.is_fund:
                    result.excluded.append(ExcludedHolding(
                        name, security_id, quantity, value, "USD",
                        f"קרן ({match.instrument_type}, {match.symbol})"))
                    continue
                symbol = match.symbol
            canonical = f"{symbol}.US"
            result.holdings["SP500"].append(
                Holding(symbol=canonical, quantity=shares, index_name="SP500"))
            if file_price > 0:
                result.file_prices[canonical] = file_price
            continue

        # --- ניירות ת"א (שקל) ---
        if 'ש"ח' in currency or "ILS" in currency or "שקל" in currency:
            # השער באגורות; כשהוא 0 גוזרים אותו מהשווי בשקלים
            file_price = price if price > 0 else (value * 100 / quantity if quantity else 0.0)
            if not security_id:
                result.unresolved.append(f"שורה {row_num} ({name}): אין מספר נייר")
                continue
            tase_rows.append((security_id, name, shares, quantity, value, file_price))
            continue

        result.warnings.append(f"שורה {row_num} ({name}): מטבע לא מוכר '{currency}' - השורה דולגה")

    # --- זיהוי מניות ת"א ---
    to_lookup = [r[0] for r in tase_rows if (r[0].lstrip("0") or r[0]) not in overrides]
    tickers, not_shares, reason = _resolve_tase(list(dict.fromkeys(to_lookup)), lookup)
    if reason:
        result.warnings.append(reason)
    for security_id, name, shares, quantity, value, file_price in tase_rows:
        key = security_id.lstrip("0") or security_id
        if key in overrides:
            ticker = overrides[key] if overrides[key].endswith(".TA") else f"{overrides[key]}.TA"
        elif security_id in tickers:
            ticker = tickers[security_id]
        elif security_id in not_shares:
            reason_text = "אינו ברשימות המניות של TASE (קרן / תעודת סל / אחר)"
            result.excluded.append(ExcludedHolding(
                name, security_id, quantity, value, "ILS", reason_text))
            if not _TASE_FUND_NAME.search(name):
                result.warnings.append(
                    f"{name} ({security_id}) הוחרג מהתקציב כי אינו ברשימות המניות של "
                    f"TASE Data Hub, אבל שמו אינו נראה כשם קרן. ייתכן שהמניה נמחקה "
                    f"מהמסחר. לכלול אותה: --ticker {security_id}=TICKER")
            continue
        else:
            result.unresolved.append(f"{security_id} ({name})")
            continue
        result.holdings["TASE125"].append(
            Holding(symbol=ticker, quantity=shares, index_name="TASE125"))
        if file_price > 0:
            result.file_prices[ticker] = file_price

    # אותו נייר בשתי שורות: מסכמים, כי האלגוריתם מניח שורה אחת לסימול
    for index_name, items in result.holdings.items():
        merged: Dict[str, int] = {}
        for h in items:
            merged[h.symbol] = merged.get(h.symbol, 0) + h.quantity
        if len(merged) != len(items):
            result.warnings.append(f"{index_name}: ניירות שהופיעו פעמיים סוכמו")
        result.holdings[index_name] = [
            Holding(symbol=s, quantity=q, index_name=index_name) for s, q in merged.items()]

    return result
