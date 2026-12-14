"""
בדיקות עבור MarketcoreSource (מקור נתונים פיננסיים דרך marketcore)

No network and no API credits: Twelve Data responses come from recorded fixtures
(tests/fixtures/twelvedata, AAPL and Bank Leumi), and the rate limiter is a fake.

The parity tests run the SAME recorded responses through the fund's own
TwelveDataSource and through marketcore + MarketcoreSource, and require identical
FinancialData and fiscal dates.
"""

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

pytest.importorskip("marketcore", reason="pip install -r requirements-marketcore.txt")

from marketcore.cache.store import TemplateCache  # noqa: E402
from marketcore.sources.base import TickerNotFound  # noqa: E402
from marketcore.sources.twelvedata.adapter import TwelveDataAdapter  # noqa: E402
from marketcore.template.models import Market, Period  # noqa: E402

from data_sources.exceptions import (  # noqa: E402
    DataSourceNotFoundError,
    DataSourceNotSupportedError,
)
from data_sources.marketcore_source import (  # noqa: E402
    MarketcoreSource,
    extend_fiscal_dates,
    to_financial_data,
    to_marketcore_ticker,
)
from data_sources.twelvedata_api import TwelveDataSource  # noqa: E402

_FIXTURES = Path(__file__).parent / "fixtures" / "twelvedata"


def _load(name: str) -> dict:
    return json.loads((_FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def _marketcore_fetch(name: str, ticker: str, market: Market):
    fixture = _load(name)
    responses = {
        "time_series": fixture["price"],
        "income_statement": fixture["income"],
        "cash_flow": fixture["cashflow"],
        "balance_sheet": fixture["balance_sheet"],
    }

    def fake_get(self, endpoint, **params):
        return responses[endpoint]

    with patch.object(TwelveDataAdapter, "_get", fake_get):
        return TwelveDataAdapter(api_key="test-key").fetch(ticker, market, Period.ANNUAL, "5y")


def _fund_twelvedata_financials(name: str, symbol: str, years: int = 5):
    """The fund's own TwelveDataSource on the same recorded responses (no __init__,
    so no /api_usage call)."""
    fixture = _load(name)
    responses = {
        "/income_statement": fixture["income"],
        "/balance_sheet": fixture["balance_sheet"],
        "/cash_flow": fixture["cashflow"],
    }
    source = TwelveDataSource.__new__(TwelveDataSource)
    with patch.object(TwelveDataSource, "_api_request", lambda self, endpoint, params: responses[endpoint]):
        return source._get_financials_with_dates(symbol, years)


class FakeLimiter:
    """Stands in for the fund's TwelveDataSource: limiter, login, constituents."""

    def __init__(self):
        self.waits = 0
        self.completed = 0

    def _wait_for_rate_limit(self):
        self.waits += 1

    def _notify_stock_complete(self):
        self.completed += 1

    def login(self):
        return True

    def get_index_constituents(self, index_name):
        return [{"symbol": "LUMI", "name": "Bank Leumi", "sector": "", "sub_sector": ""}]


class FakeAdapter:
    def __init__(self, fundamentals=None, error=None):
        self.fundamentals = fundamentals
        self.error = error
        self.calls = []

    def fetch(self, ticker, market, period, range):
        self.calls.append((ticker, market, period, range))
        if self.error:
            raise self.error
        return self.fundamentals


# ==================== parity with the fund's TwelveDataSource ====================


@pytest.mark.parametrize(
    "fixture, symbol, ticker, market",
    [
        ("aapl", "AAPL.US", "AAPL", Market.US),
        ("lumi_ta", "LUMI.TA", "LUMI.TA", Market.TASE),
    ],
)
def test_same_financial_data_as_the_funds_twelvedata_source(fixture, symbol, ticker, market):
    expected, expected_dates = _fund_twelvedata_financials(fixture, symbol)

    fundamentals = _marketcore_fetch(fixture, ticker, market)
    actual, actual_dates = to_financial_data(symbol, fundamentals, years=5)

    assert actual.model_dump() == expected.model_dump()
    # The fund's source extends its dates in place; marketcore's are extended separately.
    assert extend_fiscal_dates(symbol, actual_dates) == expected_dates


def test_a_bank_falls_back_to_pretax_income_like_the_fund():
    raw = _load("lumi_ta")["income"]["income_statement"]
    fundamentals = _marketcore_fetch("lumi_ta", "LUMI.TA", Market.TASE)
    financial, _ = to_financial_data("LUMI.TA", fundamentals, years=5)

    latest = raw[0]
    assert latest["operating_income"] is None
    assert financial.operating_incomes[int(latest["fiscal_date"][:4])] == float(latest["pretax_income"])


def test_only_the_requested_number_of_years_is_kept():
    fundamentals = _marketcore_fetch("aapl", "AAPL", Market.US)
    financial, dates = to_financial_data("AAPL.US", fundamentals, years=3)
    assert len(dates) == 3
    assert len(financial.revenues) == 3
    assert len(financial.operating_cash_flows) == 3


def test_debt_is_long_term_debt_from_the_latest_sheet_only():
    raw = _load("lumi_ta")["balance_sheet"]["balance_sheet"][0]
    fundamentals = _marketcore_fetch("lumi_ta", "LUMI.TA", Market.TASE)
    financial, _ = to_financial_data("LUMI.TA", fundamentals, years=5)
    assert financial.total_debt == float(raw["liabilities"]["non_current_liabilities"]["long_term_debt"])
    assert financial.total_equity == float(raw["shareholders_equity"]["total_shareholders_equity"])


# ==================== symbols and fiscal dates ====================


def test_symbols_map_to_marketcore_tickers():
    assert to_marketcore_ticker("LUMI.TA") == ("LUMI.TA", "TASE")
    assert to_marketcore_ticker("AAPL.US") == ("AAPL", "US")
    assert to_marketcore_ticker("AAPL") == ("AAPL", "US")


def test_a_completed_fiscal_year_is_added_before_its_statements_exist():
    from datetime import datetime

    dates = ["2024-12-31", "2023-12-31"]
    assert extend_fiscal_dates("X", dates, today=datetime(2026, 2, 1)) == ["2025-12-31", *dates]
    assert extend_fiscal_dates("X", dates, today=datetime(2025, 6, 1)) == dates
    assert extend_fiscal_dates("X", [], today=datetime(2026, 2, 1)) == []


# ==================== MarketcoreSource ====================


def _source(tmp_path, adapter, limiter=None):
    return MarketcoreSource(
        twelvedata_source=limiter or FakeLimiter(),
        adapter=adapter,
        cache=TemplateCache(tmp_path),
    )


def test_fetches_once_per_day_then_serves_the_cache(tmp_path):
    adapter = FakeAdapter(_marketcore_fetch("lumi_ta", "LUMI.TA", Market.TASE))
    limiter = FakeLimiter()
    source = _source(tmp_path, adapter, limiter)

    first = source.get_stock_financials("LUMI.TA")
    second = source.get_stock_financials("LUMI.TA")

    assert first.model_dump() == second.model_dump()
    assert adapter.calls == [("LUMI.TA", Market.TASE, Period.ANNUAL, "5y")]
    # Only the real fetch spends credits against the shared limiter.
    assert limiter.waits == 1
    assert limiter.completed == 1


def test_fiscal_dates_are_left_for_the_pricing_source(tmp_path):
    source = _source(tmp_path, FakeAdapter(_marketcore_fetch("aapl", "AAPL", Market.US)))
    source.get_stock_financials("AAPL.US")
    dates = source._last_fiscal_dates["AAPL.US"]
    assert dates[:5] == sorted(dates[:5], reverse=True)
    assert "2025-09-30" in dates


def test_unknown_ticker_becomes_the_funds_not_found_error(tmp_path):
    limiter = FakeLimiter()
    source = _source(tmp_path, FakeAdapter(error=TickerNotFound("NOPE")), limiter)
    with pytest.raises(DataSourceNotFoundError):
        source.get_stock_financials("NOPE.TA")
    # The failed call still counts against the per-minute limit.
    assert limiter.completed == 1


def test_prices_are_not_its_job(tmp_path):
    source = _source(tmp_path, FakeAdapter())
    with pytest.raises(DataSourceNotSupportedError):
        source.get_stock_market_data("AAPL.US")
    with pytest.raises(DataSourceNotSupportedError):
        source.get_stock_data("AAPL.US")


def test_login_and_constituents_go_through_the_funds_twelvedata_source(tmp_path):
    source = _source(tmp_path, FakeAdapter())
    assert source.login() is True
    assert source.get_index_constituents("TASE125")[0]["symbol"] == "LUMI"


# ==================== router ====================


class _FakeTwelveDataSource(FakeLimiter):
    pass


def test_router_opt_in_shares_the_twelvedata_instance(monkeypatch):
    from config import settings
    from data_sources import router as router_module

    monkeypatch.setattr(settings, "TASE_FINANCIAL_DATA_SOURCE", "marketcore")
    monkeypatch.setattr(router_module, "TwelveDataSource", _FakeTwelveDataSource)

    router = router_module.DataSourceRouter()
    financial = router.get_financial_source("TASE125")

    assert isinstance(financial, MarketcoreSource)
    assert financial.twelvedata_source is router._create_source("twelvedata")


def test_router_default_is_unchanged(monkeypatch):
    from config import settings
    from data_sources import router as router_module

    monkeypatch.setattr(settings, "TASE_FINANCIAL_DATA_SOURCE", "")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "test-key")
    monkeypatch.setattr(router_module, "TwelveDataSource", _FakeTwelveDataSource)

    financial = router_module.DataSourceRouter().get_financial_source("TASE125")
    assert isinstance(financial, _FakeTwelveDataSource)


def test_router_refuses_marketcore_for_prices(monkeypatch):
    from config import settings
    from data_sources import router as router_module

    monkeypatch.setattr(settings, "US_PRICING_DATA_SOURCE", "marketcore")
    with pytest.raises(ValueError, match="financial data only"):
        router_module.DataSourceRouter().get_pricing_source("SP500")
