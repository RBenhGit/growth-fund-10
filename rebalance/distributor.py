# -*- coding: utf-8 -*-
"""
אלגוריתם החלוקה - פונקציות טהורות בלבד (ללא רשת, ללא קונסולה, ללא קבצים
מלבד קריאת הרכב הקרן).

הנוסחה, לכל מדד בנפרד:
    holdings_value = Σ(כמות מוחזקת × מחיר עדכני)
    gross_budget   = holdings_value + מזומן פנוי
    investable     = gross_budget × (1 − buffer)

    לכל אחת מ-10 פוזיציות היעד:
        target_value  = investable × weight
        target_shares = floor(target_value / מחיר עדכני)

    delta_shares = target_shares − held_shares
"""

import math
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from models.portfolio import (
    ACTION_BUY,
    ACTION_HOLD,
    ACTION_SELL,
    UNIT_ILA,
    UNIT_USD,
    Holding,
    Order,
    PricedSymbol,
    SleeveResult,
)
from utils.date_utils import get_fund_output_dir
from utils.update_parser import find_latest_update_file, parse_update_file

# סטייה מותרת בסכום המשקלות
WEIGHT_SUM_TOLERANCE = 1e-6
EXPECTED_POSITIONS = 10


def unit_for_index(index_name: str) -> str:
    """TASE מתומחר באגורות, לא בשקלים"""
    return UNIT_ILA if index_name == "TASE125" else UNIT_USD


def find_target_fund_file(
    base_output_dir: Path,
    index_name: str,
    quarter: Optional[str] = None,
    year: Optional[int] = None,
) -> Path:
    """
    מאתר את קובץ ה-*_Update.md שממנו נקרא הרכב היעד.

    חשוב: קובץ הקרן הסופי Fund_10_*.md אינו מכיל את הכותרת
    "## הרכב קרן סופי" ולכן _parse_composition_table אינו מסוגל לפרסר אותו.
    רק קובץ ה-_Update.md מכיל אותה.
    """
    base_output_dir = Path(base_output_dir)

    if quarter and year:
        quarter_dir = get_fund_output_dir(base_output_dir, index_name, quarter, year)
        matches = sorted(quarter_dir.glob("*_Update.md"))
        if not matches:
            raise ValueError(
                f"לא נמצא קובץ *_Update.md עבור {index_name} {quarter} {year} "
                f"בתיקייה {quarter_dir}"
            )
        return matches[0]

    latest = find_latest_update_file(base_output_dir, index_name)
    if latest is None:
        raise ValueError(
            f"לא נמצא אף קובץ *_Update.md עבור {index_name} תחת {base_output_dir}. "
            f"יש להריץ תחילה בנייה או עדכון רבעוני."
        )
    return latest


def load_target_fund(filepath: Path) -> List[dict]:
    """
    קורא את הרכב הקרן מקובץ _Update.md.

    מאמת 10 פוזיציות ומשקלות שמסתכמים ל-1.0: _parse_composition_table מדלג
    בשקט על שורה פגומה (except ValueError: continue), מה שהיה מייצר 9 פוזיציות
    בסכום 0.94 ומשקיע 6% פחות מהנדרש. הבדיקה כאן היא ההגנה היחידה מפני זה.
    """
    parsed = parse_update_file(Path(filepath))
    positions = parsed.get("selected_stocks", [])

    if len(positions) != EXPECTED_POSITIONS:
        raise ValueError(
            f"הרכב הקרן ב-{Path(filepath).name} מכיל {len(positions)} פוזיציות "
            f"במקום {EXPECTED_POSITIONS} - ייתכן שורה פגומה בטבלה"
        )

    weight_sum = sum(p["weight"] for p in positions)
    if abs(weight_sum - 1.0) > WEIGHT_SUM_TOLERANCE:
        raise ValueError(
            f"סכום המשקלות ב-{Path(filepath).name} הוא {weight_sum:.6f} במקום 1.0 - "
            f"ייתכן שורה פגומה בטבלה"
        )

    return positions


def collect_symbols(holdings: List[Holding], targets: List[dict]) -> List[str]:
    """איחוד הסימולים המוחזקים והסימולים ביעד, ללא כפילויות"""
    symbols = {h.symbol for h in holdings}
    symbols.update(t["symbol"] for t in targets)
    return sorted(symbols)


def build_sleeve_result(
    index_name: str,
    holdings: List[Holding],
    free_cash: float,
    targets: List[dict],
    prices: Dict[str, PricedSymbol],
    buffer_pct: float,
    source_file: Optional[str] = None,
    allow_partial: bool = False,
) -> SleeveResult:
    """
    מחשב את תוצאת האיזון עבור מדד בודד. פונקציה טהורה - כל המחירים מוזרקים.

    כאשר מחיר חסר (ok=False) התוצאה מסומנת aborted, אלא אם allow_partial:
    אחזקה ללא מחיר מקטינה בשקט את התקציב ומייצרת הוראות מכירה שגויות בכל
    עשר הפוזיציות; פוזיציית יעד ללא מחיר משאירה את משקלה לא מוקצה.
    """
    unit = unit_for_index(index_name)
    result = SleeveResult(
        index_name=index_name,
        currency_unit=unit,
        free_cash=float(free_cash),
        buffer_pct=buffer_pct,
        source_file=source_file,
    )

    # --- מדד ריק: אין אחזקות ואין מזומן ---
    if not holdings and free_cash <= 0:
        result.skipped = True
        return result

    held_symbols = {h.symbol for h in holdings}
    target_symbols = {t["symbol"] for t in targets}

    # --- בדיקת מחירים חסרים ---
    unpriced = sorted(
        s for s in (held_symbols | target_symbols)
        if s not in prices or not prices[s].ok
    )
    if unpriced:
        result.unpriced = unpriced
        if not allow_partial:
            result.aborted = True
            return result
        result.warnings.append(
            f"מצב חלקי: הסימולים הבאים הושמטו בהיעדר מחיר: {', '.join(unpriced)}"
        )
        holdings = [h for h in holdings if h.symbol not in unpriced]
        targets = [t for t in targets if t["symbol"] not in unpriced]
        # נרמול מחדש של המשקלות ששרדו כך שיסתכמו ל-1.0
        surviving = sum(t["weight"] for t in targets)
        if surviving > 0:
            targets = [dict(t, weight=t["weight"] / surviving) for t in targets]
        held_symbols = {h.symbol for h in holdings}
        target_symbols = {t["symbol"] for t in targets}

    held_qty: Dict[str, int] = {h.symbol: h.quantity for h in holdings}

    # --- תקציב ---
    result.holdings_value = sum(
        held_qty[s] * prices[s].price for s in held_symbols
    )
    result.gross_budget = result.holdings_value + result.free_cash
    result.investable = result.gross_budget * (1.0 - buffer_pct)

    if result.gross_budget <= 0:
        result.skipped = True
        return result

    # --- פוזיציות היעד ---
    orders: List[Order] = []
    for target in targets:
        symbol = target["symbol"]
        price = prices[symbol].price
        weight = target["weight"]

        target_value = result.investable * weight
        target_shares = int(math.floor(target_value / price)) if price > 0 else 0
        held = held_qty.get(symbol, 0)
        delta = target_shares - held

        orders.append(
            Order(
                symbol=symbol,
                name=target.get("name") or prices[symbol].name,
                action=ACTION_BUY if delta > 0 else (ACTION_SELL if delta < 0 else ACTION_HOLD),
                held_shares=held,
                target_shares=target_shares,
                delta_shares=delta,
                price=price,
                held_value=held * price,
                target_value=target_shares * price,
                delta_value=delta * price,
                current_weight=(held * price / result.gross_budget) if result.gross_budget else 0.0,
                target_weight=weight,
                unaffordable=(target_shares == 0 and weight > 0),
            )
        )

    # --- אחזקות שאינן בהרכב היעד: חיסול מלא ---
    for symbol in sorted(held_symbols - target_symbols):
        price = prices[symbol].price
        held = held_qty[symbol]
        orders.append(
            Order(
                symbol=symbol,
                name=prices[symbol].name,
                action=ACTION_SELL,
                held_shares=held,
                target_shares=0,
                delta_shares=-held,
                price=price,
                held_value=held * price,
                target_value=0.0,
                delta_value=-held * price,
                current_weight=(held * price / result.gross_budget) if result.gross_budget else 0.0,
                target_weight=0.0,
            )
        )

    result.orders = orders
    result.allocated = sum(o.target_value for o in orders)
    result.residual = result.gross_budget - result.allocated
    result.buy_cost = sum(o.delta_value for o in orders if o.delta_shares > 0)
    result.sell_proceeds = sum(-o.delta_value for o in orders if o.delta_shares < 0)

    # --- משקל שלא הוקצה בשל פוזיציות שהמחיר בהן גבוה משווי היעד ---
    # ללא ההודעה הזו הקורא רואה שלוש אזהרות קטנות בשורות, ולא את העובדה
    # שחלק ניכר מהתקציב נשאר במזומן.
    unaffordable_weight = sum(o.target_weight for o in orders if o.unaffordable)
    if unaffordable_weight > 0:
        symbols = ", ".join(o.symbol for o in orders if o.unaffordable)
        result.warnings.append(
            f"{unaffordable_weight * 100:.0f}% ממשקל היעד לא הוקצה: מחיר המניה גבוה "
            f"משווי היעד של הפוזיציה ({symbols}). התקציב אינו מספיק לרכישת מניה אחת "
            f"בכל אחת מהן, והסכום נשאר כיתרת מזומן."
        )

    # --- התאמה: הרצפה מבטיחה שלא נחרוג מהתקציב ---
    if result.allocated > result.investable + 1e-6:
        result.warnings.append(
            f"אי-התאמה: ההקצאה ({result.allocated:,.2f}) חורגת מהתקציב הזמין "
            f"({result.investable:,.2f}) - יש לבדוק את המחירים"
        )
    net_cash_need = result.buy_cost - result.sell_proceeds - result.free_cash
    if net_cash_need > 1e-6:
        result.warnings.append(
            f"אי-התאמה: הקניות דורשות {net_cash_need:,.2f} מעבר לתמורת המכירות ולמזומן הפנוי"
        )

    return result
