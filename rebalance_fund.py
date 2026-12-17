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
from data_sources.router import DataSourceRouter
from models.portfolio import ACTION_BUY, ACTION_HOLD, ACTION_SELL, AGOROT_PER_SHEKEL
from rebalance.distributor import (
    build_sleeve_result,
    collect_symbols,
    find_target_fund_file,
    load_target_fund,
)
from rebalance.portfolio_csv import load_portfolio_csv
from rebalance.pricing import fetch_prices
from rebalance.report_html import render_html
from rebalance.routing import INDEX_NAMES, build_symbol_index_map

logging.basicConfig(
    level=logging.WARNING,
    format="%(message)s",
    handlers=[logging.StreamHandler(sys.stderr)],
)
logger = logging.getLogger(__name__)

console = Console()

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

2. CSV פשוט:
     symbol,quantity
     NVDA.US,11
     TASE.TA,33
     CASH.US,8000        <- מזומן פנוי בדולר
     CASH.TA,500000      <- מזומן פנוי באגורות

המזומן הפנוי נשאל בזמן ריצה (פעם בדולר, פעם בשקלים) אלא אם הועברו
הדגלים --cash-usd / --cash-ils. הסכום בשקלים מומר לאגורות פנימית.
        """,
    )

    parser.add_argument("--portfolio", type=str, required=True,
                        help="נתיב לקובץ CSV של התיק הנוכחי")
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
                        help="נתיב קובץ ה-HTML (ברירת מחדל: rebalance_<תאריך>.html)")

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

    ask_usd = cash_usd is None and args.index != "TASE125"
    ask_ils = cash_ils is None and args.index != "SP500"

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
    console.print(f"[dim]{index_name}: מתמחר {len(symbols)} סימולים…[/dim]")
    prices = fetch_prices(symbols, index_name, router=router)

    return build_sleeve_result(
        index_name=index_name,
        holdings=holdings,
        free_cash=free_cash,
        targets=targets,
        prices=prices,
        buffer_pct=args.buffer,
        source_file=target_file.name,
        allow_partial=args.allow_partial,
    )


def main():
    args = parse_arguments()
    base_output_dir = Path(settings.OUTPUT_DIR)

    console.print(Panel(
        "[bold cyan]חישוב הוראות איזון תיק[/bold cyan]\n\n"
        f"תיק: [yellow]{args.portfolio}[/yellow]\n"
        f"מדדים: [yellow]{args.index or 'SP500 + TASE125'}[/yellow]\n"
        f"רזרבת מזומן: [yellow]{args.buffer * 100:.0f}%[/yellow]",
        border_style="cyan",
    ))

    if not 0 <= args.buffer < 1:
        console.print(f"[bold red]שגיאה:[/bold red] --buffer חייב להיות בין 0 ל-1 "
                      f"(התקבל {args.buffer})")
        return 1

    # --- מפת ניתוב מהרכבי הקרן ההיסטוריים ---
    symbol_map = build_symbol_index_map(base_output_dir)
    if not symbol_map:
        console.print("[yellow]⚠ לא נמצאו הרכבי קרן היסטוריים — "
                      "כל סימול חייב סיומת מפורשת .US או .TA[/yellow]")

    # --- קריאת התיק ---
    cash_overrides = resolve_cash(args)

    portfolio = load_portfolio_csv(
        Path(args.portfolio), symbol_map,
        restrict_to=args.index, cash_overrides=cash_overrides,
    )
    for warning in portfolio.warnings:
        console.print(f"[yellow]⚠ {warning}[/yellow]")

    # מזהי IBI שלא זוהו: האחזקה נעדרת מהתקציב ולכן התוצאה שגויה
    if portfolio.unresolved:
        console.print(Panel(
            "[bold red]מזהי ניירות ת\"א שלא הומרו לטיקר[/bold red]\n\n"
            + "\n".join(f"  • {u}" for u in portfolio.unresolved)
            + "\n\n[dim]אחזקות אלה אינן נכללות בתקציב, ולכן התקציב קטן מהאמיתי\n"
              "וייווצרו הוראות מכירה מיותרות.\n"
              "הסיבה מופיעה באזהרה למעלה. ההמרה נעשית חי מ-TASE Data Hub,\n"
              "ואין טבלה ידנית להשלמה.[/dim]",
            border_style="red",
        ))
        return 1

    # --- עיבוד כל מדד ---
    router = DataSourceRouter()
    indexes = [args.index] if args.index else list(INDEX_NAMES)
    sleeves = []
    for index_name in indexes:
        sleeves.append(process_sleeve(index_name, portfolio, base_output_dir, args, router))

    console.print()
    for sleeve in sleeves:
        print_sleeve(sleeve)

    # --- דוח HTML ---
    output_path = Path(args.output) if args.output else Path(
        f"rebalance_{datetime.now().strftime('%Y-%m-%d')}.html"
    )
    html_text = render_html(
        sleeves=sleeves,
        buffer_pct=args.buffer,
        portfolio_file=Path(args.portfolio).name,
        global_warnings=portfolio.warnings,
    )
    output_path.write_text(html_text, encoding="utf-8")
    console.print(f"[green]✓[/green] הדוח נשמר: [cyan]{output_path}[/cyan]")

    if any(s.aborted for s in sleeves):
        console.print("[bold red]הסתיים עם שגיאות: מדד אחד או יותר לא חושב "
                      "בשל מחירים חסרים[/bold red]")
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, FileNotFoundError) as exc:
        console.print(Panel(f"[bold red]שגיאה:[/bold red] {exc}", border_style="red"))
        sys.exit(1)
    except KeyboardInterrupt:
        console.print("\n[yellow]בוטל על ידי המשתמש[/yellow]")
        sys.exit(130)
