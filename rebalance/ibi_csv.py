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

מזהי IBI מספריים אינם ניתנים לתמחור ישיר; ראה tase_ids.json.
"""

import csv
import json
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

_IDS_PATH = Path(__file__).parent / "tase_ids.json"


def load_tase_id_map() -> Dict[str, dict]:
    """טוען את מפת מזהי IBI -> סימול; רשומות לא מאומתות מסוננות החוצה"""
    if not _IDS_PATH.is_file():
        return {}
    data = json.loads(_IDS_PATH.read_text(encoding="utf-8"))
    return {
        key: value
        for key, value in data.items()
        if not key.startswith("_")
        and isinstance(value, dict)
        and value.get("ticker")
    }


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
    id_map: Optional[Dict[str, dict]] = None,
) -> Tuple[Dict[str, List[Holding]], List[str], List[str]]:
    """
    מפרסר ייצוא IBI ומחזיר אחזקות מפוצלות לפי מדד.

    Returns:
        (holdings, warnings, unresolved)
        holdings:   {"SP500": [...], "TASE125": [...]}
        warnings:   הודעות לא-חוסמות
        unresolved: מזהי IBI שלא ניתן היה לשייך לסימול

    Raises:
        FileNotFoundError, ValueError
    """
    filepath = Path(filepath)
    if not filepath.is_file():
        raise FileNotFoundError(f"קובץ התיק לא נמצא: {filepath}")

    id_map = load_tase_id_map() if id_map is None else id_map

    holdings: Dict[str, List[Holding]] = {"SP500": [], "TASE125": []}
    warnings: List[str] = []
    unresolved: List[str] = []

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

            # --- ניירות ת"א: הסימול בעברית, נדרש מיפוי מהמזהה המספרי ---
            if CURRENCY_ILS in currency:
                entry = id_map.get(security_id)
                if entry and entry.get("ticker"):
                    holdings["TASE125"].append(
                        Holding(symbol=f"{entry['ticker'].upper()}.TA",
                                quantity=int(quantity), index_name="TASE125")
                    )
                else:
                    label = f"{security_id or '?'} ({security_name or symbol_raw})"
                    unresolved.append(label)
                continue

            warnings.append(
                f"שורה {row_num} ({symbol_raw}): מטבע לא מזוהה '{currency}' - השורה דולגה"
            )

    return holdings, warnings, unresolved
