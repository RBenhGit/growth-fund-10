#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
מערכת בניית קרן צמיחה 10
סקריפט ראשי להרצת תהליך בניית הקרן

Usage:
    python build_fund.py --index TASE125
    python build_fund.py --index SP500 --quarter Q4 --year 2025
    python build_fund.py --index SP500 --no-cache
"""

import argparse
import sys
import os
import logging
from pathlib import Path
from datetime import datetime
import time
import json

# Fix Windows console encoding for Hebrew (only on first import)
if sys.platform == "win32" and not hasattr(sys.stdout, "_original_encoding_fixed"):
    import codecs
    import io
    # Only wrap if stdout is still a TextIOWrapper with a buffer attribute
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = codecs.getwriter("utf-8")(sys.stdout.buffer)
        sys.stderr = codecs.getwriter("utf-8")(sys.stderr.buffer)
    sys.stdout._original_encoding_fixed = True
    os.environ["PYTHONIOENCODING"] = "utf-8"

# הוספת התיקייה הנוכחית ל-path
sys.path.insert(0, str(Path(__file__).parent))

from rich.console import Console
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, MofNCompleteColumn

from config import settings
from utils.date_utils import get_quarter_and_year, format_fund_name, get_current_date_string, get_fund_output_dir
from utils.deploy import deploy_fund_docs

# Configure logging after stdout fix to avoid stream detachment errors
logging.basicConfig(
    level=logging.INFO,
    format='%(message)s',
    handlers=[logging.StreamHandler(sys.stderr)]
)
logger = logging.getLogger(__name__)

# יצירת console עבור פלט יפה
console = Console()


def parse_arguments():
    """פרסור ארגומנטים משורת הפקודה"""
    parser = argparse.ArgumentParser(
        description="מערכת בניית קרן צמיחה 10",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
דוגמאות שימוש:
  python build_fund.py --index TASE125
  python build_fund.py --index SP500 --quarter Q4 --year 2025
  python build_fund.py --index SP500 --no-cache
  python build_fund.py --index SP500 --update
  python build_fund.py --index SP500 --update --dry-run
  python build_fund.py --index SP500 --quarter Q3 --year 2026 --deploy-only
        """
    )

    parser.add_argument(
        "--index",
        type=str,
        required=True,
        choices=["TASE125", "SP500"],
        help="שם המדד (TASE125 או SP500)"
    )

    parser.add_argument(
        "--quarter",
        type=str,
        choices=["Q1", "Q2", "Q3", "Q4"],
        help="רבעון (Q1-Q4). אם לא צוין - יחושב אוטומטית"
    )

    parser.add_argument(
        "--year",
        type=int,
        help="שנה. אם לא צוינה - תיקח השנה הנוכחית"
    )

    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="כפה רענון נתונים (התעלם מ-cache)"
    )

    parser.add_argument(
        "--debug",
        action="store_true",
        help="מצב debug (פלט מפורט)"
    )

    parser.add_argument(
        "--update",
        action="store_true",
        help="עדכון רבעוני (מבוסס LTM) במקום בנייה מלאה"
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="תצוגה מקדימה בלבד (ללא שמירת קבצים, למצב --update)"
    )

    parser.add_argument(
        "--deploy-only",
        action="store_true",
        help="פריסת מסמכים קיימים ל-Google Drive בלבד (ללא בנייה מחדש)"
    )

    return parser.parse_args()


def validate_settings():
    """בדיקת תקינות הגדרות"""
    try:
        settings.validate()
        return True
    except ValueError as e:
        console.print(f"[red]שגיאה בהגדרות:[/red] {e}")
        console.print("[yellow]אנא בדוק את קובץ .env[/yellow]")
        return False


def save_stock_to_cache(stock, cache_dir):
    """
    שמירת מניה ל-cache

    Args:
        stock: אובייקט Stock לשמירה
        cache_dir: תיקיית cache
    """
    import json

    stock_cache = cache_dir / f"{stock.symbol.replace('.', '_')}.json"

    try:
        # Log what we're about to save
        logger.debug(f"Saving {stock.symbol}: base_score={stock.base_score}, potential_score={stock.potential_score}")

        data = stock.model_dump()

        # Verify scores are in the data
        if stock.base_score is not None and data.get('base_score') is None:
            logger.error(f"BUG: {stock.symbol} has base_score={stock.base_score} but model_dump() returned null!")
        if stock.potential_score is not None and data.get('potential_score') is None:
            logger.error(f"BUG: {stock.symbol} has potential_score={stock.potential_score} but model_dump() returned null!")

        with open(stock_cache, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

        logger.debug(f"✓ Successfully wrote {stock_cache.name} ({stock_cache.stat().st_size} bytes)")

    except Exception as e:
        logger.error(f"Failed to save {stock.symbol} to cache: {e}")
        raise


def generate_stock_snapshots(symbols, cache_dir, snapshot_dir):
    """
    יצירת דוח HTML (snapshot) לכל סימול, ב-Fund_Docs/{INDEX}/{QUARTER}/snapshot/.

    שימוש חוזר בקוד המבחן ה-Claude Code stock-snapshot: כל snapshot נקרא מחדש
    מ-cache_dir בדיסק (לא מאובייקט Stock בזיכרון) — כך אותה פונקציה עובדת זהה
    הן לבנייה מלאה (~500 מניות) והן לעדכון רבעוני (~50 מניות), ומחייבת שה-cache
    יהיה טרי לפני הקריאה (תכונה מובנית בחתימה, לא כלל שהקורא צריך לזכור).

    כישלון עבור סימול בודד אינו עוצר את הריצה (רק לוג + דילוג); כישלון גורף
    (למשל import נכשל) נתפס ומוחזר כסיכום ריק, ואינו מפיל את הבנייה/העדכון.

    Args:
        symbols: רשימת סימולים בפורמט מקווקו, למשל "AAPL.US"
        cache_dir: תיקיית cache/stocks_data
        snapshot_dir: תיקיית היעד, למשל Fund_Docs/SP500/Q3_2026/snapshot

    Returns:
        dict: {"ok": int, "failed": int, "failed_symbols": list[str]}
    """
    import sys as _sys

    summary = {"ok": 0, "failed": 0, "failed_symbols": []}

    skill_dir = Path(__file__).parent / ".claude" / "skills" / "stock-snapshot" / "scripts"
    if str(skill_dir) not in _sys.path:
        _sys.path.insert(0, str(skill_dir))

    try:
        # generate_snapshot.py's own module-level code inserts the sibling
        # chart skill's scripts dir onto sys.path and imports build_chart_data
        # from it into its own namespace — so import everything through
        # generate_snapshot, not generate_chart directly. Importing
        # `from generate_chart import build_chart_data` first would fail:
        # nothing has added the chart skill's scripts dir to sys.path yet.
        from generate_snapshot import build_chart_data, recompute_eligibility, render_html
        from utils.cache_loader import load_cached_stock
    except Exception as e:
        logger.error(f"Snapshot generation unavailable — could not import skill modules: {e}")
        return summary

    snapshot_dir.mkdir(parents=True, exist_ok=True)

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        MofNCompleteColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("[cyan]יצירת snapshots...", total=len(symbols))
        for symbol in symbols:
            try:
                cache_file = cache_dir / f"{symbol.replace('.', '_')}.json"
                chart_data = build_chart_data(cache_file)
                stock = load_cached_stock(symbol, cache_dir)
                if stock is None:
                    raise ValueError("cache file present but failed to load as Stock")
                elig = recompute_eligibility(stock)
                html_out = render_html(stock, chart_data, elig)
                out_path = snapshot_dir / f"{chart_data['ticker']}.html"
                out_path.write_text(html_out, encoding="utf-8")
                summary["ok"] += 1
            except Exception as e:
                summary["failed"] += 1
                summary["failed_symbols"].append(symbol)
                logger.warning(f"Snapshot failed for {symbol}: {e}")
            progress.advance(task)

    console.print(
        f"  [green]✓[/green] {summary['ok']} snapshots נוצרו"
        + (f", [yellow]{summary['failed']} נכשלו[/yellow]" if summary["failed"] else "")
    )
    if summary["failed_symbols"]:
        shown = summary["failed_symbols"][:20]
        more = "..." if summary["failed"] > 20 else ""
        logger.warning(f"Snapshot failures ({summary['failed']}): {shown}{more}")

    # רענון דף ה-viewer הפנימי (Fund_Docs/snapshot_viewer.html) — best-effort,
    # לעולם לא מפיל בנייה. snapshot_dir = Fund_Docs/{INDEX}/{QUARTER}/snapshot
    try:
        from utils.snapshot_viewer import build_viewer
        viewer = build_viewer(Path(snapshot_dir).parents[2])
        if viewer:
            console.print(f"  [green]✓[/green] Snapshot viewer: {viewer}")
    except Exception as e:
        logger.warning(f"Snapshot viewer refresh failed: {e}")

    return summary


from utils.dedup import get_base_company_name, select_stocks_skip_duplicates


def write_data_quality_log(
    index_name: str,
    quarter: str,
    year: int,
    constituents: list,
    validated_stocks: list,
    data_failures: dict
) -> str:
    """
    כתיבת דוח איכות נתונים לקובץ לוג
    Write data quality report to log file

    Args:
        index_name: Index name (TASE125/SP500)
        quarter: Quarter (Q1-Q4)
        year: Year
        constituents: Original list of index constituents
        validated_stocks: List of stocks that passed validation
        data_failures: Dictionary of data failure categories

    Returns:
        str: Path to created log file
    """
    # Create log filename with timestamp
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    fund_name = format_fund_name(quarter, year, index_name)
    log_filename = f"logs/data_quality_{index_name}_{quarter}_{year}_{timestamp}.log"

    # Ensure logs directory exists
    os.makedirs("logs", exist_ok=True)

    with open(log_filename, 'w', encoding='utf-8') as f:
        # Header
        f.write("=" * 70 + "\n")
        f.write(f"DATA QUALITY REPORT: {fund_name}\n")
        f.write(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write("=" * 70 + "\n\n")

        # Summary
        total_stocks = len(constituents)
        failed_stocks = sum(len(v) for v in data_failures.values())
        passed_stocks = len(validated_stocks)

        f.write("SUMMARY\n")
        f.write("-" * 70 + "\n")
        f.write(f"Total stocks in index: {total_stocks}\n")
        f.write(f"Successfully validated: {passed_stocks}\n")
        f.write(f"Failed validation: {failed_stocks}\n\n")

        # Detailed failures by category
        f.write("VALIDATION FAILURES BY CATEGORY\n")
        f.write("-" * 70 + "\n\n")

        if data_failures.get('not_found'):
            f.write(f"1. DATA NOT FOUND ({len(data_failures['not_found'])} stocks)\n")
            for failure in data_failures['not_found']:
                f.write(f"   - {failure['symbol']} ({failure['name']})\n")
                f.write(f"     Reason: {failure['reason']}\n\n")

        if data_failures.get('api_error'):
            f.write(f"2. API ERRORS ({len(data_failures['api_error'])} stocks)\n")
            for failure in data_failures['api_error']:
                f.write(f"   - {failure['symbol']} ({failure['name']})\n")
                f.write(f"     Reason: {failure['reason']}\n\n")

        if data_failures.get('financial_validation'):
            f.write(f"3. FINANCIAL DATA VALIDATION FAILED ({len(data_failures['financial_validation'])} stocks)\n")
            for failure in data_failures['financial_validation']:
                f.write(f"   - {failure['symbol']} ({failure['name']})\n")
                f.write(f"     Reason: {failure['reason']}\n")
                f.write(f"     Note: Check logs for specific validation issues\n\n")

        if data_failures.get('pricing_validation'):
            f.write(f"4. PRICING DATA VALIDATION FAILED ({len(data_failures['pricing_validation'])} stocks)\n")
            for failure in data_failures['pricing_validation']:
                f.write(f"   - {failure['symbol']} ({failure['name']})\n")
                f.write(f"     Reason: {failure['reason']}\n")
                f.write(f"     Note: Check logs for specific validation issues\n\n")

        # List of excluded stocks
        f.write("\nSTOCKS EXCLUDED FROM FUND ANALYSIS\n")
        f.write("-" * 70 + "\n")
        excluded_symbols = set()
        for failures in data_failures.values():
            for failure in failures:
                excluded_symbols.add(failure['symbol'])

        if excluded_symbols:
            for symbol in sorted(excluded_symbols):
                f.write(f"- {symbol}\n")
        else:
            f.write("(None - all stocks passed validation)\n")

        # Recommendations
        f.write("\n\nRECOMMENDATIONS\n")
        f.write("-" * 70 + "\n")
        if failed_stocks > 0:
            f.write("1. Review logs for detailed validation error messages\n")
            f.write("2. Check TwelveData API status if multiple stocks fail\n")
            f.write("3. Stocks with 'null' prices may need manual data verification\n")
            f.write("4. Consider upgrading TwelveData plan if rate limits are hit\n")
        else:
            f.write("All stocks passed validation successfully!\n")

        f.write("\n" + "=" * 70 + "\n")

    return log_filename


def build_fund(index_name: str, quarter: str, year: int, use_cache: bool):
    """
    תהליך בניית הקרן - 14 שלבים

    Args:
        index_name: שם המדד (TASE125/SP500)
        quarter: רבעון (Q1-Q4)
        year: שנה
        use_cache: האם להשתמש ב-cache
    """
    import json
    import os
    from pathlib import Path
    from data_sources.router import DataSourceRouter
    from data_sources.adapter import DataSourceAdapter
    from data_sources.index_constituents import fetch_tase_constituents, is_tase_index, write_status
    from data_sources.exceptions import (
        DataSourceError,
        DataSourceConnectionError,
        DataSourceAuthenticationError,
        DataSourceRateLimitError,
        DataSourceNotFoundError
    )
    from models import Stock, Fund, FundPosition
    from fund_builder import FundBuilder
    from rich.table import Table

    console.print(Panel.fit(
        f"[bold cyan]בונה קרן: {format_fund_name(quarter, year, index_name)}[/bold cyan]",
        border_style="cyan"
    ))

    # יצירת data sources עם ניתוב חכם - מקורות נפרדים לנתונים פיננסיים ומחירים
    router = DataSourceRouter()
    adapter = DataSourceAdapter()

    try:
        financial_source = router.get_financial_source(index_name)
        pricing_source = router.get_pricing_source(index_name)
    except ValueError as e:
        console.print(f"[bold red]❌ שגיאת הגדרה:[/bold red] {e}")
        console.print("\n[yellow]אנא הגדר מפתחות API בקובץ .env[/yellow]")
        sys.exit(1)

    financial_source_name = financial_source.__class__.__name__
    pricing_source_name = pricing_source.__class__.__name__

    # בדיקה אם שני המקורות זהים ותומכים בקריאה מאוחדת
    use_unified_call = (
        financial_source == pricing_source and
        hasattr(financial_source, 'get_stock_data') and
        callable(getattr(financial_source, 'get_stock_data', None))
    )

    # הצגת הגדרות מקורות הנתונים
    optimization_note = "\n[dim]אופטימיזציה: שימוש בקריאה מאוחדת (חוסך קריאות API)[/dim]" if use_unified_call else ""
    console.print(Panel(
        f"[bold cyan]הגדרות מקורות נתונים[/bold cyan]\n\n"
        f"מדד: [yellow]{index_name}[/yellow]\n"
        f"מקור נתונים פיננסיים: [yellow]{financial_source_name}[/yellow]\n"
        f"מקור נתוני מחירים: [yellow]{pricing_source_name}[/yellow]\n"
        f"שימוש ב-cache: [yellow]{'מופעל' if use_cache else 'כבוי'}[/yellow]"
        f"{optimization_note}",
        border_style="cyan"
    ))

    # בדיקת חיבור למקורות נתונים
    console.print("\n[bold cyan]בודק חיבור למקורות נתונים...[/bold cyan]")

    try:
        if not financial_source.login():
            raise DataSourceConnectionError(f"לא ניתן להתחבר למקור נתונים פיננסיים: {financial_source_name}")
        console.print(f"[green]✓ מחובר ל-{financial_source_name} (נתונים פיננסיים)[/green]")
    except DataSourceAuthenticationError as e:
        console.print(f"[bold red]❌ שגיאת אימות:[/bold red] {e}")
        console.print("\n[yellow]אנא בדוק את מפתח ה-API בקובץ .env[/yellow]")
        sys.exit(1)
    except DataSourceConnectionError as e:
        console.print(f"[bold red]❌ שגיאת התחברות:[/bold red] {e}")
        console.print("\n[yellow]אנא בדוק את החיבור לאינטרנט[/yellow]")
        sys.exit(1)
    except DataSourceError as e:
        console.print(f"[bold red]❌ שגיאת מקור נתונים:[/bold red] {e}")
        sys.exit(1)

    # בדיקת חיבור למקור מחירים (רק אם שונה ממקור הנתונים הפיננסיים)
    if pricing_source_name != financial_source_name:
        try:
            if not pricing_source.login():
                raise DataSourceConnectionError(f"לא ניתן להתחבר למקור נתוני מחירים: {pricing_source_name}")
            console.print(f"[green]✓ מחובר ל-{pricing_source_name} (נתוני מחירים)[/green]")
        except DataSourceError as e:
            console.print(f"[yellow]⚠ אזהרה:[/yellow] לא ניתן להתחבר למקור מחירים: {e}")
            console.print(f"[yellow]ממשיך עם מקור הנתונים הפיננסיים בלבד[/yellow]")
            pricing_source = financial_source  # Fallback to financial source

    builder = FundBuilder(index_name)
    fund_name = format_fund_name(quarter, year, index_name)

    # תיקיות cache ופלט
    cache_dir = settings.CACHE_DIR / "stocks_data"
    output_dir = get_fund_output_dir(settings.OUTPUT_DIR, index_name, quarter, year)
    cache_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console
    ) as progress:

        # ===== שלב 1: איסוף רשימת מניות מהמדד =====
        task1 = progress.add_task("[cyan]שלב 1: איסוף רשימת מניות מהמדד...", total=None)
        try:
            constituents_cache = cache_dir.parent / "index_constituents" / f"{index_name}_{quarter}_{year}.json"
            constituents_cache.parent.mkdir(parents=True, exist_ok=True)

            if is_tase_index(index_name):
                # מדדי ת"א: תמיד הרכב עדכני מ-TASE Data Hub. בלי cache ובלי נפילה לרשימה ישנה.
                # The saved file is a record of what this run used, never read back.
                try:
                    constituents = fetch_tase_constituents(index_name)
                except DataSourceError as e:
                    console.print(
                        f"[bold red]❌ לא הצלחתי להוריד את הרכב המדד העדכני מ-TASE Data Hub. "
                        f"הבנייה נעצרה כדי לא לבנות קרן מרשימה ישנה.[/bold red]\n   {e}"
                    )
                    logger.error(f"Index constituents download failed, build stopped: {e}")
                    write_status(index_name, False, str(e))
                    sys.exit(2)
                with open(constituents_cache, "w", encoding="utf-8") as f:
                    json.dump(constituents, f, ensure_ascii=False, indent=2)
                trade_date = constituents[0].get("trade_date") if constituents else None
                write_status(index_name, True, f"{len(constituents)} members, trade date {trade_date}")
                console.print(
                    f"  [green]✓[/green] הורדו {len(constituents)} מניות במדד מ-TASE Data Hub"
                    + (f" (יום מסחר {trade_date})" if trade_date else "")
                )
            elif use_cache and constituents_cache.exists():
                with open(constituents_cache, "r", encoding="utf-8") as f:
                    constituents = json.load(f)
                console.print(f"  [green]✓[/green] נטענו {len(constituents)} מניות מ-cache")
            else:
                constituents = financial_source.get_index_constituents(index_name)
                with open(constituents_cache, "w", encoding="utf-8") as f:
                    json.dump(constituents, f, ensure_ascii=False, indent=2)
                console.print(f"  [green]✓[/green] נמצאו {len(constituents)} מניות במדד")

            # Display estimated processing time
            import math
            # Financial only: 3 calls × ~100 credits = ~300 credits/stock
            # With Pro 1597 plan and 65% safety: 1597 * 0.65 / 300 = ~3.5 stocks/min
            # yfinance handles pricing (free, no rate limit)
            estimated_stocks_per_minute = 3  # With yfinance for pricing + 65% safety margin
            minutes_needed = math.ceil(len(constituents) / estimated_stocks_per_minute)
            console.print(
                f"\n  ⏱️  [yellow]זמן משוער / Estimated time: {minutes_needed}-{minutes_needed + 5} דקות / minutes[/yellow]"
            )
            console.print(
                f"  [dim](~{estimated_stocks_per_minute} מניות לדקה - ~300 credits/stock for financials, yfinance for pricing)[/dim]"
            )

            progress.update(task1, completed=True)
        except Exception as e:
            progress.update(task1, completed=True)
            raise RuntimeError(f"שלב 1 נכשל: {e}")

        # ===== שלב 2: סינון מניות בסיס =====
        task2 = progress.add_task("[cyan]שלב 2: סינון מניות לקרן הבסיס...", total=None)
        try:
            suffix = ".US" if index_name == "SP500" else ".TA"
            base_eligible = []
            all_loaded_stocks = []

            # Initialize failure tracking
            data_failures = {
                'not_found': [],           # Stock not found in data source
                'api_error': [],           # API errors during fetch
                'financial_validation': [], # Financial data failed validation
                'pricing_validation': [],  # Pricing data failed validation
            }

            # Initialize progress tracking
            total_credits_estimate = 0
            stocks_processed = 0
            start_time = time.time()

            for constituent in constituents:  # עובר על כל המניות במדד
                symbol = constituent["symbol"]
                if not symbol.endswith(suffix):
                    symbol = f"{symbol}{suffix}"

                stock_cache = cache_dir / f"{symbol.replace('.', '_')}.json"

                try:
                    # ALWAYS fetch fresh data from API (no cache loading for stock data)
                    # אופטימיזציה: קריאה מאוחדת אם שני המקורות זהים
                    if use_unified_call:
                        logger.info(f"שולף נתוני {symbol} באמצעות קריאה מאוחדת מ-{financial_source_name}")
                        try:
                            financial_data, market_data = financial_source.get_stock_data(symbol, years=5)
                        except DataSourceNotFoundError:
                            # Track failure
                            data_failures['not_found'].append({
                                'symbol': symbol,
                                'name': constituent['name'],
                                'reason': 'Stock not found in data source'
                            })
                            logger.warning(f"מניה {symbol} לא נמצאה ב-{financial_source_name}, מדלג")
                            continue
                        except DataSourceRateLimitError as e:
                            logger.error(f"הגעת למגבלת קריאות API: {e}")
                            console.print(
                                f"[yellow]⚠ הגעת למגבלת קריאות API של {financial_source_name}[/yellow]\n"
                                "[yellow]נסה שוב מאוחר יותר או פנה לתמיכה[/yellow]"
                            )
                            raise  # Stop processing
                        except DataSourceError as e:
                            # Track failure
                            data_failures['api_error'].append({
                                'symbol': symbol,
                                'name': constituent['name'],
                                'reason': f'API error: {str(e)}'
                            })
                            logger.error(f"שגיאה בשליפת נתונים עבור {symbol}: {e}, מדלג")
                            continue

                        # תיקוף נתונים פיננסיים (strict validation for all indices)
                        if not adapter.validate_financial_data(financial_data, symbol, financial_source_name,
                                                              is_index_constituent=False):
                            # Track failure
                            data_failures['financial_validation'].append({
                                'symbol': symbol,
                                'name': constituent['name'],
                                'reason': 'Invalid financial data (see logs for details)'
                            })
                            logger.error(f"נתונים פיננסיים לא תקינים עבור {symbol}, מדלג")
                            continue

                        # תיקוף נתוני שוק (strict validation for all indices)
                        if not adapter.validate_market_data(market_data, symbol, financial_source_name,
                                                           is_index_constituent=False):
                            # Track failure
                            data_failures['pricing_validation'].append({
                                'symbol': symbol,
                                'name': constituent['name'],
                                'reason': 'Invalid pricing data (see logs for details)'
                            })
                            logger.error(f"נתוני מחירים לא תקינים עבור {symbol}, מדלג")
                            continue

                    else:
                        # שליפה ממקורות נפרדים - נתונים פיננסיים ומחירים
                        logger.info(
                            f"שולף נתוני {symbol}: "
                            f"פיננסיים מ-{financial_source_name}, "
                            f"מחירים מ-{pricing_source_name}"
                        )

                        # שליפת נתונים פיננסיים
                        try:
                            financial_data = financial_source.get_stock_financials(symbol, years=5)
                        except DataSourceNotFoundError:
                            # Track failure
                            data_failures['not_found'].append({
                                'symbol': symbol,
                                'name': constituent['name'],
                                'reason': 'Stock not found in financial data source'
                            })
                            logger.warning(f"מניה {symbol} לא נמצאה ב-{financial_source_name}, מדלג")
                            continue
                        except DataSourceRateLimitError as e:
                            logger.error(f"הגעת למגבלת קריאות API: {e}")
                            console.print(
                                f"[yellow]⚠ הגעת למגבלת קריאות API של {financial_source_name}[/yellow]\n"
                                "[yellow]נסה שוב מאוחר יותר או פנה לתמיכה[/yellow]"
                            )
                            raise  # Stop processing
                        except DataSourceError as e:
                            # Track failure
                            data_failures['api_error'].append({
                                'symbol': symbol,
                                'name': constituent['name'],
                                'reason': f'Financial API error: {str(e)}'
                            })
                            logger.error(f"שגיאה בשליפת נתונים פיננסיים עבור {symbol}: {e}, מדלג")
                            continue

                        # תיקוף נתונים פיננסיים (strict validation for all indices)
                        if not adapter.validate_financial_data(financial_data, symbol, financial_source_name,
                                                              is_index_constituent=False):
                            # Track failure
                            data_failures['financial_validation'].append({
                                'symbol': symbol,
                                'name': constituent['name'],
                                'reason': 'Invalid financial data (see logs for details)'
                            })
                            logger.error(f"נתונים פיננסיים לא תקינים עבור {symbol}, מדלג")
                            continue

                        # שליפת נתוני מחירים
                        # Normalize symbol for pricing source (e.g., strip .US for yfinance)
                        _source_name_map = {'YFinanceSource': 'yfinance', 'TwelveDataSource': 'twelvedata', 'AlphaVantageSource': 'alphavantage'}
                        pricing_symbol = adapter.normalize_symbol(symbol, index_name, _source_name_map.get(pricing_source_name, 'yfinance'))

                        # Get fiscal dates from financial source for discrete price fetching
                        fiscal_dates = None
                        if hasattr(financial_source, '_last_fiscal_dates'):
                            fiscal_dates = financial_source._last_fiscal_dates.get(symbol)

                        try:
                            market_data = pricing_source.get_stock_market_data(pricing_symbol, fiscal_dates=fiscal_dates)
                        except DataSourceNotFoundError:
                            # Track failure
                            data_failures['not_found'].append({
                                'symbol': symbol,
                                'name': constituent['name'],
                                'reason': 'Pricing data not found'
                            })
                            logger.warning(f"נתוני מחירים עבור {symbol} לא נמצאו ב-{pricing_source_name}, מדלג")
                            continue
                        except DataSourceError as e:
                            # Track failure
                            data_failures['api_error'].append({
                                'symbol': symbol,
                                'name': constituent['name'],
                                'reason': f'Pricing API error: {str(e)}'
                            })
                            logger.error(f"שגיאה בשליפת נתוני מחירים עבור {symbol}: {e}, מדלג")
                            continue

                        # תיקוף נתוני שוק (strict validation for all indices)
                        if not adapter.validate_market_data(market_data, symbol, pricing_source_name,
                                                           is_index_constituent=False):
                            # Track failure
                            data_failures['pricing_validation'].append({
                                'symbol': symbol,
                                'name': constituent['name'],
                                'reason': 'Invalid pricing data (see logs for details)'
                            })
                            logger.error(f"נתוני מחירים לא תקינים עבור {symbol}, מדלג")
                            continue

                    # יצירת אובייקט המניה
                    stock = Stock(
                        symbol=symbol,
                        name=constituent["name"],
                        index=index_name,
                        financial_data=financial_data,
                        market_data=market_data
                    )

                    all_loaded_stocks.append(stock)

                    # בדיקת כשירות ועדכון דגלים
                    stock.is_eligible_for_base = stock.check_base_eligibility()
                    stock.is_eligible_for_potential = stock.check_potential_eligibility()

                    if stock.is_eligible_for_base:
                        base_eligible.append(stock)

                    # שמירה/עדכון cache
                    save_stock_to_cache(stock, cache_dir)

                    # Update progress tracking
                    stocks_processed += 1
                    credits_per_stock = 300  # ~100 credits/call × 3 financial calls (pricing via yfinance = free)
                    total_credits_estimate += credits_per_stock
                    elapsed_time = time.time() - start_time

                    # Display progress every stock
                    if settings.DEBUG_MODE or stocks_processed % 5 == 0 or stocks_processed <= 10:
                        console.print(
                            f"  [green]✓[/green] {symbol} | "
                            f"מניה {stocks_processed}/{len(constituents)} | "
                            f"זיכויים משוערים: ~{total_credits_estimate} | "
                            f"זמן: {elapsed_time:.0f}s"
                        )

                except Exception as e:
                    if settings.DEBUG_MODE:
                        console.print(f"  [yellow]⚠[/yellow] שגיאה בטעינת {symbol}: {e}")
                    continue

            builder.all_stocks = all_loaded_stocks
            builder.base_candidates = base_eligible

            # Report data acquisition statistics
            total_constituents = len(constituents)
            total_loaded = len(all_loaded_stocks)
            total_failed = sum(len(failures) for failures in data_failures.values())

            # Credit Usage Summary
            total_elapsed_minutes = (time.time() - start_time) / 60
            effective_rate = stocks_processed / total_elapsed_minutes if total_elapsed_minutes > 0 else 0
            avg_credits = total_credits_estimate / stocks_processed if stocks_processed > 0 else 0

            console.print(f"\n[bold green]💳 סיכום שימוש בזיכויים / Credit Usage Summary[/bold green]")
            console.print(f"  מניות שעובדו / Stocks processed: {stocks_processed}")
            console.print(f"  ממוצע זיכויים למניה / Avg credits/stock: {avg_credits:.1f}")
            console.print(f"  סה\"כ זיכויים משוערים / Total credits (est): ~{total_credits_estimate}")
            console.print(f"  זמן כולל / Total time: {total_elapsed_minutes:.1f} minutes")
            console.print(f"  קצב עיבוד / Effective rate: {effective_rate:.1f} stocks/minute")

            console.print(f"\n[bold cyan]📊 סטטיסטיקת רכישת נתונים / Data Acquisition Statistics[/bold cyan]")
            console.print(f"  סה\"כ מניות במדד / Total constituents: {total_constituents}")
            console.print(f"  נטענו בהצלחה / Successfully loaded: {total_loaded} ({total_loaded/total_constituents*100:.1f}%)")
            console.print(f"  נכשלו / Failed: {total_failed} ({total_failed/total_constituents*100:.1f}%)")

            if total_failed > 0:
                console.print("\n[yellow]📋 פירוט כשלונות / Failure Breakdown:[/yellow]")

                if data_failures['not_found']:
                    console.print(f"\n  [yellow]לא נמצאו במקור הנתונים / Not found ({len(data_failures['not_found'])}):[/yellow]")
                    for failure in data_failures['not_found']:
                        console.print(f"    • {failure['symbol']} - {failure['name']}")

                if data_failures['api_error']:
                    console.print(f"\n  [yellow]שגיאות API / API errors ({len(data_failures['api_error'])}):[/yellow]")
                    for failure in data_failures['api_error']:
                        console.print(f"    • {failure['symbol']} - {failure['name']}")
                        console.print(f"      {failure['reason']}")

                if data_failures['financial_validation']:
                    console.print(f"\n  [red]נתונים פיננסיים לא תקינים / Invalid financial data ({len(data_failures['financial_validation'])}):[/red]")
                    for failure in data_failures['financial_validation']:
                        console.print(f"    • {failure['symbol']} - {failure['name']}")

                if data_failures['pricing_validation']:
                    console.print(f"\n  [red]נתוני מחירים לא תקינים / Invalid pricing data ({len(data_failures['pricing_validation'])}):[/red]")
                    for failure in data_failures['pricing_validation']:
                        console.print(f"    • {failure['symbol']} - {failure['name']}")

                # Log failures to file for analysis
                failure_log = {
                    'timestamp': datetime.now().isoformat(),
                    'index': index_name,
                    'quarter': quarter,
                    'year': year,
                    'total_constituents': total_constituents,
                    'loaded': total_loaded,
                    'failed': total_failed,
                    'failures': data_failures
                }

                log_dir = Path('logs')
                log_dir.mkdir(exist_ok=True)
                log_file = log_dir / f'data_failures_{index_name}_{quarter}_{year}.json'

                with open(log_file, 'w', encoding='utf-8') as f:
                    json.dump(failure_log, f, indent=2, ensure_ascii=False)

                logger.info(f"Failure log saved to {log_file}")

            console.print(f"\n  [green]✓[/green] נמצאו {len(base_eligible)} מניות כשירות לקרן בסיס")
            progress.update(task2, completed=True)

            # Generate data quality log
            log_file = write_data_quality_log(
                index_name=index_name,
                quarter=quarter,
                year=year,
                constituents=constituents,
                validated_stocks=all_loaded_stocks,
                data_failures=data_failures
            )
            console.print(f"  [cyan]📋 Data quality log: {log_file}[/cyan]")

        except Exception as e:
            progress.update(task2, completed=True)
            raise RuntimeError(f"שלב 2 נכשל: {e}")

        # ===== שלב 3: חישוב וציון מניות הבסיס =====
        task3 = progress.add_task("[cyan]שלב 3: חישוב וציון מניות הבסיס...", total=None)
        try:
            ranked_base = builder.score_and_rank_base_stocks(builder.base_candidates)

            # עדכון cache עם ציונים
            logger.info(f"Step 3: Updating cache for {len(ranked_base)} base stocks...")
            for i, stock in enumerate(ranked_base):
                if settings.DEBUG_MODE and i < 5:  # Log first 5 in debug mode
                    logger.debug(f"  Saving {stock.symbol} with base_score={stock.base_score}")
                save_stock_to_cache(stock, cache_dir)
            logger.info(f"Step 3: Cache update complete for {len(ranked_base)} stocks")

            console.print(f"  [green]✓[/green] דורגו {len(ranked_base)} מניות")
            progress.update(task3, completed=True)
        except Exception as e:
            progress.update(task3, completed=True)
            raise RuntimeError(f"שלב 3 נכשל: {e}")

        # ===== שלב 4: בחירת 6 מניות הבסיס =====
        task4 = progress.add_task("[cyan]שלב 4: בחירת 6 מניות הבסיס...", total=None)
        try:
            # בחירה תוך דילוג על כפילויות של Alphabet
            builder.selected_base = select_stocks_skip_duplicates(ranked_base, 6)
            console.print(f"  [green]✓[/green] נבחרו 6 מניות בסיס")
            progress.update(task4, completed=True)
        except Exception as e:
            progress.update(task4, completed=True)
            raise RuntimeError(f"שלב 4 נכשל: {e}")

        # ===== שלב 5: הכנת רשימה למניות פוטנציאל =====
        task5 = progress.add_task("[cyan]שלב 5: הכנת רשימה למניות פוטנציאל...", total=None)
        try:
            base_symbols = {s.symbol for s in builder.selected_base}
            potential_pool = [s for s in builder.all_stocks if s.symbol not in base_symbols]
            console.print(f"  [green]✓[/green] {len(potential_pool)} מניות זמינות לפוטנציאל")
            progress.update(task5, completed=True)
        except Exception as e:
            progress.update(task5, completed=True)
            raise RuntimeError(f"שלב 5 נכשל: {e}")

        # ===== שלב 6: סינון מניות פוטנציאל =====
        task6 = progress.add_task("[cyan]שלב 6: סינון מניות פוטנציאל...", total=None)
        try:
            potential_eligible = []
            for stock in potential_pool:
                if stock.check_potential_eligibility():
                    potential_eligible.append(stock)
            builder.potential_candidates = potential_eligible
            console.print(f"  [green]✓[/green] נמצאו {len(potential_eligible)} מניות כשירות לפוטנציאל")
            progress.update(task6, completed=True)
        except Exception as e:
            progress.update(task6, completed=True)
            raise RuntimeError(f"שלב 6 נכשל: {e}")

        # ===== שלב 7: חישוב ציון פוטנציאל =====
        task7 = progress.add_task("[cyan]שלב 7: חישוב ציון פוטנציאל...", total=None)
        try:
            ranked_potential = builder.score_and_rank_potential_stocks(builder.potential_candidates)

            # עדכון cache עם ציונים
            logger.info(f"Step 7: Updating cache for {len(ranked_potential)} potential stocks...")
            for i, stock in enumerate(ranked_potential):
                if settings.DEBUG_MODE and i < 5:  # Log first 5 in debug mode
                    logger.debug(f"  Saving {stock.symbol} with potential_score={stock.potential_score}")
                save_stock_to_cache(stock, cache_dir)
            logger.info(f"Step 7: Cache update complete for {len(ranked_potential)} stocks")

            console.print(f"  [green]✓[/green] דורגו {len(ranked_potential)} מניות פוטנציאל")
            progress.update(task7, completed=True)
        except Exception as e:
            progress.update(task7, completed=True)
            raise RuntimeError(f"שלב 7 נכשל: {e}")

        # ===== שלב 8: בחירת ארבע מניות פוטנציאל =====
        task8 = progress.add_task("[cyan]שלב 8: בחירת ארבע מניות פוטנציאל...", total=None)
        try:
            # בחירה תוך דילוג על כפילויות של Alphabet
            builder.selected_potential = select_stocks_skip_duplicates(ranked_potential, 4)
            console.print(f"  [green]✓[/green] נבחרו 4 מניות פוטנציאל")
            progress.update(task8, completed=True)
        except Exception as e:
            progress.update(task8, completed=True)
            raise RuntimeError(f"שלב 8 נכשל: {e}")

        # ===== שלב 9: הקצאת משקלים =====
        task9 = progress.add_task("[cyan]שלב 9: הקצאת משקלים קבועים...", total=None)
        try:
            all_selected = builder.selected_base + builder.selected_potential
            for i, stock in enumerate(all_selected):
                stock._assigned_weight = settings.FUND_WEIGHTS[i]
            console.print(f"  [green]✓[/green] הוקצו משקלים ל-10 מניות")
            progress.update(task9, completed=True)
        except Exception as e:
            progress.update(task9, completed=True)
            raise RuntimeError(f"שלב 9 נכשל: {e}")

        # ===== שלב 10: חישוב עלות מינימלית ליחידת קרן =====
        task10 = progress.add_task("[cyan]שלב 10: חישוב עלות מינימלית ליחידת קרן...", total=None)
        try:
            positions = [(stock, stock._assigned_weight) for stock in all_selected]
            min_cost, shares_dict = builder.calculate_minimum_fund_cost(positions)
            console.print(f"  [green]✓[/green] עלות מינימלית: {min_cost:,.2f}")
            progress.update(task10, completed=True)
        except Exception as e:
            progress.update(task10, completed=True)
            raise RuntimeError(f"שלב 10 נכשל: {e}")

        # ===== שלב 11: הצגת הקרן הסופית =====
        task11 = progress.add_task("[cyan]שלב 11: יצירת טבלת הקרן...", total=None)
        try:
            fund_positions = []
            for i, stock in enumerate(all_selected):
                position_type = "בסיס" if i < 6 else "פוטנציאל"
                fund_positions.append(FundPosition(
                    stock=stock,
                    weight=stock._assigned_weight,
                    shares_per_unit=shares_dict.get(stock.symbol, 0),
                    position_type=position_type
                ))

            fund = Fund(
                name=fund_name,
                quarter=quarter,
                year=year,
                index=index_name,
                positions=fund_positions,
                minimum_cost=min_cost
            )
            console.print(f"  [green]✓[/green] נוצרה טבלת קרן עם 10 מניות")
            progress.update(task11, completed=True)
        except Exception as e:
            progress.update(task11, completed=True)
            raise RuntimeError(f"שלב 11 נכשל: {e}")

        # ===== שלב 12: יצירת מסמך עדכון קרן =====
        task12 = progress.add_task("[cyan]שלב 12: יצירת מסמך עדכון...", total=None)
        try:
            update_doc_path = output_dir / f"{fund_name}_Update.md"

            # חישוב סטטיסטיקות סינון
            total_stocks = len(constituents)
            num_base_eligible = len(base_eligible)
            num_potential_eligible = len(potential_eligible)
            # מניות שלא עברו אף סינון (לא בסיס ולא פוטנציאל)
            num_rejected = total_stocks - len([
                s for s in all_loaded_stocks
                if s.is_eligible_for_base or s.is_eligible_for_potential
            ])
            pct = lambda n: f"{n / total_stocks * 100:.1f}%" if total_stocks > 0 else "0%"

            stats_table = (
                "## סטטיסטיקות סינון\n\n"
                "| מדד | מספר | אחוז |\n"
                "|-----|------|------|\n"
                f"| סה\"כ מניות במדד | {total_stocks} | 100% |\n"
                f"| כשירות לבסיס | {num_base_eligible} | {pct(num_base_eligible)} |\n"
                f"| כשירות לפוטנציאל | {num_potential_eligible} | {pct(num_potential_eligible)} |\n"
                f"| נדחו (לא עברו סינון) | {num_rejected} | {pct(num_rejected)} |\n"
                "\n"
            )

            with open(update_doc_path, "w", encoding="utf-8") as f:
                f.write(f"# עדכון קרן {fund_name}\n\n")
                f.write(f"תאריך עדכון: {get_current_date_string()}\n\n")
                f.write(stats_table)
                f.write("## מניות בסיס מדורגות\n\n")
                f.write("| דירוג | שם חברה | סימול | ציון |\n")
                f.write("|-------|---------|-------|------|\n")
                for i, stock in enumerate(ranked_base, 1):
                    f.write(f"| {i} | {stock.name} | {stock.symbol} | {stock.base_score:.2f} |\n")
                f.write("\n## מניות פוטנציאל מדורגות\n\n")
                f.write("| דירוג | שם חברה | סימול | ציון |\n")
                f.write("|-------|---------|-------|------|\n")
                for i, stock in enumerate(ranked_potential, 1):
                    f.write(f"| {i} | {stock.name} | {stock.symbol} | {stock.potential_score:.2f} |\n")
                f.write("\n## הרכב קרן סופי\n\n")
                f.write(fund.to_markdown())
            console.print(f"  [green]✓[/green] נוצר מסמך עדכון: {update_doc_path.name}")
            progress.update(task12, completed=True)
        except Exception as e:
            progress.update(task12, completed=True)
            raise RuntimeError(f"שלב 12 נכשל: {e}")

        # ===== שלב 13: יצירת מסמכי קרן סופיים =====
        task13 = progress.add_task("[cyan]שלב 13: יצירת מסמך קרן סופי...", total=None)
        try:
            final_doc_path = output_dir / f"{fund_name}.md"
            with open(final_doc_path, "w", encoding="utf-8") as f:
                f.write(f"# {fund_name}\n\n")
                f.write(f"תאריך יצירה: {get_current_date_string()}\n\n")
                f.write(f"מדד: {index_name}\n\n")
                f.write(stats_table)
                f.write(fund.to_markdown())
                f.write(f"\n**עלות מינימלית ליחידת קרן:** {min_cost:,.2f}\n")
            console.print(f"  [green]✓[/green] נוצר מסמך סופי: {final_doc_path.name}")
            progress.update(task13, completed=True)
        except Exception as e:
            progress.update(task13, completed=True)
            raise RuntimeError(f"שלב 13 נכשל: {e}")

        # ===== שלב 14: ולידציה ואימות =====
        task14 = progress.add_task("[cyan]שלב 14: ולידציה ואימות...", total=None)
        try:
            errors = builder.validate_fund(fund)
            if errors:
                console.print(f"  [red]✗[/red] נמצאו {len(errors)} שגיאות:")
                for error in errors:
                    console.print(f"    - {error}")
                raise RuntimeError("אימות הקרן נכשל")
            else:
                console.print(f"  [green]✓[/green] הקרן עברה את כל בדיקות האימות")
            progress.update(task14, completed=True)
        except Exception as e:
            progress.update(task14, completed=True)
            raise RuntimeError(f"שלב 14 נכשל: {e}")

        # ===== Verification: Check cache was updated with scores =====
        console.print("[cyan]Verifying cache was updated with scores...[/cyan]")
        sample_stocks = []
        if builder.selected_base:
            sample_stocks.append(builder.selected_base[0])
        if builder.selected_potential:
            sample_stocks.append(builder.selected_potential[0])

        cache_verification_passed = True
        for stock in sample_stocks:
            stock_cache = cache_dir / f"{stock.symbol.replace('.', '_')}.json"
            try:
                with open(stock_cache, "r", encoding="utf-8") as f:
                    cached_data = json.load(f)

                memory_base = stock.base_score
                memory_potential = stock.potential_score
                cached_base = cached_data.get('base_score')
                cached_potential = cached_data.get('potential_score')

                # Check if in-memory score matches cached score
                if memory_base is not None and cached_base is None:
                    console.print(f"  [red]✗[/red] WARNING: {stock.symbol} has base_score in memory ({memory_base:.2f}) but not in cache!")
                    logger.warning(f"Cache verification failed for {stock.symbol}: base_score not persisted")
                    cache_verification_passed = False
                elif memory_potential is not None and cached_potential is None:
                    console.print(f"  [red]✗[/red] WARNING: {stock.symbol} has potential_score in memory ({memory_potential:.2f}) but not in cache!")
                    logger.warning(f"Cache verification failed for {stock.symbol}: potential_score not persisted")
                    cache_verification_passed = False
                else:
                    console.print(f"  [green]✓[/green] {stock.symbol} cache verified")
            except Exception as e:
                console.print(f"  [yellow]⚠[/yellow] Could not verify cache for {stock.symbol}: {e}")
                logger.warning(f"Cache verification error for {stock.symbol}: {e}")

        if not cache_verification_passed:
            console.print("[yellow]⚠ Cache verification found issues - scores may not be persisted correctly[/yellow]")

    # ===== שלב 15 (best-effort, לא חוסם): יצירת דוחות Snapshot לכל מניה =====
    # מחוץ ל-Progress/steps 1-14 בכוונה: הצעדים הקודמים מפילים RuntimeError
    # ומבטלים את כל הריצה בכשל; שלב זה חייב להיות non-fatal גם כשלם, לא רק
    # לכל מניה בנפרד — כשל HTML לא יפיל בנייה שכבר עלתה ~300-600K credits.
    try:
        snapshot_dir = output_dir / "snapshot"
        symbols = [s.symbol for s in builder.all_stocks]
        console.print(f"\n[cyan]יצירת snapshots עבור {len(symbols)} מניות...[/cyan]")
        generate_stock_snapshots(symbols, cache_dir, snapshot_dir)
    except Exception as e:
        logger.error(f"Snapshot generation step failed entirely: {e}")
        console.print("[yellow]⚠ שלב יצירת snapshots נכשל, ממשיך לפריסה[/yellow]")

    console.print("[green]✓[/green] בניית קרן הושלמה בהצלחה!")
    console.print(f"[yellow]מסמכים נשמרו ב:[/yellow] {output_dir}")

    # ===== Deploy to Google Drive (if configured) =====
    deploy_fund_docs(output_dir)


def main():
    """פונקציה ראשית"""
    # פרסור ארגומנטים (צריך להיות לפני הגדרת logging)
    args = parse_arguments()

    # Configure logging based on debug flag
    log_level = logging.DEBUG if args.debug else logging.INFO
    logging.basicConfig(
        level=log_level,
        format='%(levelname)s - %(name)s - %(message)s',
        handlers=[
            logging.StreamHandler(sys.stderr)
        ]
    )

    # הדפסת כותרת
    console.print()
    console.print(Panel.fit(
        "[bold magenta]מערכת בניית קרן צמיחה 10[/bold magenta]\n"
        "[dim]Growth Fund Builder v1.0[/dim]",
        border_style="magenta"
    ))
    console.print()

    # עדכון הגדרות לפי ארגומנטים
    if args.debug:
        settings.DEBUG_MODE = True
        logger.info("Debug mode enabled")

    use_cache = settings.USE_CACHE and not args.no_cache

    # בדיקת תקינות הגדרות
    # --deploy-only לא ניגש ל-API כלל, ולכן לא דורש מפתחות תקינים
    if not args.deploy_only and not validate_settings():
        sys.exit(1)

    # חישוב רבעון ושנה
    quarter_arg = args.quarter or settings.FUND_QUARTER
    year_arg = args.year or settings.FUND_YEAR

    try:
        quarter, year = get_quarter_and_year(quarter_arg, year_arg)
    except ValueError as e:
        console.print(f"[red]שגיאה:[/red] {e}")
        sys.exit(1)

    # פריסה בלבד: מעלה מסמכים קיימים ל-Google Drive ללא בנייה מחדש
    if args.deploy_only:
        output_dir = get_fund_output_dir(settings.OUTPUT_DIR, args.index, quarter, year)
        console.print("[bold]פרמטרים:[/bold]")
        console.print("  מצב: [cyan]פריסה בלבד (deploy-only)[/cyan]")
        console.print(f"  מדד: [cyan]{args.index}[/cyan]")
        console.print(f"  רבעון: [cyan]{quarter}[/cyan]")
        console.print(f"  שנה: [cyan]{year}[/cyan]")
        console.print(f"  תיקיית מקור: [cyan]{output_dir}[/cyan]")
        console.print()

        if not output_dir.exists():
            console.print(
                f"[red]שגיאה:[/red] תיקיית המסמכים לא נמצאה: {output_dir}\n"
                "[dim]הרץ בנייה או עדכון תחילה, או ציין --quarter/--year אחרים.[/dim]"
            )
            sys.exit(1)

        sys.exit(0 if deploy_fund_docs(output_dir) else 1)

    # הצגת פרמטרים
    mode = "עדכון רבעוני (LTM)" if args.update else "בנייה מלאה"
    console.print("[bold]פרמטרים:[/bold]")
    console.print(f"  מצב: [cyan]{mode}[/cyan]")
    console.print(f"  מדד: [cyan]{args.index}[/cyan]")
    console.print(f"  רבעון: [cyan]{quarter}[/cyan]")
    console.print(f"  שנה: [cyan]{year}[/cyan]")
    if not args.update:
        console.print(f"  שימוש ב-cache: [cyan]{'כן' if use_cache else 'לא'}[/cyan]")
    console.print(f"  נתונים פיננסיים: [cyan]{settings.FINANCIAL_DATA_SOURCE}[/cyan]")
    console.print(f"  נתוני מחירים: [cyan]{settings.PRICING_DATA_SOURCE}[/cyan]")
    if args.dry_run:
        console.print(f"  [yellow]מצב תצוגה מקדימה (dry-run)[/yellow]")
    console.print()

    try:
        if args.update:
            # עדכון רבעוני
            _run_quarterly_update(args.index, quarter, year, args)
        else:
            # בנייה מלאה
            build_fund(args.index, quarter, year, use_cache)
    except KeyboardInterrupt:
        console.print("\n[yellow]התהליך בוטל על ידי המשתמש[/yellow]")
        sys.exit(0)
    except Exception as e:
        console.print(f"\n[red]שגיאה:[/red] {e}")
        if settings.DEBUG_MODE:
            console.print_exception()
        sys.exit(1)


def _run_quarterly_update(index_name: str, quarter: str, year: int, args):
    """
    מריץ תהליך עדכון רבעוני

    Args:
        index_name: שם המדד
        quarter: רבעון
        year: שנה
        args: ארגומנטים משורת הפקודה
    """
    from fund_builder.updater import QuarterlyUpdater
    from data_sources.router import DataSourceRouter

    router = DataSourceRouter()
    financial_source = router.get_financial_source(index_name)
    pricing_source = router.get_pricing_source(index_name)

    # Login to data sources
    try:
        financial_source.login()
    except Exception as e:
        console.print(f"[red]שגיאה בחיבור למקור נתונים פיננסיים: {e}[/red]")
        sys.exit(1)

    try:
        pricing_source.login()
    except Exception:
        pass  # yfinance doesn't need login

    updater = QuarterlyUpdater(index_name, quarter, year)
    fund, comparison = updater.run_update(
        financial_source=financial_source,
        pricing_source=pricing_source,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
