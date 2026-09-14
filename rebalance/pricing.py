# -*- coding: utf-8 -*-
"""
שליפת מחירים עדכניים

חשוב: yfinance לעולם אינו זורק חריגה (data_sources/yfinance_source.py:163-172).
בכל כשל הוא מחזיר current_price=0, ולכן חובה לבדוק price > 0 במפורש -
try/except לא יתפוס כלום.
"""

import logging
from typing import Dict, Iterable

from data_sources.adapter import DataSourceAdapter
from data_sources.router import DataSourceRouter
from models.portfolio import PricedSymbol
from .routing import bare_ticker

logger = logging.getLogger(__name__)


def fetch_prices(
    symbols: Iterable[str],
    index_name: str,
    router: DataSourceRouter = None,
    progress_callback=None,
) -> Dict[str, PricedSymbol]:
    """
    שולף מחיר עדכני לכל סימול (איחוד אחזקות ויעד), קריאה אחת לכל סימול ייחודי.

    Args:
        symbols: סימולים קנוניים (NVDA.US / TASE.TA)
        index_name: SP500 או TASE125
        router: DataSourceRouter קיים, אחרת נוצר חדש
        progress_callback: fn(symbol) שנקרא לפני כל שליפה

    Returns:
        {סימול קנוני: PricedSymbol}. שים לב ל-.ok לפני שימוש ב-.price.
    """
    router = router or DataSourceRouter()
    source = router.get_pricing_source(index_name)

    results: Dict[str, PricedSymbol] = {}

    for symbol in sorted(set(symbols)):
        if progress_callback:
            progress_callback(symbol)

        # חובה להעביר את source.name (תכונת המופע) ולא מחרוזת קבועה:
        # שם מקור שגוי מחזיר את הסימול כמות שהוא ומתמחר TASE בשקט לא נכון.
        normalized = DataSourceAdapter.normalize_symbol(symbol, index_name, source.name)

        price = 0.0
        name = bare_ticker(symbol)
        try:
            market_data = source.get_stock_market_data(normalized)
            price = float(market_data.current_price or 0.0)
            if market_data.name:
                name = market_data.name
        except Exception as exc:  # noqa: BLE001 - מקורות אחרים כן עלולים לזרוק
            logger.warning(f"כשל בשליפת מחיר עבור {symbol}: {exc}")
            price = 0.0

        results[symbol] = PricedSymbol(
            symbol=symbol,
            index_name=index_name,
            price=price,
            name=name,
            ok=price > 0,
        )

    return results
