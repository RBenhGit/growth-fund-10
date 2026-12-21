# -*- coding: utf-8 -*-
"""
קריאת קובץ CSV של התיק הנוכחי

פורמט:
    symbol,quantity
    NVDA.US,11
    ANET.US,5
    CASH.US,8000
    TASE.TA,33
    CASH.TA,500000

שורות CASH.US / CASH.TA מייצגות מזומן פנוי ומתווספות לדגלי --cash-*.
כל שגיאת קלט מוחזרת כ-ValueError עם הודעה ברורה, לא כ-traceback.
"""

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from models.portfolio import Holding
from .routing import bare_ticker, canonical_symbol, resolve_index, INDEX_NAMES

CASH_PREFIX = "CASH"


@dataclass
class PortfolioInput:
    """התיק כפי שנקרא מהקובץ, מפוצל לפי מדד"""
    holdings: Dict[str, List[Holding]] = field(default_factory=dict)
    free_cash: Dict[str, float] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    unresolved: List[str] = field(default_factory=list)
    # ייצוא מיטב בלבד: ניירות שהוחרגו מהתקציב, מחירי הקובץ לגיבוי, פרטי החשבון
    excluded: list = field(default_factory=list)
    file_prices: Dict[str, float] = field(default_factory=dict)
    account: Optional[str] = None
    report_date: Optional[str] = None
    source_format: str = "csv"

    def holdings_for(self, index_name: str) -> List[Holding]:
        return self.holdings.get(index_name, [])

    def cash_for(self, index_name: str) -> float:
        return self.free_cash.get(index_name, 0.0)


def _normalize_header(fieldnames) -> Dict[str, str]:
    """ממפה שמות עמודות בפועל -> שמות קנוניים, ללא תלות ברישיות/רווחים"""
    if not fieldnames:
        return {}
    mapping = {}
    for name in fieldnames:
        if name is None:
            continue
        key = name.strip().lower().lstrip("﻿")
        if key in ("symbol", "סימול", "ticker"):
            mapping["symbol"] = name
        elif key in ("quantity", "qty", "shares", "כמות"):
            mapping["quantity"] = name
    return mapping


def _parse_quantity(raw: str, row_num: int, symbol: str) -> float:
    """מפרסר כמות ומוודא שהיא מספר אי-שלילי"""
    text = (raw or "").strip().replace(",", "")
    if not text:
        raise ValueError(f"שורה {row_num} ({symbol}): כמות חסרה")
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"שורה {row_num} ({symbol}): כמות לא מספרית '{raw}'")
    if value < 0:
        raise ValueError(
            f"שורה {row_num} ({symbol}): כמות שלילית ({value}). "
            f"פוזיציות שורט אינן נתמכות"
        )
    return value


def load_portfolio_csv(
    filepath: Path,
    symbol_map: Dict[str, str],
    restrict_to: Optional[str] = None,
    cash_overrides: Optional[Dict[str, float]] = None,
    ticker_overrides: Optional[Dict[str, str]] = None,
) -> PortfolioInput:
    """
    קורא קובץ CSV של תיק ומחזיר אחזקות ומזומן מפוצלים לפי מדד.

    Args:
        filepath: נתיב לקובץ ה-CSV
        symbol_map: מפת ניתוב מ-build_symbol_index_map
        restrict_to: הגבלת הריצה למדד יחיד (מאפשר גם שורת CASH ללא סיומת)
        cash_overrides: מזומן מדגלי CLI, למשל {"SP500": 8000.0}
        ticker_overrides: {מספר נייר: טיקר} לייצוא מיטב (הדגל --ticker)

    Raises:
        FileNotFoundError: הקובץ לא קיים
        ValueError: כל שגיאת פורמט או תוכן
    """
    filepath = Path(filepath)
    if not filepath.is_file():
        raise FileNotFoundError(f"קובץ התיק לא נמצא: {filepath}")

    # ייצוא מיטב ("טבלת ההחזקות שלי", xlsx) מזוהה אוטומטית
    from .meitav_export import detect_meitav_format, parse_meitav_export

    if detect_meitav_format(filepath):
        export = parse_meitav_export(filepath, ticker_overrides=ticker_overrides)
        result = PortfolioInput(
            holdings=export.holdings,
            warnings=list(export.warnings),
            unresolved=list(export.unresolved),
            excluded=list(export.excluded),
            file_prices=dict(export.file_prices),
            account=export.account,
            report_date=export.report_date,
            source_format="meitav",
        )
        # מזומן מהקובץ (דולר -> SP500, שקלים -> TASE125 באגורות) + דגלי ה-CLI
        file_cash = {"SP500": export.cash_usd, "TASE125": export.cash_ils * 100.0}
        for index_name in INDEX_NAMES:
            result.holdings.setdefault(index_name, [])
            result.free_cash[index_name] = (
                file_cash[index_name] + float((cash_overrides or {}).get(index_name, 0.0))
            )
        if restrict_to:
            for index_name in INDEX_NAMES:
                if index_name != restrict_to:
                    result.holdings[index_name] = []
        return result

    # ייצוא IBI מזוהה אוטומטית ומנותב לפרסר הייעודי
    from .ibi_csv import detect_ibi_format, parse_ibi_csv

    if detect_ibi_format(filepath):
        result = PortfolioInput()
        holdings, warnings, unresolved = parse_ibi_csv(filepath)
        result.holdings = holdings
        result.warnings = list(warnings)
        result.unresolved = list(unresolved)
        for index_name in INDEX_NAMES:
            result.holdings.setdefault(index_name, [])
            result.free_cash[index_name] = float((cash_overrides or {}).get(index_name, 0.0))
        if restrict_to:
            for index_name in INDEX_NAMES:
                if index_name != restrict_to:
                    result.holdings[index_name] = []
        return result

    result = PortfolioInput()
    for index_name in INDEX_NAMES:
        result.holdings[index_name] = []
        result.free_cash[index_name] = 0.0

    # מזומן מדגלי ה-CLI מצטבר יחד עם שורות ה-CASH שבקובץ
    for index_name, amount in (cash_overrides or {}).items():
        result.free_cash[index_name] = result.free_cash.get(index_name, 0.0) + float(amount)

    # {index: {bare_symbol: quantity}} - כפילויות מסוכמות
    accumulated: Dict[str, Dict[str, float]] = {idx: {} for idx in INDEX_NAMES}
    seen_twice: List[str] = []

    with open(filepath, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        header = _normalize_header(reader.fieldnames)

        missing = [c for c in ("symbol", "quantity") if c not in header]
        if missing:
            found = ", ".join(n for n in (reader.fieldnames or []) if n) or "(ריק)"
            raise ValueError(
                f"כותרת CSV חסרה את העמודות: {', '.join(missing)}. "
                f"נמצאו: {found}. הפורמט הנדרש: symbol,quantity"
            )

        for row_num, row in enumerate(reader, start=2):
            if row is None:
                continue

            symbol_raw = (row.get(header["symbol"]) or "").strip()
            quantity_raw = row.get(header["quantity"]) or ""

            # דילוג על שורות ריקות לחלוטין
            if not symbol_raw and not quantity_raw.strip():
                continue
            if not symbol_raw:
                raise ValueError(f"שורה {row_num}: סימול חסר")

            symbol = symbol_raw.upper()
            quantity = _parse_quantity(quantity_raw, row_num, symbol)

            # --- מזומן ---
            if bare_ticker(symbol) == CASH_PREFIX:
                if "." in symbol:
                    cash_index = resolve_index(symbol, symbol_map, restrict_to)
                elif restrict_to:
                    cash_index = restrict_to
                else:
                    raise ValueError(
                        f"שורה {row_num}: 'CASH' ללא סיומת אינו ניתן לשיוך למדד. "
                        f"יש להשתמש ב-CASH.US או CASH.TA (או להריץ עם --index)"
                    )
                result.free_cash[cash_index] = result.free_cash.get(cash_index, 0.0) + quantity
                continue

            # --- אחזקה ---
            if not float(quantity).is_integer():
                raise ValueError(
                    f"שורה {row_num} ({symbol}): כמות שברית ({quantity}). "
                    f"נדרשות מניות שלמות - יש לתקן את הייצוא מהברוקר"
                )

            index_name = resolve_index(symbol, symbol_map, restrict_to)
            bare = bare_ticker(symbol)

            if bare in accumulated[index_name]:
                seen_twice.append(symbol)
            accumulated[index_name][bare] = accumulated[index_name].get(bare, 0.0) + quantity

    if seen_twice:
        result.warnings.append(
            f"סימולים שהופיעו יותר מפעם אחת וסוכמו: {', '.join(sorted(set(seen_twice)))}"
        )

    for index_name, by_symbol in accumulated.items():
        for bare, quantity in sorted(by_symbol.items()):
            if quantity == 0:
                continue
            result.holdings[index_name].append(
                Holding(
                    symbol=canonical_symbol(bare, index_name),
                    quantity=int(quantity),
                    index_name=index_name,
                )
            )

    return result
