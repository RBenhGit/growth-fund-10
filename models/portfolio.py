# -*- coding: utf-8 -*-
"""
מודלים לאיזון תיק מול הרכב הקרן

מודלים אלה מייצגים תיק *אמיתי* (כמות מניות שמוחזקת בפועל + מזומן),
בניגוד ל-models/fund.py שמייצג הרכב יעד ליחידת קרן אחת.
"""

from dataclasses import dataclass, field
from typing import List, Optional


# פעולות אפשריות בדוח
ACTION_BUY = "BUY"
ACTION_SELL = "SELL"
ACTION_HOLD = "HOLD"

# יחידות מטבע לכל מדד
UNIT_USD = "USD"
UNIT_ILA = "ILA"  # אגורות - מחירי TASE מגיעים באגורות, לא בשקלים

# יחס המרה מאגורות לשקלים (לתצוגה בלבד, לא לחישוב)
AGOROT_PER_SHEKEL = 100.0


@dataclass
class Holding:
    """אחזקה בודדת בתיק הנוכחי"""
    symbol: str          # סימול קנוני עם סיומת: NVDA.US / TASE.TA
    quantity: int        # מספר מניות שמוחזק
    index_name: str      # SP500 או TASE125


@dataclass
class PricedSymbol:
    """מחיר עדכני שנשלף עבור סימול בודד"""
    symbol: str
    index_name: str
    price: float
    name: str
    ok: bool             # False כאשר המחיר לא נשלף (yfinance מחזיר 0 ולא זורק חריגה)


@dataclass
class Order:
    """הוראת קנייה/מכירה בודדת"""
    symbol: str
    name: str
    action: str          # ACTION_BUY / ACTION_SELL / ACTION_HOLD
    held_shares: int
    target_shares: int
    delta_shares: int    # חיובי = קנייה, שלילי = מכירה
    price: float
    held_value: float
    target_value: float
    delta_value: float
    current_weight: float   # 0-1, ביחס לתקציב הגולמי
    target_weight: float    # 0-1, מתוך הרכב הקרן (0 עבור אחזקה שיוצאת מהתיק)
    unaffordable: bool = False  # True כאשר המחיר גבוה משווי היעד ולכן target_shares == 0


@dataclass
class SleeveResult:
    """תוצאת האיזון עבור מדד בודד"""
    index_name: str
    currency_unit: str              # UNIT_USD או UNIT_ILA
    orders: List[Order] = field(default_factory=list)

    holdings_value: float = 0.0
    free_cash: float = 0.0
    gross_budget: float = 0.0
    investable: float = 0.0
    allocated: float = 0.0
    residual: float = 0.0

    sell_proceeds: float = 0.0
    buy_cost: float = 0.0

    buffer_pct: float = 0.0
    source_file: Optional[str] = None

    skipped: bool = False           # אין אחזקות ואין מזומן במדד זה
    aborted: bool = False           # מחיר חסר -> לא ניתן לחשב תקציב אמין
    unpriced: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def is_tase(self) -> bool:
        return self.currency_unit == UNIT_ILA

    def actionable_orders(self) -> List[Order]:
        """רק ההוראות שדורשות פעולה בפועל (ללא HOLD)"""
        return [o for o in self.orders if o.action != ACTION_HOLD]
