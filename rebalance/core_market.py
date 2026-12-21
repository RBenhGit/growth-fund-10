# -*- coding: utf-8 -*-
"""
נתוני שוק לאיזון התיק - דרך הליבה (marketcore) בלבד

כל מה שהאיזון צריך מהשוק עובר דרך ספק Twelve Data של marketcore
(``TwelveDataAdapter``: המפתח מקובץ המפתחות המרכזי, ניסיונות חוזרים במגבלת קצב,
והמפתח לא מודפס בהודעות שגיאה):

* ``fetch_core_prices`` - מחיר אחרון (``/quote``) לכל סימול. מניות ת"א נשלחות עם
  ``mic_code=XTAE`` ומוחזרות **באגורות**, כמו כל האריתמטיקה של ת"א בכלי.
* ``search_us_ticker`` - טיקר אמריקאי לפי שם החברה (``/symbol_search``), לניירות
  זרים בייצוא מיטב שאין להם טיקר בקובץ.

מספר נייר ת"א -> טיקר עובר דרך ``TaseTickerLookup`` של marketcore
(rebalance/meitav_export.py), גם הוא מהליבה.

אין כאן גיבוי מקומי: מחיר שהליבה לא נתנה מסומן ok=False, והמדד נעצר
(rebalance/distributor.py) במקום להמשיך במחיר מהקובץ או ממקור אחר.
"""

import logging
import re
from dataclasses import dataclass
from typing import Dict, Iterable, Optional

from models.portfolio import AGOROT_PER_SHEKEL, PricedSymbol

logger = logging.getLogger(__name__)

TASE_MIC = "XTAE"

# מטבע הציטוט שמחזיר Twelve Data -> מכפיל ליחידות הכלי (USD / אגורות)
_TASE_UNITS = {"ILA": 1.0, "ILX": 1.0, "ILS": AGOROT_PER_SHEKEL}

# סוגי נייר ב-symbol_search
_EQUITY_TYPES = {"common stock", "reit", "depositary receipt", "american depositary receipt",
                 "global depositary receipt", "ordinary shares"}
_STOP_WORDS = {"the", "inc", "corp", "co", "plc", "ltd", "group", "holdings", "company"}


def default_adapter():
    """ספק Twelve Data של marketcore. מוחלף בבדיקות."""
    from marketcore.sources.twelvedata.adapter import TwelveDataAdapter

    return TwelveDataAdapter()


def _core_errors():
    from marketcore.sources.base import MissingCredentials, SourceUnavailable

    errors = (MissingCredentials, SourceUnavailable)
    try:
        from marketcore.sources.base import TickerNotFound
        errors = errors + (TickerNotFound,)
    except ImportError:
        pass
    return errors


# ---------------------------------------------------------------------------
# מחירים
# ---------------------------------------------------------------------------

def fetch_core_prices(
    symbols: Iterable[str],
    index_name: str,
    adapter=None,
) -> Dict[str, PricedSymbol]:
    """
    מחיר אחרון לכל סימול קנוני (NVDA.US / ESLT.TA) מ-Twelve Data דרך marketcore.

    Returns:
        {סימול: PricedSymbol}. ok=False כשהליבה לא נתנה מחיר תקין; השגיאה
        נרשמת בשדה name כדי שתופיע בדוח.
    """
    adapter = adapter if adapter is not None else default_adapter()
    errors = _core_errors()
    results: Dict[str, PricedSymbol] = {}

    for symbol in sorted(set(symbols)):
        bare, _, suffix = symbol.partition(".")
        is_tase = suffix.upper() == "TA"
        params = {"symbol": bare}
        if is_tase:
            params["mic_code"] = TASE_MIC
        price, name, problem = 0.0, bare, ""
        try:
            quote = adapter._get("quote", **params)
            name = str(quote.get("name") or bare)
            raw = float(quote.get("close") or 0.0)
            currency = str(quote.get("currency") or "").upper()
            if is_tase:
                if currency not in _TASE_UNITS:
                    problem = f"מטבע ציטוט לא צפוי '{currency}'"
                else:
                    price = raw * _TASE_UNITS[currency]
            elif currency != "USD":
                problem = f"מטבע ציטוט לא צפוי '{currency}'"
            else:
                price = raw
        except errors as exc:
            problem = str(exc)
        except (TypeError, ValueError) as exc:
            problem = f"תשובה לא תקינה: {exc}"

        if problem:
            logger.warning(f"{symbol}: אין מחיר מהליבה ({problem})")
            price = 0.0
        results[symbol] = PricedSymbol(
            symbol=symbol, index_name=index_name, price=price,
            name=name if not problem else f"{bare} (אין מחיר: {problem})",
            ok=price > 0,
        )
    return results


# ---------------------------------------------------------------------------
# טיקר אמריקאי לפי שם
# ---------------------------------------------------------------------------

@dataclass
class TickerMatch:
    """תוצאת חיפוש: הטיקר, סוג הנייר ושם החברה כפי ש-Twelve Data מחזיר"""
    symbol: str
    instrument_type: str
    name: str

    @property
    def is_fund(self) -> bool:
        kind = self.instrument_type.lower()
        return kind == "etf" or "fund" in kind or kind == "etn"


def _key_word(name: str) -> Optional[str]:
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in _STOP_WORDS]
    return words[0] if words else None


def search_us_ticker(name: str, adapter=None) -> Optional[TickerMatch]:
    """
    טיקר אמריקאי לשם חברה, מ-/symbol_search של Twelve Data דרך marketcore.

    מתקבלת רק תוצאה שרשומה בארה"ב, במטבע USD, בלי סיומת בורסה, מסוג מניה
    (או קרן - כדי לסמן אותה כקרן), ושהמילה המשמעותית הראשונה בשם מופיעה בשמה.
    None כשאין התאמה בטוחה - הריצה נעצרת ולא מנחשת.
    """
    key = _key_word(name)
    if not key:
        return None
    try:
        adapter = adapter if adapter is not None else default_adapter()
        payload = adapter._get("symbol_search", symbol=name, outputsize=30)
    except _core_errors() as exc:
        logger.warning(f"חיפוש טיקר עבור '{name}' נכשל: {exc}")
        return None

    for row in payload.get("data") or []:
        symbol = str(row.get("symbol") or "").strip().upper()
        found_name = str(row.get("instrument_name") or "")
        kind = str(row.get("instrument_type") or "")
        if not symbol or "." in symbol:
            continue
        if str(row.get("country") or "") != "United States":
            continue
        if str(row.get("currency") or "").upper() != "USD":
            continue
        match = TickerMatch(symbol=symbol, instrument_type=kind, name=found_name)
        if kind.lower() not in _EQUITY_TYPES and not match.is_fund:
            continue
        if key not in found_name.lower():
            continue
        return match
    return None
