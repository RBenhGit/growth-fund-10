# -*- coding: utf-8 -*-
"""
קריאת ייצוא תיק מברוקר IBI

הייצוא מכיל 20 עמודות בעברית. העמודות הרלוונטיות מזוהות לפי *שם* ולא לפי
מיקום, כי שורת הכותרת מכילה עמודה אחת יותר משורות הנתונים.

שתי מלכודות יחידות שאומתו מול הקובץ האמיתי:

1. ``שער`` (מחיר) עבור ניירות ת"א נקוב ב**אגורות**, בעוד ``שווי בשקל``
   נקוב בשקלים. היחס נבדק והוא בדיוק 1:100 בכל השורות.
2. ``שווי בשקל`` עבור ניירות ארה"ב מומר גם הוא לשקלים (שער חליפין 2.9680
   בקובץ שנבדק). לכן **אין להשתמש בעמודה זו** - היא מערבבת מטבעות.
   החישוב מתבצע תמיד מ-``כמות × שער`` במטבע המקורי.

מזהי IBI מספריים (מספר נייר בבורסה) מומרים לטיקר בכל ריצה, חי מ-TASE Data Hub
דרך marketcore (TaseTickerLookup). אין טבלה ידנית: נייר שלא הומר מדווח ועוצר את
הריצה, כי אחזקה חסרה מקטינה את התקציב בשקט.
"""

import csv
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from models.portfolio import Holding

# שמות עמודות בייצוא IBI
COL_NAME = "שם נייר"
COL_SYMBOL = "סימול"
COL_QTY = "כמות נוכחית"
COL_PRICE = "שער"
COL_CURRENCY = "מטבע"
COL_ID = "מספר נייר"

# ערכי עמודת המטבע. הייצוא מוסיף קוד מספרי, למשל "שקל חדש  000"
CURRENCY_ILS = "שקל"
CURRENCY_USD = "דולר"



def default_lookup():
    """המרה חיה ממספר נייר לטיקר (marketcore). מוחלף בבדיקות."""
    from marketcore.sources.tase_datahub import TaseTickerLookup

    return TaseTickerLookup()


def _resolve_tase_ids(
    ids: List[str], lookup
) -> Tuple[Dict[str, str], List[str], Optional[str]]:
    """
    ממיר מספרי נייר לטיקר TICKER.TA. מחזיר (מיפוי, לא-הומרו, סיבת כשל כללית).

    כשל כללי (אין מפתח, Data Hub לא זמין, marketcore לא מותקן) מסמן את כל
    הניירות כלא-הומרו עם הסיבה, כדי שהריצה תיעצר ולא תתומחר בניחוש.
    """
    if not ids:
        return {}, [], None
    try:
        from marketcore.sources.base import MissingCredentials
        from marketcore.sources.tase_datahub import TaseDataHubError, TaseTickerError
    except ImportError:
        return {}, list(ids), (
            "marketcore אינו מותקן, ולכן אי אפשר להמיר מספרי נייר לטיקר. "
            "יש להריץ pip install -r requirements-marketcore.txt"
        )
    try:
        lookup = lookup if lookup is not None else default_lookup()
        found = lookup.resolve(ids)
    except TaseTickerError as exc:
        missing = set(exc.unmapped)
        try:
            found = lookup.resolve([i for i in ids if i not in missing])
        except (TaseDataHubError, MissingCredentials):
            found = {}
        unresolved = [i for i in ids if i not in found]
        return ({k: v.ticker for k, v in found.items()}, unresolved,
                f"המרת מספרי נייר לטיקר נכשלה: {exc}")
    except (TaseDataHubError, MissingCredentials) as exc:
        return {}, list(ids), f"לא ניתן להמיר מספרי נייר לטיקר מ-TASE Data Hub: {exc}"
    return {k: v.ticker for k, v in found.items()}, [], None


def _find_column(fieldnames, wanted: str) -> Optional[str]:
    """מאתר עמודה לפי שם, בסובלנות לרווחים ול-BOM"""
    if not fieldnames:
        return None
    for name in fieldnames:
        if name and name.strip().lstrip("﻿") == wanted:
            return name
    return None


def _to_float(raw: str) -> Optional[float]:
    text = (raw or "").strip().replace(",", "").replace("%", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def detect_ibi_format(filepath: Path) -> bool:
    """מזהה אם הקובץ הוא ייצוא IBI (להבדיל מ-CSV פשוט של symbol,quantity)"""
    try:
        with open(filepath, "r", encoding="utf-8-sig", newline="") as fh:
            header = fh.readline()
    except OSError:
        return False
    return COL_ID in header and COL_PRICE in header


def parse_ibi_csv(
    filepath: Path,
    lookup=None,
) -> Tuple[Dict[str, List[Holding]], List[str], List[str]]:
    """
    מפרסר ייצוא IBI ומחזיר אחזקות מפוצלות לפי מדד.

    Returns:
        (holdings, warnings, unresolved)
        holdings:   {"SP500": [...], "TASE125": [...]}
        warnings:   הודעות לא-חוסמות
        unresolved: מזהי IBI שלא הומרו לטיקר (הריצה חייבת להיעצר)

    Args:
        lookup: ממיר מספר נייר -> טיקר (ברירת מחדל: TaseTickerLookup של marketcore)

    Raises:
        FileNotFoundError, ValueError
    """
    filepath = Path(filepath)
    if not filepath.is_file():
        raise FileNotFoundError(f"קובץ התיק לא נמצא: {filepath}")

    holdings: Dict[str, List[Holding]] = {"SP500": [], "TASE125": []}
    warnings: List[str] = []
    unresolved: List[str] = []
    tase_rows: List[Tuple[str, str, int]] = []  # (מספר נייר, תווית, כמות)

    with open(filepath, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        cols = {
            "name": _find_column(reader.fieldnames, COL_NAME),
            "symbol": _find_column(reader.fieldnames, COL_SYMBOL),
            "qty": _find_column(reader.fieldnames, COL_QTY),
            "price": _find_column(reader.fieldnames, COL_PRICE),
            "currency": _find_column(reader.fieldnames, COL_CURRENCY),
            "id": _find_column(reader.fieldnames, COL_ID),
        }

        missing = [k for k in ("symbol", "qty", "currency") if not cols[k]]
        if missing:
            raise ValueError(
                f"ייצוא IBI חסר עמודות חובה: {', '.join(missing)}. "
                f"נדרשות העמודות '{COL_SYMBOL}', '{COL_QTY}', '{COL_CURRENCY}'"
            )

        for row_num, row in enumerate(reader, start=2):
            symbol_raw = (row.get(cols["symbol"]) or "").strip()
            if not symbol_raw:
                continue

            quantity = _to_float(row.get(cols["qty"]))
            if quantity is None or quantity <= 0:
                continue

            currency = (row.get(cols["currency"]) or "").strip()
            security_id = (row.get(cols["id"]) or "").strip() if cols["id"] else ""
            security_name = (row.get(cols["name"]) or "").strip() if cols["name"] else ""

            # --- ניירות ארה"ב: הסימול הוא הטיקר עצמו ---
            if CURRENCY_USD in currency:
                holdings["SP500"].append(
                    Holding(symbol=f"{symbol_raw.upper()}.US",
                            quantity=int(quantity), index_name="SP500")
                )
                continue

            # --- ניירות ת"א: הסימול בעברית, ההמרה לטיקר לפי מספר הנייר ---
            if CURRENCY_ILS in currency:
                label = f"{security_id or '?'} ({security_name or symbol_raw})"
                if not security_id:
                    unresolved.append(label)
                else:
                    tase_rows.append((security_id, label, int(quantity)))
                continue

            warnings.append(
                f"שורה {row_num} ({symbol_raw}): מטבע לא מזוהה '{currency}' - השורה דולגה"
            )

    tickers, _missing, reason = _resolve_tase_ids(
        list(dict.fromkeys(row[0] for row in tase_rows)), lookup
    )
    if reason:
        warnings.append(reason)
    for security_id, label, quantity in tase_rows:
        if security_id in tickers:
            holdings["TASE125"].append(
                Holding(symbol=tickers[security_id], quantity=quantity,
                        index_name="TASE125")
            )
        else:
            unresolved.append(label)

    return holdings, warnings, unresolved
