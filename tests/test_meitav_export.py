# -*- coding: utf-8 -*-
"""
בדיקות לקריאת ייצוא מיטב ("טבלת ההחזקות שלי") - ללא רשת.

הנתונים כאן מומצאים (חשבון 000000, כמויות שרירותיות); רק מבנה הקובץ זהה לייצוא
האמיתי: עמודה A ריקה, כותרת בשורה 3, פרטי חשבון בשורה 5, כותרות עמודות בשורה 7.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from rebalance.meitav_export import detect_meitav_format, parse_meitav_export
from rebalance.core_market import TickerMatch, fetch_core_prices, search_us_ticker

HEADER = ["שווי נוכחי במטבע הנייר", "אחוז מהתיק", "כמות נוכחית", "שער אחרון", "מטבע", "שם נייר"]

ROWS = [
    # US stock
    [2262, "\u200e1.00%", 10, 226.2, "USD", "Arista Networks Inc, 00105155"],
    # US stock, price 0 in the export (value / quantity is the file price)
    [1013.88, "\u200e1.00%", 4, 0, "USD", "Welltower Inc, 60042587"],
    # US ETF by name
    [3322, "\u200e5.00%", 100, 33.22, "USD", "Schwab Us Large-Cap Growth Etf, 60603545"],
    # TASE share (price in agorot, value in shekels)
    [793.7, "\u200e0.40%", 10, 7937, 'ש"ח', "וואן טכנולוגיות, 161018"],
    # TASE ETF (not an index member)
    [1690, "\u200e0.80%", 100, 1690, 'ש"ח', "תכ.תאצמיחה, 1144575"],
    # TASE share no longer in the index lists, price 0
    [534, "\u200e0.20%", 2, 0, 'ש"ח', "חילן, 1084698"],
    # USD cash
    [3321, "\u200e1.50%", 1000, 332.1, 'ש"ח', 'דולר ארה"ב, 99028'],
]


def _xlsx(tmp_path, rows=ROWS):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append([])
    ws.append([])
    ws.append([None, "טבלת ההחזקות שלי"])
    ws.append([])
    ws.append([None, "מספר חשבון: 000000   |   שם לקוח: בדיקה   |   תאריך: 21/12/2026"])
    ws.append([])
    ws.append([None, *HEADER])
    for row in rows:
        ws.append([None, *row])
    path = tmp_path / "meitav.xlsx"
    wb.save(path)
    return path


def _text(tmp_path, rows=ROWS):
    lines = ["## Sheet: Data", "", "\tטבלת ההחזקות שלי",
             "\tמספר חשבון: 000000   |   שם לקוח: בדיקה   |   תאריך: 21/12/2026",
             "\t" + "\t".join(HEADER)]
    lines += ["\t" + "\t".join(str(c) for c in row) for row in rows]
    path = tmp_path / "meitav.xlsx.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class _Ticker:
    def __init__(self, symbol):
        self.ticker = f"{symbol}.TA"


class FakeLookup:
    def __init__(self, mapping=None, error=None):
        self.mapping = {"161018": "ONE"} if mapping is None else mapping
        self.error = error

    def resolve(self, ids):
        from marketcore.sources.tase_datahub import TaseTickerError

        ids = list(ids)
        if self.error:
            raise self.error
        missing = [i for i in ids if i not in self.mapping]
        if missing:
            raise TaseTickerError(f"cannot convert {', '.join(missing)}", missing)
        return {i: _Ticker(self.mapping[i]) for i in ids}


def fake_search(name):
    known = {"Arista Networks Inc": "ANET", "Welltower Inc": "WELL"}
    if name in known:
        return TickerMatch(symbol=known[name], instrument_type="Common Stock", name=name)
    return None


@pytest.fixture(params=["xlsx", "text"])
def export_file(request, tmp_path):
    return _xlsx(tmp_path) if request.param == "xlsx" else _text(tmp_path)


def test_detects_meitav_format(export_file, tmp_path):
    assert detect_meitav_format(export_file) is True
    plain = tmp_path / "plain.csv"
    plain.write_text("symbol,quantity\nNVDA.US,11\n", encoding="utf-8")
    assert detect_meitav_format(plain) is False


def test_parse_splits_stocks_funds_and_cash(export_file):
    result = parse_meitav_export(export_file, lookup=FakeLookup(), ticker_search=fake_search)

    assert result.account == "000000"
    assert result.report_date == "21/12/2026"
    assert [(h.symbol, h.quantity) for h in result.holdings["SP500"]] == [
        ("ANET.US", 10), ("WELL.US", 4)]
    assert [(h.symbol, h.quantity) for h in result.holdings["TASE125"]] == [("ONE.TA", 10)]

    # USD cash row: quantity is the dollar amount
    assert result.cash_usd == pytest.approx(1000)
    assert result.cash_ils == 0

    excluded = {e.security_id: e for e in result.excluded}
    assert set(excluded) == {"60603545", "1144575", "1084698"}
    assert result.unresolved == []


def test_file_prices_in_native_units(export_file):
    result = parse_meitav_export(export_file, lookup=FakeLookup(), ticker_search=fake_search)
    assert result.file_prices["ANET.US"] == pytest.approx(226.2)
    assert result.file_prices["WELL.US"] == pytest.approx(1013.88 / 4)   # price 0 -> value/qty
    assert result.file_prices["ONE.TA"] == pytest.approx(7937)           # agorot


def test_tase_non_share_with_stock_like_name_warns(export_file):
    result = parse_meitav_export(export_file, lookup=FakeLookup(), ticker_search=fake_search)
    joined = " ".join(result.warnings)
    assert "1084698" in joined          # חילן: not fund-like -> warning
    assert "1144575" not in joined      # תכ. ETF: excluded silently


def test_hub_failure_blocks_instead_of_excluding(tmp_path):
    from marketcore.sources.tase_datahub import TaseDataHubError

    path = _xlsx(tmp_path)
    result = parse_meitav_export(path, lookup=FakeLookup(error=TaseDataHubError("403")),
                                 ticker_search=fake_search)
    assert result.holdings["TASE125"] == []
    assert {e.security_id for e in result.excluded} == {"60603545"}   # only the US ETF
    assert len(result.unresolved) == 3
    assert any("Data Hub" in w for w in result.warnings)


def test_search_fund_type_is_excluded(tmp_path):
    rows = [[1000, "1%", 10, 100, "USD", "Some Growth Fund Shares, 60000001"]]
    path = _xlsx(tmp_path, rows)
    result = parse_meitav_export(
        path, lookup=FakeLookup(),
        ticker_search=lambda n: TickerMatch("SGFX", "ETF", n))
    assert result.holdings["SP500"] == []
    assert result.excluded[0].reason.startswith("קרן")


def test_unknown_us_name_blocks_and_override_fixes(tmp_path):
    rows = [[1000, "1%", 10, 100, "USD", "Mystery Corp, 60000002"]]
    path = _xlsx(tmp_path, rows)
    result = parse_meitav_export(path, lookup=FakeLookup(), ticker_search=lambda n: None)
    assert result.unresolved and "--ticker 60000002=" in result.unresolved[0]

    result = parse_meitav_export(path, lookup=FakeLookup(), ticker_search=lambda n: None,
                                 ticker_overrides={"60000002": "myst"})
    assert [(h.symbol, h.quantity) for h in result.holdings["SP500"]] == [("MYST.US", 10)]


class FakeAdapter:
    """Stands in for marketcore's TwelveDataAdapter (no network, no key)."""

    def __init__(self, quotes=None, search=None, error=None):
        self.quotes = quotes or {}
        self.search = search or {}
        self.error = error
        self.calls = []

    def _get(self, endpoint, **params):
        self.calls.append((endpoint, params))
        if self.error:
            raise self.error
        if endpoint == "quote":
            return self.quotes[params["symbol"]]
        if endpoint == "symbol_search":
            for key, rows in self.search.items():
                if key in params["symbol"]:
                    return {"data": rows}
            return {"data": []}
        raise AssertionError(endpoint)


def _us(symbol, name, kind="Common Stock", country="United States", currency="USD"):
    return {"symbol": symbol, "instrument_name": name, "instrument_type": kind,
            "country": country, "currency": currency}


def test_loader_routes_meitav_and_cash(tmp_path, monkeypatch):
    from rebalance.portfolio_csv import load_portfolio_csv

    monkeypatch.setattr("rebalance.meitav_export.default_lookup", lambda: FakeLookup())
    adapter = FakeAdapter(search={"Arista": [_us("ANET", "Arista Networks, Inc.")],
                                  "Welltower": [_us("WELL", "Welltower Inc.", kind="REIT")]})
    monkeypatch.setattr("rebalance.core_market.default_adapter", lambda: adapter)
    portfolio = load_portfolio_csv(_xlsx(tmp_path), {}, cash_overrides={"TASE125": 50000.0})
    assert portfolio.source_format == "meitav"
    assert [h.symbol for h in portfolio.holdings_for("SP500")] == ["ANET.US", "WELL.US"]
    assert portfolio.cash_for("SP500") == pytest.approx(1000)
    assert portfolio.cash_for("TASE125") == pytest.approx(50000.0)   # agorot from the flag
    assert portfolio.account == "000000"
    assert len(portfolio.excluded) == 3


def test_search_us_ticker_rules():
    rows = [
        _us("MRK", "Merck KGaA", country="Germany", currency="EUR"),
        _us("MRK.DE", "Merck & Co., Inc."),
        _us("MRKX", "Unrelated Holdings"),
        _us("MRK", "Merck & Co., Inc."),
    ]
    match = search_us_ticker("Merck & Co Inc", adapter=FakeAdapter(search={"Merck": rows}))
    assert match.symbol == "MRK" and not match.is_fund

    etf = search_us_ticker("Some Growth Etf Trust",
                           adapter=FakeAdapter(search={"Some": [_us("SGX", "Some Growth ETF", kind="ETF")]}))
    assert etf.is_fund

    assert search_us_ticker("Merck & Co Inc", adapter=FakeAdapter()) is None

    from marketcore.sources.base import SourceUnavailable
    assert search_us_ticker("Merck & Co Inc",
                            adapter=FakeAdapter(error=SourceUnavailable("down"))) is None


def test_core_prices_units_and_failures():
    from marketcore.sources.base import SourceUnavailable

    adapter = FakeAdapter(quotes={
        "ESLT": {"name": "Elbit", "close": "2725.0", "currency": "ILS"},   # shekels -> x100
        "NICE": {"name": "Nice", "close": "29590", "currency": "ILA"},     # agorot as is
        "ONE": {"name": "One", "close": "79.37", "currency": "USD"},       # wrong currency
    })
    tase = fetch_core_prices(["ESLT.TA", "NICE.TA", "ONE.TA"], "TASE125", adapter=adapter)
    assert tase["ESLT.TA"].price == pytest.approx(272500) and tase["ESLT.TA"].ok
    assert tase["NICE.TA"].price == pytest.approx(29590)
    assert not tase["ONE.TA"].ok
    assert ("quote", {"symbol": "ESLT", "mic_code": "XTAE"}) in adapter.calls

    us = fetch_core_prices(["NVDA.US"], "SP500",
                           adapter=FakeAdapter(quotes={"NVDA": {"close": "141.22", "currency": "USD"}}))
    assert us["NVDA.US"].price == pytest.approx(141.22)

    down = fetch_core_prices(["NVDA.US"], "SP500", adapter=FakeAdapter(error=SourceUnavailable("x")))
    assert not down["NVDA.US"].ok and down["NVDA.US"].price == 0


def test_no_local_price_path_left():
    """The rebalance CLI prices only through the core (no yfinance router, no file fallback)."""
    text = (Path(__file__).parent.parent / "rebalance_fund.py").read_text(encoding="utf-8")
    assert "fetch_core_prices" in text
    assert "DataSourceRouter" not in text
    assert "from rebalance.pricing" not in text


def test_meitav_end_to_end_budget(tmp_path):
    """Holdings from a Meitav export through the distributor: ETFs never get orders."""
    from models.portfolio import PricedSymbol
    from rebalance.distributor import build_sleeve_result

    result = parse_meitav_export(_xlsx(tmp_path), lookup=FakeLookup(), ticker_search=fake_search)
    targets = [{"symbol": "ANET.US", "name": "Arista", "weight": 0.6},
               {"symbol": "NVDA.US", "name": "NVIDIA", "weight": 0.4}]
    prices = {s: PricedSymbol(s, "SP500", p, s, True)
              for s, p in {"ANET.US": 226.2, "WELL.US": 253.47, "NVDA.US": 141.22}.items()}
    sleeve = build_sleeve_result("SP500", result.holdings["SP500"], result.cash_usd,
                                 targets, prices, buffer_pct=0.0)
    symbols = {o.symbol for o in sleeve.orders}
    assert symbols == {"ANET.US", "NVDA.US", "WELL.US"}            # no ETF row
    assert sleeve.gross_budget == pytest.approx(10 * 226.2 + 4 * 253.47 + 1000)
