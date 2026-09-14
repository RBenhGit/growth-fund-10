# -*- coding: utf-8 -*-
"""
ניתוב סימול -> מדד (SP500 / TASE125)

כל אחזקה בתיק הייתה חלק מהרכב הקרן באחד הרבעונים הקודמים, ולכן ניתן
לבנות מפת ניתוב מאיחוד כל הסימולים שהופיעו בכל תיקיות הרבעונים.
"""

from pathlib import Path
from typing import Dict, Optional

from utils.update_parser import parse_update_file

INDEX_NAMES = ("SP500", "TASE125")

# סיומות קנוניות לכל מדד (build_fund.py:512)
SUFFIX_TO_INDEX = {
    "US": "SP500",
    "TA": "TASE125",
}
INDEX_TO_SUFFIX = {v: k for k, v in SUFFIX_TO_INDEX.items()}


def bare_ticker(symbol: str) -> str:
    """מסיר סיומת מדד מסימול: NVDA.US -> NVDA"""
    return symbol.split(".")[0].strip().upper()


def canonical_symbol(bare: str, index_name: str) -> str:
    """מוסיף סיומת קנונית: (NVDA, SP500) -> NVDA.US"""
    return f"{bare}.{INDEX_TO_SUFFIX[index_name]}"


def build_symbol_index_map(base_output_dir: Path) -> Dict[str, str]:
    """
    בונה מפת {סימול בסיסי: שם מדד} מאיחוד כל הרכבי הקרן ההיסטוריים.

    סורק את כל תיקיות הרבעונים תחת Fund_Docs/{INDEX}/ ואוסף את הסימולים
    מטבלת "הרכב קרן סופי" בכל קובץ *_Update.md.

    תיקיות ששמן מכיל רווח (למשל "Q2_2026 - Copy") מדולגות כעותקים ידניים,
    בהתאם למוסכמה ב-scripts/deploy_latest.py.
    """
    base_output_dir = Path(base_output_dir)
    symbol_map: Dict[str, str] = {}

    for index_name in INDEX_NAMES:
        index_dir = base_output_dir / index_name
        if not index_dir.is_dir():
            continue

        for quarter_dir in sorted(index_dir.iterdir()):
            if not quarter_dir.is_dir() or " " in quarter_dir.name:
                continue

            for update_file in sorted(quarter_dir.glob("*_Update.md")):
                try:
                    parsed = parse_update_file(update_file)
                except Exception:
                    # קובץ פגום לא אמור להפיל את בניית המפה
                    continue

                for entry in parsed.get("selected_stocks", []):
                    symbol = entry.get("symbol")
                    if symbol:
                        symbol_map[bare_ticker(symbol)] = index_name

    return symbol_map


def resolve_index(
    symbol: str,
    symbol_map: Dict[str, str],
    restrict_to: Optional[str] = None,
) -> str:
    """
    מזהה לאיזה מדד שייך סימול.

    סדר הכרעה:
      1. סיומת מפורשת .US / .TA
      2. סימול בסיסי שמופיע במפה ההיסטורית
      3. אחרת - שגיאה (לא מנחשים: מדד שגוי מקלקל את התקציב של אותו מדד)

    Args:
        symbol: הסימול כפי שהופיע ב-CSV
        symbol_map: פלט build_symbol_index_map
        restrict_to: אם הריצה מוגבלת למדד יחיד, סימול חסר סיומת ישויך אליו

    Raises:
        ValueError: כאשר לא ניתן לשייך את הסימול למדד
    """
    raw = symbol.strip().upper()
    if not raw:
        raise ValueError("סימול ריק")

    # 1. סיומת מפורשת
    if "." in raw:
        suffix = raw.rsplit(".", 1)[1]
        if suffix in SUFFIX_TO_INDEX:
            return SUFFIX_TO_INDEX[suffix]
        raise ValueError(
            f"סימול '{symbol}' בעל סיומת לא מוכרת '.{suffix}'. "
            f"סיומות נתמכות: .US (SP500) או .TA (TASE125)"
        )

    bare = bare_ticker(raw)

    # מזהה מספרי של IBI - נדרש הסימול האלפביתי
    if bare.isdigit():
        raise ValueError(
            f"סימול '{symbol}' הוא מזהה מספרי (IBI) ולא ניתן לתמחור ישיר. "
            f"יש להחליף אותו בסימול האלפביתי עם סיומת .TA (למשל MTRX.TA)"
        )

    # 2. מפה היסטורית
    if bare in symbol_map:
        return symbol_map[bare]

    # 3. ריצה המוגבלת למדד יחיד
    if restrict_to:
        return restrict_to

    raise ValueError(
        f"לא ניתן לשייך את הסימול '{symbol}' למדד: הוא אינו מופיע באף הרכב קרן היסטורי. "
        f"יש להוסיף סיומת מפורשת - '{bare}.US' עבור SP500 או '{bare}.TA' עבור TASE125"
    )
