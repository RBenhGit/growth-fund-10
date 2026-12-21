# -*- coding: utf-8 -*-
"""
רינדור דוח האיזון כ-HTML עצמאי

מבנה הקובץ עוקב אחר .claude/skills/stock-snapshot/scripts/generate_snapshot.py:
קבועי CSS + פונקציות render_*_markup שמורכבות למחרוזת אחת.
"""

import html
from datetime import datetime
from typing import List, Optional

from models.portfolio import (
    ACTION_BUY,
    ACTION_HOLD,
    ACTION_SELL,
    AGOROT_PER_SHEKEL,
    SleeveResult,
)

INDEX_LABELS = {
    "SP500": "S&P 500",
    "TASE125": "ת\"א 125",
}

ACTION_LABELS = {
    ACTION_BUY: "קנייה",
    ACTION_SELL: "מכירה",
    ACTION_HOLD: "ללא שינוי",
}


CSS = """
:root {
  color-scheme: light;
  --paper:   #FBFAF7;
  --card:    #FFFFFF;
  --ink:     #1F2328;
  --muted:   #6B7280;
  --faint:   #8C93A0;
  --rule:    #E4E0D7;
  --rule-2:  #D6D1C4;
  --brass:   #8A6A3B;
  --buy:     #0F7B5F;
  --buy-bg:  #EAF4F0;
  --sell:    #B4443C;
  --sell-bg: #FAEDEC;
  --warn:    #9A6A12;
  --warn-bg: #FBF3E2;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    color-scheme: dark;
    --paper:   #14161A;
    --card:    #1B1E24;
    --ink:     #E9E7E2;
    --muted:   #9BA1AC;
    --faint:   #767D89;
    --rule:    #2B2F37;
    --rule-2:  #3A3F49;
    --brass:   #C39B5E;
    --buy:     #4FBF97;
    --buy-bg:  #17302A;
    --sell:    #E4796F;
    --sell-bg: #34211F;
    --warn:    #D9A94A;
    --warn-bg: #322915;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --paper:   #14161A;
  --card:    #1B1E24;
  --ink:     #E9E7E2;
  --muted:   #9BA1AC;
  --faint:   #767D89;
  --rule:    #2B2F37;
  --rule-2:  #3A3F49;
  --brass:   #C39B5E;
  --buy:     #4FBF97;
  --buy-bg:  #17302A;
  --sell:    #E4796F;
  --sell-bg: #34211F;
  --warn:    #D9A94A;
  --warn-bg: #322915;
}

* { box-sizing: border-box; }

body {
  margin: 0;
  background: var(--paper);
  color: var(--ink);
  font-family: "IBM Plex Sans", -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
  font-size: 15px;
  line-height: 1.6;
  -webkit-font-smoothing: antialiased;
}

.wrap {
  max-width: 1120px;
  margin: 0 auto;
  padding: 40px 24px 72px;
  display: flex;
  flex-direction: column;
  gap: 40px;
}

.num { font-family: "IBM Plex Mono", ui-monospace, "SF Mono", Menlo, monospace; font-variant-numeric: tabular-nums; }

/* ---------- header ---------- */
.masthead { display: flex; flex-direction: column; gap: 10px; border-bottom: 2px solid var(--brass); padding-bottom: 20px; }
.eyebrow {
  font-size: 11px; letter-spacing: .16em; text-transform: uppercase;
  color: var(--brass); font-weight: 600;
}
h1 {
  font-family: Bitter, Georgia, "Times New Roman", serif;
  font-weight: 600; font-size: clamp(28px, 4vw, 38px);
  margin: 0; line-height: 1.2; text-wrap: balance;
}
.meta { display: flex; flex-wrap: wrap; gap: 6px 20px; color: var(--muted); font-size: 13px; }
.meta b { color: var(--ink); font-weight: 500; }

/* ---------- sleeve ---------- */
.sleeve { display: flex; flex-direction: column; gap: 18px; }
.sleeve-head { display: flex; align-items: baseline; gap: 14px; flex-wrap: wrap; border-bottom: 1px solid var(--rule-2); padding-bottom: 10px; }
h2 { font-family: Bitter, Georgia, serif; font-weight: 600; font-size: 22px; margin: 0; }
.unit-chip {
  font-size: 11px; letter-spacing: .1em; text-transform: uppercase; font-weight: 600;
  padding: 3px 9px; border: 1px solid var(--rule-2); border-radius: 3px; color: var(--muted);
}
.src { color: var(--faint); font-size: 12px; margin-inline-start: auto; }

/* ---------- stats ---------- */
.stats {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 1px;
  background: var(--rule); border: 1px solid var(--rule); border-radius: 4px; overflow: hidden;
}
.stat { background: var(--card); padding: 12px 14px; display: flex; flex-direction: column; gap: 3px; }
.stat .k { font-size: 11px; letter-spacing: .07em; text-transform: uppercase; color: var(--muted); }
.stat .v { font-size: 17px; font-weight: 500; }
.stat .sub { font-size: 12px; color: var(--faint); }
.stat.hl .v { color: var(--brass); }

/* ---------- tables ---------- */
.tbl-wrap { overflow-x: auto; border: 1px solid var(--rule); border-radius: 4px; background: var(--card); }
table { width: 100%; border-collapse: collapse; font-size: 14px; }
th {
  text-align: right; font-size: 11px; letter-spacing: .07em; text-transform: uppercase;
  color: var(--muted); font-weight: 600; padding: 10px 12px;
  border-bottom: 1px solid var(--rule-2); white-space: nowrap; background: var(--card);
}
td { padding: 9px 12px; border-bottom: 1px solid var(--rule); white-space: nowrap; }
tbody tr:last-child td { border-bottom: none; }
th.n, td.n { text-align: left; }
td.name { white-space: normal; min-width: 160px; color: var(--muted); }
.sym { font-weight: 600; }

tr.buy  td:first-child { box-shadow: inset 3px 0 0 var(--buy); }
tr.sell td:first-child { box-shadow: inset 3px 0 0 var(--sell); }
tr.hold { color: var(--faint); }

.tag { display: inline-block; font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 3px; letter-spacing: .04em; }
.tag.buy  { color: var(--buy);  background: var(--buy-bg); }
.tag.sell { color: var(--sell); background: var(--sell-bg); }
.tag.hold { color: var(--faint); background: transparent; border: 1px solid var(--rule); }
.d-buy  { color: var(--buy);  font-weight: 600; }
.d-sell { color: var(--sell); font-weight: 600; }
.shk { color: var(--faint); font-size: 12px; }
.flag { color: var(--warn); font-size: 11px; font-weight: 600; }

/* ---------- notices ---------- */
.notice { border-inline-start: 3px solid var(--warn); background: var(--warn-bg); color: var(--ink); padding: 12px 16px; border-radius: 3px; font-size: 13.5px; }
.notice.stop { border-inline-start-color: var(--sell); background: var(--sell-bg); }
.notice b { display: block; margin-bottom: 3px; }
.notice ul { margin: 6px 0 0; padding-inline-start: 20px; }

.notes { border-top: 1px solid var(--rule); padding-top: 20px; color: var(--muted); font-size: 13px; display: flex; flex-direction: column; gap: 8px; }
.notes h3 { font-family: Bitter, Georgia, serif; font-size: 14px; margin: 0 0 2px; color: var(--ink); font-weight: 600; }
.notes p { margin: 0; }

.empty { color: var(--faint); font-style: italic; padding: 4px 0; }
"""


def _fmt(value: float, unit: str, decimals: int = 2) -> str:
    """מעצב מספר עם סימן המטבע המתאים"""
    prefix = "$" if unit == "USD" else ""
    suffix = " ILA" if unit == "ILA" else ""
    return f"{prefix}{value:,.{decimals}f}{suffix}"


def _shekels(value: float) -> str:
    """המרת אגורות לשקלים - לתצוגה בלבד, לעולם לא לחישוב"""
    return f"₪{value / AGOROT_PER_SHEKEL:,.2f}"


def _esc(text) -> str:
    return html.escape(str(text if text is not None else ""))


def _stat(key: str, value: str, sub: str = "", highlight: bool = False) -> str:
    sub_html = f'<span class="sub num">{_esc(sub)}</span>' if sub else ""
    cls = "stat hl" if highlight else "stat"
    return (
        f'<div class="{cls}"><span class="k">{_esc(key)}</span>'
        f'<span class="v num">{_esc(value)}</span>{sub_html}</div>'
    )


def render_stats_markup(sleeve: SleeveResult) -> str:
    unit = sleeve.currency_unit
    tase = sleeve.is_tase

    def pair(value: float) -> str:
        return _shekels(value) if tase else ""

    cells = [
        _stat("שווי אחזקות", _fmt(sleeve.holdings_value, unit), pair(sleeve.holdings_value)),
        _stat("מזומן פנוי", _fmt(sleeve.free_cash, unit), pair(sleeve.free_cash)),
        _stat("תקציב גולמי", _fmt(sleeve.gross_budget, unit), pair(sleeve.gross_budget)),
        _stat(
            f"זמין לחלוקה ({(1 - sleeve.buffer_pct) * 100:.0f}%)",
            _fmt(sleeve.investable, unit), pair(sleeve.investable), highlight=True,
        ),
        _stat("הוקצה בפועל", _fmt(sleeve.allocated, unit), pair(sleeve.allocated)),
        _stat("יתרת מזומן", _fmt(sleeve.residual, unit), pair(sleeve.residual)),
    ]
    return f'<div class="stats">{"".join(cells)}</div>'


def render_orders_table(sleeve: SleeveResult, actionable_only: bool = False) -> str:
    unit = sleeve.currency_unit
    tase = sleeve.is_tase
    orders = sleeve.actionable_orders() if actionable_only else sleeve.orders

    if not orders:
        return '<p class="empty">אין הוראות לביצוע — התיק תואם את הרכב הקרן.</p>'

    order_rank = {ACTION_SELL: 0, ACTION_BUY: 1, ACTION_HOLD: 2}
    orders = sorted(orders, key=lambda o: (order_rank[o.action], -abs(o.delta_value)))

    head = [
        "סימול", "שם", "פעולה", "מוחזק", "יעד", "שינוי",
        "מחיר", "שווי השינוי", "משקל נוכחי", "משקל יעד",
    ]
    rows = []
    for o in orders:
        cls = o.action.lower()
        delta_cls = "d-buy" if o.delta_shares > 0 else ("d-sell" if o.delta_shares < 0 else "")
        delta_txt = f"{o.delta_shares:+d}" if o.delta_shares else "0"

        value_cell = _fmt(abs(o.delta_value), unit)
        if tase and o.delta_value:
            value_cell += f'<br><span class="shk num">{_shekels(abs(o.delta_value))}</span>'

        price_cell = f'<span class="num">{o.price:,.2f}</span>'
        if tase:
            price_cell += f'<br><span class="shk num">{_shekels(o.price)}</span>'

        name_cell = _esc(o.name)
        if o.unaffordable:
            name_cell += '<br><span class="flag">התקציב אינו מספיק למניה אחת</span>'

        rows.append(
            f'<tr class="{cls}">'
            f'<td><span class="sym">{_esc(o.symbol)}</span></td>'
            f'<td class="name">{name_cell}</td>'
            f'<td><span class="tag {cls}">{ACTION_LABELS[o.action]}</span></td>'
            f'<td class="n num">{o.held_shares:,}</td>'
            f'<td class="n num">{o.target_shares:,}</td>'
            f'<td class="n num {delta_cls}">{delta_txt}</td>'
            f'<td class="n">{price_cell}</td>'
            f'<td class="n num">{value_cell}</td>'
            f'<td class="n num">{o.current_weight * 100:.1f}%</td>'
            f'<td class="n num">{o.target_weight * 100:.1f}%</td>'
            f"</tr>"
        )

    header = "".join(
        f'<th class="n">{h}</th>' if i >= 3 else f"<th>{h}</th>"
        for i, h in enumerate(head)
    )
    return (
        f'<div class="tbl-wrap"><table><thead><tr>{header}</tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def render_sleeve_markup(sleeve: SleeveResult) -> str:
    label = INDEX_LABELS.get(sleeve.index_name, sleeve.index_name)
    unit_note = "אגורות (ILA)" if sleeve.is_tase else "דולר (USD)"

    parts = [
        '<section class="sleeve">',
        '<div class="sleeve-head">',
        f"<h2>{_esc(label)}</h2>",
        f'<span class="unit-chip">{_esc(unit_note)}</span>',
    ]
    if sleeve.source_file:
        parts.append(f'<span class="src">מקור: {_esc(sleeve.source_file)}</span>')
    parts.append("</div>")

    if sleeve.skipped:
        parts.append(
            '<div class="notice"><b>המדד דולג</b>'
            "אין אחזקות ואין מזומן פנוי במדד זה, ולכן אין מה לחלק.</div>"
        )
        parts.append("</section>")
        return "".join(parts)

    if sleeve.aborted:
        items = "".join(f"<li>{_esc(s)}</li>" for s in sleeve.unpriced)
        parts.append(
            '<div class="notice stop"><b>החישוב הופסק — מחירים חסרים</b>'
            "לא ניתן לתמחר את הסימולים הבאים, ולכן התקציב אינו אמין. "
            "חישוב על תקציב שגוי היה מייצר הוראות מכירה מיותרות בכל הפוזיציות."
            f"<ul>{items}</ul></div>"
        )
        parts.append("</section>")
        return "".join(parts)

    for warning in sleeve.warnings:
        parts.append(f'<div class="notice">{_esc(warning)}</div>')

    parts.append(render_stats_markup(sleeve))
    parts.append(render_orders_table(sleeve))
    parts.append("</section>")
    return "".join(parts)


def render_action_list(sleeves: List[SleeveResult]) -> str:
    """רשימת הפעולות המרוכזת - רק מה שנלקח לברוקר"""
    live = [s for s in sleeves if not s.skipped and not s.aborted and s.actionable_orders()]
    if not live:
        return ""

    blocks = ['<section class="sleeve">',
              '<div class="sleeve-head"><h2>רשימת פעולות לביצוע</h2></div>']
    for sleeve in live:
        label = INDEX_LABELS.get(sleeve.index_name, sleeve.index_name)
        blocks.append(f'<div class="sleeve-head" style="border:none;padding:0">'
                      f'<span class="eyebrow">{_esc(label)}</span></div>')
        blocks.append(render_orders_table(sleeve, actionable_only=True))
    blocks.append("</section>")
    return "".join(blocks)


def render_excluded(excluded: list) -> str:
    """ניירות שלא נכנסו לתקציב: קרנות ותעודות סל קיימות (ייצוא מיטב)"""
    rows = []
    for item in excluded:
        unit = "$" if item.currency == "USD" else "₪"
        rows.append(
            f"<tr><td>{_esc(item.name)}</td><td>{_esc(item.security_id)}</td>"
            f"<td>{unit}{item.value:,.2f}</td><td>{_esc(item.reason)}</td></tr>"
        )
    return (
        '<section class="sleeve"><div class="sleeve-head"><h2>לא נכללו בתקציב</h2></div>'
        '<div class="notice">קרנות ותעודות סל קיימות נשארות כמו שהן: הן אינן חלק מהתקציב '
        "ואין לגביהן הוראת קנייה או מכירה.</div>"
        '<div class="tbl-wrap"><table><thead><tr><th>נייר</th><th>מספר</th><th>שווי בקובץ</th>'
        f"<th>סיבה</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div></section>"
    )


def render_html(
    sleeves: List[SleeveResult],
    buffer_pct: float,
    portfolio_file: Optional[str] = None,
    generated_at: Optional[str] = None,
    global_warnings: Optional[List[str]] = None,
    excluded: Optional[list] = None,
) -> str:
    """מרכיב את הדוח המלא לקובץ HTML עצמאי"""
    generated_at = generated_at or datetime.now().strftime("%Y-%m-%d %H:%M")

    meta = [f"<span>נוצר: <b>{_esc(generated_at)}</b></span>",
            f"<span>רזרבת מזומן: <b>{buffer_pct * 100:.0f}%</b></span>"]
    if portfolio_file:
        meta.append(f"<span>תיק: <b>{_esc(portfolio_file)}</b></span>")

    body = [
        '<div class="wrap">',
        '<header class="masthead">',
        '<span class="eyebrow">קרן צמיחה 10 · הוראות איזון</span>',
        "<h1>מה לקנות ומה למכור</h1>",
        f'<div class="meta">{"".join(meta)}</div>',
        "</header>",
    ]

    for warning in (global_warnings or []):
        body.append(f'<div class="notice">{_esc(warning)}</div>')

    body.append(render_action_list(sleeves))
    for sleeve in sleeves:
        body.append(render_sleeve_markup(sleeve))
    if excluded:
        body.append(render_excluded(excluded))

    body.append(
        '<footer class="notes">'

        "<h3>הערות</h3>"
        "<p><b>המכירות קודמות לקניות.</b> החישוב מניח שתמורת המכירות זמינה לקניות באותו יום. "
        "בסליקה T+1/T+2 ייתכן שהקניות לא ניתנות למימון מיידי — יש לבצע תחילה את המכירות.</p>"
        "<p><b>מחירי ת\"א נקובים באגורות (ILA).</b> הסכום בשקלים מוצג בשורה השנייה לנוחות בלבד "
        "ואינו משתתף בחישוב. כל האריתמטיקה מתבצעת באגורות.</p>"
        "<p><b>אין המרת מטבע בין המדדים.</b> כל מדד מחושב בנפרד מהאחזקות והמזומן שלו בלבד.</p>"
        "<p><b>עיגול כלפי מטה.</b> מספר המניות מעוגל למטה כדי שלא לחרוג מהתקציב; ההפרש נשאר כיתרת מזומן.</p>"
        "</footer>"
    )
    body.append("</div>")

    return (
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "<title>הוראות איזון תיק</title>\n"
        '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
        '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
        '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?'
        "family=Bitter:wght@500;600&family=IBM+Plex+Mono:wght@400;500;600&"
        'family=IBM+Plex+Sans:wght@400;500;600&display=swap">\n'
        f"<style>{CSS}</style>\n"
        f'<div dir="rtl">{"".join(body)}</div>'
    )
