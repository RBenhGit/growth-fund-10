#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
חישוב הוראות איזון תיק מול הרכב קרן צמיחה 10

קורא קובץ CSV של התיק הנוכחי, מתמחר את כל האחזקות ואת הרכב הקרן במחירים
עדכניים, ומחשב כמה מניות לקנות/למכור בכל מדד בנפרד.

Usage:
    python rebalance_fund.py --portfolio portfolio.csv
    python rebalance_fund.py --portfolio portfolio.csv --index SP500
    python rebalance_fund.py --portfolio portfolio.csv --quarter Q3 --year 2026
    python rebalance_fund.py --portfolio meitav_132631.xlsx meitav_132632.xlsx
"""

import argparse
import sys
import os
import logging
from pathlib import Path
from datetime import datetime

# Fix Windows console encoding for Hebrew (only on first import)
if sys.platform == "win32" and not hasattr(sys.stdout, "_original_encoding_fixed"):
    import codecs
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = codecs.getwriter("utf-8")(sys.stdout.buffer)
        sys.stderr = codecs.getwriter("utf-8")(sys.stderr.buffer)
    sys.stdout._original_encoding_fixed = True
    os.environ["PYTHONIOENCODING"] = "utf-8"

sys.path.insert(0, str(Path(__file__).parent))

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from config import settings
from models.portfolio import ACTION_BUY, ACTION_HOLD, ACTION_SELL, AGOROT_PER_SHEKEL
from rebalance.distributor import (
    build_sleeve_result,
    collect_symbols,
    find_target_fund_file,
    load_target_fund,
)
from rebalance.meitav_export import detect_meitav_format
from rebalance.portfolio_csv import load_portfolio_csv
from rebalance.core_market import default_adapter, fetch_core_prices
from rebalance.report_html import render_html
from rebalance.routing import INDEX_NAMES, build_symbol_index_map

logging.basicConfig(
    level=logging.WARNING,
    format="%(message)s",
    handlers=[logging.StreamHandler(sys.stderr)],
)
logger = logging.getLogger(__name__)

console = Console()

# פער (כשבר) בין מחיר הליבה למחיר בייצוא שמעליו מוצגת אזהרה
PRICE_GAP_WARN = 0.20

ACTION_STYLES = {ACTION_BUY: "green", ACTION_SELL: "red", ACTION_HOLD: "dim"}
ACTION_LABELS = {ACTION_BUY: "קנייה", ACTION_SELL: "מכירה", ACTION_HOLD: "ללא שינוי"}


def parse_arguments():
    """פרסור ארגומנטים משורת הפקודה"""
    parser = argparse.ArgumentParser(
        description="חישוב הוראות איזון תיק מול הרכב קרן צמיחה 10",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
דוגמאות שימוש:
  python rebalance_fund.py --portfolio portfolio.csv
  python rebalance_fund.py --portfolio portfolio.csv --index SP500
  python rebalance_fund.py --portfolio ibi_export.csv --cash-usd 5000 --cash-ils 20000
  python rebalance_fund.py --portfolio portfolio.csv --quarter Q3 --year 2026

שני פורמטי קלט נתמכים, הזיהוי אוטומטי:

1. ייצוא IBI (20 עמודות בעברית) - מזוהה לפי העמודות "מספר נייר" ו-"שער".
   ניירות ת"א מומרים לטיקר לפי מספר הנייר, חי מ-TASE Data Hub בכל ריצה.

2. ייצוא מיטב "טבלת ההחזקות שלי" (xlsx) - מזוהה לפי "שם נייר" ו-"שער אחרון".
   קרנות ותעודות סל אינן נכנסות לתקציב; יתרת הדולר בקובץ נכנסת כמזומן ל-SP500.
   אפשר להעביר כמה קבצים - כל חשבון מחושב בנפרד ומקבל דוח משלו.

3. CSV פשוט:
     symbol,quantity
     NVDA.US,11
     TASE.TA,33
     CASH.US,8000        <- מזומן פנוי בדולר
     CASH.TA,500000      <- מזומן פנוי באגורות

המזומן הפנוי נשאל בזמן ריצה (פעם בדולר, פעם בשקלים) אלא אם הועברו
הדגלים --cash-usd / --cash-ils. הסכום בשקלים מומר לאגורות פנימית.
        """,
    )

    parser.add_argument("--portfolio", type=str, required=True, nargs="+",
                        help="קובץ התיק (CSV / ייצוא IBI / ייצוא מיטב). כמה קבצים = "
                             "כל אחד מחושב בנפרד")
    parser.add_argument("--ticker", action="append", default=[], metavar="מספר=טיקר",
                        help="קביעת טיקר לנייר בייצוא מיטב לריצה זו, למשל 00105155=ANET")
    parser.add_argument("--index", type=str, choices=["TASE125", "SP500"],
                        help="הגבלת החישוב למדד יחיד (ברירת מחדל: שני המדדים)")
    parser.add_argument("--quarter", type=str, choices=["Q1", "Q2", "Q3", "Q4"],
                        help="רבעון הרכב היעד (ברירת מחדל: העדכני ביותר)")
    parser.add_argument("--year", type=int, help="שנת הרכב היעד")
    parser.add_argument("--cash-usd", type=float, default=None,
                        help="מזומן פנוי בדולר (עבור SP500). אם לא צוין - תישאל בזמן ריצה")
    parser.add_argument("--cash-ils", type=float, default=None,
                        help="מזומן פנוי בשקלים (עבור TASE125). אם לא צוין - תישאל בזמן ריצה")
    parser.add_argument("--buffer", type=float,
                        default=settings.REBALANCE_CASH_BUFFER,
                        help=f"רזרבת מזומן כשבר (ברירת מחדל: {settings.REBALANCE_CASH_BUFFER})")
    parser.add_argument("--allow-partial", action="store_true",
                        help="להמשיך גם כשמחיר חסר, תוך נרמול מחדש של המשקלות")
    parser.add_argument("--output", type=str,
                        help="נתיב קובץ ה-HTML לקובץ תיק יחיד (ברירת מחדל: "
                             "rebalance_<חשבון>_<תאריך>.html)")

    return parser.parse_args()


def prompt_cash(label: str, unit_hint: str) -> float:
    """שואל את המשתמש על מזומן פנוי. מחזיר 0 כאשר אין קלט אינטראקטיבי."""
    if not sys.stdin.isatty():
        return 0.0
    while True:
        raw = console.input(f"[cyan]מזומן פנוי {label} ({unit_hint}), Enter = 0:[/cyan] ").strip()
        if not raw:
            return 0.0
        try:
            value = float(raw.replace(",", "").replace("₪", "").replace("$", ""))
        except ValueError:
            console.print(f"[red]‏'{raw}' אינו מספר. נסה שוב.[/red]")
            continue
        if value < 0:
            console.print("[red]הסכום חייב להיות אי-שלילי.[/red]")
            continue
        return value


def resolve_cash(args) -> dict:
    """
    קובע את המזומן הפנוי לכל מדד.

    המשתמש מזין שקלים; מחירי ת"א נקובים באגורות ולכן הסכום מומר ×100.
    דגלי CLI גוברים על השאלה האינטראקטיבית.
    """
    cash_usd = args.cash_usd
    cash_ils = args.cash_ils

    # בייצוא מיטב המזומן מגיע מהקובץ עצמו, ולכן לא שואלים (הדגלים עדיין מתווספים)
    from_files = all(detect_meitav_format(Path(p)) for p in args.portfolio)
    ask_usd = cash_usd is None and args.index != "TASE125" and not from_files
    ask_ils = cash_ils is None and args.index != "SP500" and not from_files

    if ask_usd or ask_ils:
        console.print("[dim]הזן את המזומן הפנוי בכל מטבע (ניתן גם --cash-usd / --cash-ils):[/dim]")
    if ask_usd:
        cash_usd = prompt_cash("בדולר", "USD")
    if ask_ils:
        cash_ils = prompt_cash("בשקלים", "₪")

    overrides = {}
    if cash_usd:
        overrides["SP500"] = float(cash_usd)
    if cash_ils:
        # המרה לאגורות: כל האריתמטיקה של ת"א מתבצעת באגורות
        overrides["TASE125"] = float(cash_ils) * AGOROT_PER_SHEKEL
    return overrides


def _fmt(value: float, unit: str) -> str:
    prefix = "$" if unit == "USD" else ""
    suffix = " ILA" if unit == "ILA" else ""
    return f"{prefix}{value:,.2f}{suffix}"


def print_sleeve(sleeve):
    """מדפיס פאנל תקציב וטבלת הוראות עבור מדד בודד"""
    unit = sleeve.currency_unit

    if sleeve.skipped:
        console.print(Panel(
            f"[dim]אין אחזקות ואין מזומן פנוי — המדד דולג[/dim]",
            title=f"[bold]{sleeve.index_name}[/bold]", border_style="dim",
        ))
        return

    if sleeve.aborted:
        console.print(Panel(
            "[bold red]החישוב הופסק — מחירים חסרים[/bold red]\n\n"
            f"לא ניתן לתמחר: [yellow]{', '.join(sleeve.unpriced)}[/yellow]\n\n"
            "[dim]התקציב מבוסס על שווי האחזקות; מחיר חסר היה מקטין אותו בשקט\n"
            "ומייצר הוראות מכירה מיותרות בכל הפוזיציות.\n"
            "ניתן להמשיך בכל זאת עם --allow-partial.[/dim]",
            title=f"[bold]{sleeve.index_name}[/bold]", border_style="red",
        ))
        return

    shekel_note = ""
    if sleeve.is_tase:
        shekel_note = (
            f"\n[dim](בשקלים: שווי {sleeve.gross_budget / AGOROT_PER_SHEKEL:,.2f} ₪, "
            f"זמין {sleeve.investable / AGOROT_PER_SHEKEL:,.2f} ₪)[/dim]"
        )

    console.print(Panel(
        f"שווי אחזקות: [cyan]{_fmt(sleeve.holdings_value, unit)}[/cyan]\n"
        f"מזומן פנוי: [cyan]{_fmt(sleeve.free_cash, unit)}[/cyan]\n"
        f"תקציב גולמי: [bold cyan]{_fmt(sleeve.gross_budget, unit)}[/bold cyan]\n"
        f"זמין לחלוקה ({(1 - sleeve.buffer_pct) * 100:.0f}%): "
        f"[bold yellow]{_fmt(sleeve.investable, unit)}[/bold yellow]\n"
        f"הוקצה בפועל: [cyan]{_fmt(sleeve.allocated, unit)}[/cyan]\n"
        f"יתרת מזומן: [cyan]{_fmt(sleeve.residual, unit)}[/cyan]"
        f"{shekel_note}",
        title=f"[bold]{sleeve.index_name}[/bold] — תקציב", border_style="cyan",
    ))

    for warning in sleeve.warnings:
        console.print(f"[yellow]⚠ {warning}[/yellow]")

    table = Table(show_header=True, header_style="bold magenta")
    table.add_column("סימול", style="cyan", no_wrap=True)
    table.add_column("שם", max_width=22, overflow="ellipsis")
    table.add_column("פעולה", justify="right", no_wrap=True)
    table.add_column("מוחזק", justify="right", no_wrap=True)
    table.add_column("יעד", justify="right", no_wrap=True)
    table.add_column("שינוי", justify="right", no_wrap=True)
    table.add_column("מחיר", justify="right", no_wrap=True)
    table.add_column(f"שווי השינוי ({unit})", justify="right", no_wrap=True)
    table.add_column("משקל", justify="right", no_wrap=True)

    order_rank = {ACTION_SELL: 0, ACTION_BUY: 1, ACTION_HOLD: 2}
    for o in sorted(sleeve.orders, key=lambda x: (order_rank[x.action], -abs(x.delta_value))):
        style = ACTION_STYLES[o.action]
        name = o.name if len(o.name) <= 24 else o.name[:23] + "…"
        if o.unaffordable:
            name = f"{name} ⚠"
        table.add_row(
            o.symbol, name,
            f"[{style}]{ACTION_LABELS[o.action]}[/{style}]",
            f"{o.held_shares:,}", f"{o.target_shares:,}",
            f"[{style}]{o.delta_shares:+d}[/{style}]" if o.delta_shares else "0",
            f"{o.price:,.2f}",
            # היחידה מופיעה בכותרת הפאנל, אין טעם לחזור עליה בכל שורה
            f"{abs(o.delta_value):,.2f}" if o.delta_shares else "—",
            f"{o.target_weight * 100:.1f}%",
        )

    console.print(table)
    console.print()


def process_sleeve(index_name, portfolio, base_output_dir, args, router):
    """מריץ את כל השלבים עבור מדד בודד ומחזיר SleeveResult"""
    holdings = portfolio.holdings_for(index_name)
    free_cash = portfolio.cash_for(index_name)

    # מדד ריק — אין טעם לקרוא הרכב יעד או לתמחר
    if not holdings and free_cash <= 0:
        from models.portfolio import SleeveResult
        from rebalance.distributor import unit_for_index
        return SleeveResult(index_name=index_name,
                            currency_unit=unit_for_index(index_name),
                            buffer_pct=args.buffer, skipped=True)

    target_file = find_target_fund_file(base_output_dir, index_name,
                                        args.quarter, args.year)
    targets = load_target_fund(target_file)

    symbols = collect_symbols(holdings, targets)
    console.print(f"[dim]{index_name}: מתמחר {len(symbols)} סימולים דרך הליבה "
                  f"(marketcore, Twelve Data)…[/dim]")
    # כל המחירים מהליבה. אין גיבוי מקומי: מחיר חסר עוצר את המדד.
    prices = fetch_core_prices(symbols, index_name, adapter=router)

    # בדיקת סבירות מול מחיר הייצוא (מיטב): פער גדול מעיד על יחידות שגויות
    # (שקלים מול אגורות) או על נייר שזוהה לא נכון. אזהרה בלבד, לא גיבוי.
    fallback_notes = []
    for holding in holdings:
        priced = prices.get(holding.symbol)
        file_price = portfolio.file_prices.get(holding.symbol, 0.0)
        if priced is not None and priced.ok and file_price > 0:
            gap = abs(priced.price / file_price - 1.0)
            if gap > PRICE_GAP_WARN:
                fallback_notes.append(
                    f"{holding.symbol}: מחיר הליבה {priced.price:,.2f} רחוק ב-{gap:.0%} "
                    f"ממחיר הייצוא {file_price:,.2f} - כדאי לבדוק יחידות וזיהוי נייר"
                )

    result = build_sleeve_result(
        index_name=index_name,
        holdings=holdings,
        free_cash=free_cash,
        targets=targets,
        prices=prices,
        buffer_pct=args.buffer,
        source_file=target_file.name,
        allow_partial=args.allow_partial,
    )
    result.warnings = fallback_notes + result.warnings
    return result


def parse_ticker_overrides(items) -> dict:
    """'00105155=ANET' -> {'00105155': 'ANET'}"""
    overrides = {}
    for item in items or []:
        number, sep, ticker = item.partition("=")
        if not sep or not number.strip() or not ticker.strip():
            raise ValueError(f"--ticker '{item}': הפורמט הנדרש מספר_נייר=טיקר")
        overrides[number.strip()] = ticker.strip().upper()
    return overrides


def print_excluded(portfolio):
    """טבלת הניירות שלא נכנסו לתקציב (קרנות / תעודות סל)"""
    if not portfolio.excluded:
        return
    table = Table(title="לא נכללו בתקציב (קרנות ותעודות סל)", show_header=True,
                  header_style="bold")
    table.add_column("נייר", max_width=34, overflow="ellipsis")
    table.add_column("מספר", no_wrap=True)
    table.add_column("שווי", justify="right", no_wrap=True)
    table.add_column("סיבה", max_width=40, overflow="fold")
    for item in portfolio.excluded:
        unit = "$" if item.currency == "USD" else "₪"
        table.add_row(item.name, item.security_id, f"{unit}{item.value:,.2f}", item.reason)
    console.print(table)
    console.print()


def run_portfolio(path: Path, args, base_output_dir, symbol_map, cash_overrides,
                  ticker_overrides, router, single: bool) -> int:
    """מחשב ומדפיס את הדוח לקובץ תיק אחד. מחזיר קוד יציאה."""
    portfolio = load_portfolio_csv(
        path, symbol_map,
        restrict_to=args.index, cash_overrides=cash_overrides,
        ticker_overrides=ticker_overrides,
    )
    title = f"חשבון {portfolio.account}" if portfolio.account else path.name
    if portfolio.report_date:
        title += f" · {portfolio.report_date}"
    console.rule(f"[bold cyan]{title}[/bold cyan]")

    for warning in portfolio.warnings:
        console.print(f"[yellow]⚠ {warning}[/yellow]")

    # ניירות שלא זוהו: האחזקה נעדרת מהתקציב ולכן התוצאה שגויה
    if portfolio.unresolved:
        console.print(Panel(
            "[bold red]ניירות שלא הומרו לטיקר[/bold red]\n\n"
            + "\n".join(f"  • {u}" for u in portfolio.unresolved)
            + "\n\n[dim]אחזקות אלה אינן נכללות בתקציב, ולכן התקציב קטן מהאמיתי\n"
              "וייווצרו הוראות מכירה מיותרות.\n"
              "הסיבה מופיעה באזהרה למעלה. ההמרה נעשית חי בכל ריצה,\n"
              "ואין טבלה ידנית להשלמה.[/dim]",
            border_style="red",
        ))
        return 1

    print_excluded(portfolio)

    indexes = [args.index] if args.index else list(INDEX_NAMES)
    sleeves = [process_sleeve(index_name, portfolio, base_output_dir, args, router)
               for index_name in indexes]

    console.print()
    for sleeve in sleeves:
        print_sleeve(sleeve)

    # --- דוח HTML ---
    stamp = datetime.now().strftime('%Y-%m-%d')
    if args.output and single:
        output_path = Path(args.output)
    elif portfolio.account:
        output_path = Path(f"rebalance_{portfolio.account}_{stamp}.html")
    elif single:
        output_path = Path(f"rebalance_{stamp}.html")
    else:
        output_path = Path(f"rebalance_{path.stem}_{stamp}.html")
    html_text = render_html(
        sleeves=sleeves,
        buffer_pct=args.buffer,
        portfolio_file=path.name if not portfolio.account else f"{path.name} (חשבון {portfolio.account})",
        global_warnings=portfolio.warnings,
        excluded=portfolio.excluded,
    )
    output_path.write_text(html_text, encoding="utf-8")
    console.print(f"[green]✓[/green] הדוח נשמר: [cyan]{output_path}[/cyan]")

    if any(s.aborted for s in sleeves):
        console.print("[bold red]הסתיים עם שגיאות: מדד אחד או יותר לא חושב "
                      "בשל מחירים חסרים[/bold red]")
        return 1
    return 0


def main():
    args = parse_arguments()
    base_output_dir = Path(settings.OUTPUT_DIR)
    paths = [Path(p) for p in args.portfolio]

    console.print(Panel(
        "[bold cyan]חישוב הוראות איזון תיק[/bold cyan]\n\n"
        f"תיק: [yellow]{', '.join(p.name for p in paths)}[/yellow]\n"
        f"מדדים: [yellow]{args.index or 'SP500 + TASE125'}[/yellow]\n"
        f"רזרבת מזומן: [yellow]{args.buffer * 100:.0f}%[/yellow]",
        border_style="cyan",
    ))

    if not 0 <= args.buffer < 1:
        console.print(f"[bold red]שגיאה:[/bold red] --buffer חייב להיות בין 0 ל-1 "
                      f"(התקבל {args.buffer})")
        return 1
    if args.output and len(paths) > 1:
        console.print("[bold red]שגיאה:[/bold red] --output מתאים לקובץ תיק יחיד; "
                      "בכמה קבצים כל דוח נקרא לפי מספר החשבון")
        return 1
    ticker_overrides = parse_ticker_overrides(args.ticker)

    # --- מפת ניתוב מהרכבי הקרן ההיסטוריים ---
    symbol_map = build_symbol_index_map(base_output_dir)
    if not symbol_map:
        console.print("[yellow]⚠ לא נמצאו הרכבי קרן היסטוריים — "
                      "כל סימול חייב סיומת מפורשת .US או .TA[/yellow]")

    cash_overrides = resolve_cash(args)
    try:
        router = default_adapter()   # ספק Twelve Data של marketcore, מפתח מהקובץ המרכזי
    except ImportError:
        console.print("[bold red]שגיאה:[/bold red] marketcore אינו מותקן "
                      "(pip install -r requirements-marketcore.txt)")
        return 1
    except Exception as exc:  # noqa: BLE001 - MissingCredentials ודומיו: עוצרים בקול
        console.print(f"[bold red]שגיאה:[/bold red] ספק Twelve Data של הליבה אינו זמין: {exc}")
        return 1

    exit_code = 0
    for path in paths:
        try:
            code = run_portfolio(path, args, base_output_dir, symbol_map, cash_overrides,
                                 ticker_overrides, router, single=len(paths) == 1)
        except (ValueError, FileNotFoundError) as exc:
            if len(paths) == 1:
                raise
            console.print(Panel(f"[bold red]שגיאה ב-{path.name}:[/bold red] {exc}",
                                border_style="red"))
            code = 1
        exit_code = max(exit_code, code)
    return exit_code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, FileNotFoundError) as exc:
        console.print(Panel(f"[bold red]שגיאה:[/bold red] {exc}", border_style="red"))
        sys.exit(1)
    except KeyboardInterrupt:
        console.print("\n[yellow]בוטל על ידי המשתמש[/yellow]")
        sys.exit(130)
