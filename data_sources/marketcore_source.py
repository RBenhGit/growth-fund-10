"""
MarketcoreSource - נתונים פיננסיים דרך החבילה המשותפת marketcore (opt-in)

Fetches a stock's annual statements through marketcore, the shared market-data package
(https://github.com/RBenhGit/InvestiGraph, packages/marketcore), and maps them onto this
fund's FinancialData exactly the way TwelveDataSource does: same fields, same fallback for
operating income (operating income, else pretax income, else EBITDA), same balance-sheet
row, same fiscal dates for price alignment.

Opt-in only. The default chains in the router are unchanged; turn it on per market with
US_FINANCIAL_DATA_SOURCE=marketcore and/or TASE_FINANCIAL_DATA_SOURCE=marketcore, after
`pip install -r requirements-marketcore.txt`.

What stays with the fund's own TwelveDataSource, passed in by the router so both share
one per-minute credit counter:
- the per-minute credit limiter (each marketcore fetch is ~301 credits: three statements
  at ~100 each plus one price series),
- login (the /api_usage check), index constituents and quarterly (LTM) statements.

Financial data only: prices keep coming from the pricing source (yfinance by default).
"""

import logging
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple

from dateutil.relativedelta import relativedelta

from config import settings
from models import FinancialData, MarketData
from .base_data_source import BaseDataSource
from .exceptions import (
    DataSourceAuthenticationError,
    DataSourceConfigurationError,
    DataSourceError,
    DataSourceNotFoundError,
    DataSourceNotSupportedError,
)

logger = logging.getLogger(__name__)

# The marketcore source this wraps, and the price range it asks for alongside the
# statements (the price series is the one extra ~1-credit call per stock).
MARKETCORE_SOURCE_NAME = "twelvedata"
MARKETCORE_RANGE = "5y"

# Income-statement lines; the union of their fiscal dates is the statement's rows.
_INCOME_METRICS = ("revenue", "net_income", "operating_income", "pretax_income", "ebitda", "eps")
# Balance-sheet lines; the latest of their fiscal dates is the "latest sheet" row.
_BALANCE_METRICS = ("total_assets", "total_liabilities", "total_equity", "long_term_debt")

_INSTALL_HINT = "pip install -r requirements-marketcore.txt"


def _import_marketcore():
    """Import marketcore lazily, so the default sources never need it installed."""
    try:
        from marketcore.cache.store import TemplateCache
        from marketcore.sources.twelvedata.adapter import TwelveDataAdapter
        from marketcore.sources.base import MissingCredentials, SourceUnavailable, TickerNotFound
        from marketcore.template.models import Market, Money, Period
    except ImportError as e:
        raise DataSourceConfigurationError(
            f"marketcore is not installed ({e}). Run: {_INSTALL_HINT}"
        ) from e
    return {
        "TemplateCache": TemplateCache,
        "TwelveDataAdapter": TwelveDataAdapter,
        "MissingCredentials": MissingCredentials,
        "SourceUnavailable": SourceUnavailable,
        "TickerNotFound": TickerNotFound,
        "Market": Market,
        "Money": Money,
        "Period": Period,
    }


def to_marketcore_ticker(symbol: str) -> Tuple[str, str]:
    """
    המרת סימול הקרן לסימול marketcore

    LUMI.TA -> ("LUMI.TA", "TASE"); AAPL.US -> ("AAPL", "US"); AAPL -> ("AAPL", "US")
    """
    if symbol.endswith(".TA"):
        return symbol, "TASE"
    if symbol.endswith(".US"):
        return symbol[: -len(".US")], "US"
    return symbol, "US"


def _amount(value) -> float:
    """A point's value in plain units (Money is rescaled to ones; floats pass through)."""
    as_base_units = getattr(value, "as_base_units", None)
    return float(as_base_units()) if callable(as_base_units) else float(value)


def _by_date(fundamentals, metric_id: str) -> Dict[str, float]:
    series = fundamentals.series.get(metric_id)
    if series is None or not series.available:
        return {}
    return {p.date.isoformat(): _amount(p.value) for p in series.points}


def to_financial_data(symbol: str, fundamentals, years: int = 5) -> Tuple[FinancialData, List[str]]:
    """
    מיפוי CompanyFundamentals של marketcore ל-FinancialData של הקרן

    Mirrors TwelveDataSource._get_financials_with_dates field for field.

    Returns:
        (FinancialData, fiscal dates newest first, before the "completed fiscal year" extension)
    """
    revenue = _by_date(fundamentals, "revenue")
    net_income = _by_date(fundamentals, "net_income")
    operating_income = _by_date(fundamentals, "operating_income")
    pretax_income = _by_date(fundamentals, "pretax_income")
    ebitda = _by_date(fundamentals, "ebitda")

    income_dates = set()
    for metric_id in _INCOME_METRICS:
        income_dates.update(_by_date(fundamentals, metric_id))
    fiscal_dates = sorted(income_dates, reverse=True)[:years]

    revenues: Dict[int, float] = {}
    net_incomes: Dict[int, float] = {}
    operating_incomes: Dict[int, float] = {}
    for fiscal_date in fiscal_dates:
        year = int(fiscal_date[:4])
        revenues[year] = revenue.get(fiscal_date, 0.0)
        net_incomes[year] = net_income.get(fiscal_date, 0.0)
        # Operating income, else pretax income (banks/insurers), else EBITDA, else 0.
        for source in (operating_income, pretax_income, ebitda):
            if fiscal_date in source:
                operating_incomes[year] = source[fiscal_date]
                break
        else:
            operating_incomes[year] = 0.0

    operating_cash_flow = _by_date(fundamentals, "operating_cash_flow")
    operating_cash_flows = {
        int(d[:4]): operating_cash_flow[d]
        for d in sorted(operating_cash_flow, reverse=True)[:years]
    }

    # Debt and equity come from the latest balance sheet only, like TwelveDataSource:
    # long-term debt alone (not short + long), 0.0 when that row doesn't report it.
    balance_dates = set()
    for metric_id in _BALANCE_METRICS:
        balance_dates.update(_by_date(fundamentals, metric_id))
    total_debt = 0.0
    total_equity = 0.0
    if balance_dates:
        latest_sheet = max(balance_dates)
        total_debt = _by_date(fundamentals, "long_term_debt").get(latest_sheet, 0.0)
        total_equity = _by_date(fundamentals, "total_equity").get(latest_sheet, 0.0)

    financial_data = FinancialData(
        symbol=symbol,
        revenues=revenues,
        net_incomes=net_incomes,
        operating_incomes=operating_incomes,
        operating_cash_flows=operating_cash_flows,
        total_debt=total_debt,
        total_equity=total_equity,
    )
    return financial_data, fiscal_dates


def extend_fiscal_dates(symbol: str, fiscal_dates: List[str], today: Optional[datetime] = None) -> List[str]:
    """
    הוספת סוף שנת הכספים האחרונה שהסתיימה (גם אם הדוחות טרם פורסמו)

    Same rule as TwelveDataSource: if one year after the latest fiscal date is already in
    the past, put it first, so the pricing source fetches that year-end's price too.
    """
    if not fiscal_dates:
        return list(fiscal_dates)
    today = today or datetime.now()
    latest = datetime.strptime(fiscal_dates[0], "%Y-%m-%d")
    next_fy_end = latest + relativedelta(years=1)
    extended = list(fiscal_dates)
    next_str = next_fy_end.strftime("%Y-%m-%d")
    if next_fy_end < today and next_str not in extended:
        extended.insert(0, next_str)
        logger.info(
            f"{symbol}: Extended fiscal dates to include {next_str} "
            f"(FY{next_fy_end.year} ended but financials not yet available)"
        )
    return extended


class MarketcoreSource(BaseDataSource):
    """מקור נתונים פיננסיים דרך marketcore (opt-in)"""

    def __init__(self, twelvedata_source=None, adapter=None, cache=None):
        """
        Args:
            twelvedata_source: the fund's TwelveDataSource (shared limiter, login,
                constituents, quarterly). The router passes its cached instance.
            adapter: a marketcore DataSource (tests pass a fake; default: marketcore's
                Twelve Data adapter, given the fund's own TWELVEDATA_API_KEY).
            cache: a marketcore TemplateCache (default: cache/marketcore).
        """
        self._mc = _import_marketcore()
        self._twelvedata_source = twelvedata_source
        self._adapter = adapter
        self._cache = cache if cache is not None else self._mc["TemplateCache"](settings.CACHE_DIR / "marketcore")
        # Same attribute name as TwelveDataSource: build_fund reads it to align prices.
        self._last_fiscal_dates: Dict[str, List[str]] = {}

    # ----- shared pieces kept on the fund's own Twelve Data source -----

    @property
    def twelvedata_source(self):
        if self._twelvedata_source is None:
            from .twelvedata_api import TwelveDataSource

            self._twelvedata_source = TwelveDataSource()
        return self._twelvedata_source

    def _get_adapter(self):
        if self._adapter is None:
            try:
                self._adapter = self._mc["TwelveDataAdapter"](api_key=settings.TWELVEDATA_API_KEY or None)
            except self._mc["MissingCredentials"] as e:
                raise DataSourceAuthenticationError(f"marketcore: {e}") from e
        return self._adapter

    def login(self) -> bool:
        self._get_adapter()
        return self.twelvedata_source.login()

    def logout(self):
        pass

    def get_index_constituents(self, index_name: str) -> List[Dict]:
        return self.twelvedata_source.get_index_constituents(index_name)

    def get_quarterly_financials(self, symbol: str, num_quarters: int = 4) -> dict:
        """Quarterly (LTM) statements stay on the fund's TwelveDataSource for now."""
        return self.twelvedata_source.get_quarterly_financials(symbol, num_quarters)

    # ----- financial statements through marketcore -----

    def _fetch_fundamentals(self, symbol: str):
        ticker, market_name = to_marketcore_ticker(symbol)
        Market, Period = self._mc["Market"], self._mc["Period"]
        market = Market(market_name)
        today = date.today()

        cached = self._cache.get(ticker, MARKETCORE_SOURCE_NAME, Period.ANNUAL, MARKETCORE_RANGE, today)
        if cached is not None:
            logger.debug(f"{symbol}: marketcore cache hit ({today})")
            return cached

        adapter = self._get_adapter()
        limiter = self.twelvedata_source
        limiter._wait_for_rate_limit()
        try:
            fundamentals = adapter.fetch(ticker, market, Period.ANNUAL, MARKETCORE_RANGE)
        except self._mc["TickerNotFound"] as e:
            raise DataSourceNotFoundError(f"{symbol} not found in marketcore/{MARKETCORE_SOURCE_NAME}") from e
        except self._mc["SourceUnavailable"] as e:
            raise DataSourceError(f"marketcore/{MARKETCORE_SOURCE_NAME} failed for {symbol}: {e}") from e
        except self._mc["MissingCredentials"] as e:
            raise DataSourceAuthenticationError(f"marketcore: {e}") from e
        finally:
            # Count the stock even when the fetch failed: the credits were spent.
            limiter._notify_stock_complete()

        self._cache.put(ticker, MARKETCORE_SOURCE_NAME, Period.ANNUAL, MARKETCORE_RANGE, today, fundamentals)
        for limit in fundamentals.source_limits:
            logger.debug(f"{symbol}: marketcore source limit: {limit}")
        return fundamentals

    def get_stock_financials(self, symbol: str, years: int = 5) -> FinancialData:
        fundamentals = self._fetch_fundamentals(symbol)
        financial_data, fiscal_dates = to_financial_data(symbol, fundamentals, years)
        self._last_fiscal_dates[symbol] = extend_fiscal_dates(symbol, fiscal_dates)
        return financial_data

    def get_stock_market_data(self, symbol: str, fiscal_dates: Optional[List[str]] = None) -> MarketData:
        raise DataSourceNotSupportedError(
            "MarketcoreSource supplies financial statements only; "
            "prices come from the pricing source (yfinance by default)"
        )

    def get_stock_data(self, symbol: str, years: int = 5) -> Tuple[FinancialData, MarketData]:
        raise DataSourceNotSupportedError(
            "MarketcoreSource supplies financial statements only; "
            "use get_stock_financials() with a separate pricing source"
        )
