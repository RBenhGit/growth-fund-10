# -*- coding: utf-8 -*-
"""
המרת שם נייר אמריקאי לטיקר, חי בכל ריצה (Yahoo Finance search דרך yfinance)

ייצוא מיטב מזהה ניירות זרים לפי שם ומספר נייר פנימי של הבית (למשל
"Arista Networks Inc, 00105155"), בלי טיקר. אין טבלה ידנית: השם נשלח לחיפוש של
Yahoo, ומתקבל רק טיקר שעובר את כל הבדיקות:

* סוג הנייר EQUITY (ETF / קרן נאמנות מסומנים ככאלה ומוחרגים מהתקציב)
* טיקר אמריקאי - בלי סיומת בורסה (".TA", ".L" וכו')
* המילה המשמעותית הראשונה בשם מופיעה בשם שחזר מהחיפוש

שם שלא עבר את הבדיקות אינו מנוחש: הריצה נעצרת עם הודעה, ואפשר לקבוע את הטיקר
לאותה ריצה בדגל --ticker מספר_נייר=טיקר.
"""

import logging
import re
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

# סוגי נייר ש-Yahoo מחזיר עבור קרנות. הם מוחרגים מהתקציב כמו תעודות סל.
FUND_QUOTE_TYPES = {"ETF", "MUTUALFUND"}

# מילים שאינן מזהות חברה ולכן לא נבדקות מול שם התוצאה
_STOP_WORDS = {"the", "inc", "corp", "co", "plc", "ltd", "group", "holdings", "company"}


@dataclass
class TickerMatch:
    """תוצאת חיפוש: הטיקר, סוג הנייר ושם החברה כפי ש-Yahoo מחזיר"""
    symbol: str
    quote_type: str
    name: str

    @property
    def is_fund(self) -> bool:
        return self.quote_type.upper() in FUND_QUOTE_TYPES


def _key_word(name: str) -> Optional[str]:
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in _STOP_WORDS]
    return words[0] if words else None


def _search_quotes(query: str) -> list:
    """קריאה לחיפוש של Yahoo. מוחלף בבדיקות."""
    import yfinance as yf

    if not hasattr(yf, "Search"):
        raise RuntimeError(
            "גרסת yfinance המותקנת ישנה ואין בה yf.Search. "
            "יש לעדכן: pip install -U yfinance"
        )
    return list(yf.Search(query, max_results=8, news_count=0).quotes or [])


def search_us_ticker(name: str, search=None) -> Optional[TickerMatch]:
    """
    מחפש טיקר אמריקאי לשם חברה. מחזיר None כשאין התאמה בטוחה.

    Args:
        name: שם הנייר כפי שמופיע בייצוא, בלי מספר הנייר
        search: פונקציה query -> רשימת quotes (ברירת מחדל: Yahoo דרך yfinance)
    """
    search = search or _search_quotes
    key = _key_word(name)
    if not key:
        return None
    try:
        quotes = search(name)
    except Exception as exc:  # noqa: BLE001 - חיפוש שנכשל מדווח, לא מנוחש
        logger.warning(f"חיפוש טיקר עבור '{name}' נכשל: {exc}")
        return None

    for quote in quotes:
        symbol = str(quote.get("symbol") or "").strip().upper()
        quote_type = str(quote.get("quoteType") or "").strip().upper()
        found_name = str(quote.get("longname") or quote.get("shortname") or "")
        if not symbol or "." in symbol:
            continue  # טיקר של בורסה זרה (לא ארה"ב)
        if quote_type not in {"EQUITY"} | FUND_QUOTE_TYPES:
            continue
        if key not in found_name.lower():
            continue
        return TickerMatch(symbol=symbol, quote_type=quote_type, name=found_name)
    return None
