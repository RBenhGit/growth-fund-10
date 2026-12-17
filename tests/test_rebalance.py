# -*- coding: utf-8 -*-
"""
בדיקות למודול איזון התיק

כל הבדיקות מזריקות מחירים ידנית - אין גישה לרשת.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from models.portfolio import ACTION_BUY, ACTION_HOLD, ACTION_SELL, Holding, PricedSymbol
from rebalance.distributor import build_sleeve_result, load_target_fund
from rebalance.portfolio_csv import load_portfolio_csv
from rebalance.routing import bare_ticker, canonical_symbol, resolve_index

BUFFER = 0.02

SYMBOL_MAP = {
    "NVDA": "SP500",
    "ANET": "SP500",
    "AAPL": "SP500",
    "TASE": "TASE125",
    "NICE": "TASE125",
}


def _targets(*pairs):
    """בונה רשימת פוזיציות יעד מזוגות (symbol, weight)"""
    return [
        {"symbol": s, "name": s.split(".")[0], "weight": w, "type": "בסיס",
         "score": 0.0, "price": 0.0, "shares": 0}
        for s, w in pairs
    ]


def _prices(index_name, **kwargs):
    return {
        sym: PricedSymbol(symbol=sym, index_name=index_name, price=price,
                          name=sym.split(".")[0], ok=price > 0)
        for sym, price in kwargs.items()
    }


# ------------------------------------------------------------------ routing

def test_resolve_index_explicit_suffix():
    assert resolve_index("NVDA.US", {}) == "SP500"
    assert resolve_index("ESLT.TA", {}) == "TASE125"


def test_resolve_index_from_historical_map():
    assert resolve_index("AAPL", SYMBOL_MAP) == "SP500"
    assert resolve_index("NICE", SYMBOL_MAP) == "TASE125"


def test_resolve_index_unknown_symbol_errors():
    with pytest.raises(ValueError, match="אינו מופיע"):
        resolve_index("ZZZZ", SYMBOL_MAP)


def test_resolve_index_numeric_ibi_id_errors():
    with pytest.raises(ValueError, match="מזהה מספרי"):
        resolve_index("1081124", SYMBOL_MAP)


def test_resolve_index_restrict_to_fallback():
    assert resolve_index("ZZZZ", SYMBOL_MAP, restrict_to="SP500") == "SP500"


def test_bare_and_canonical_roundtrip():
    assert bare_ticker("NVDA.US") == "NVDA"
    assert canonical_symbol("NVDA", "SP500") == "NVDA.US"
    assert canonical_symbol("TASE", "TASE125") == "TASE.TA"


# ------------------------------------------------------------------ csv

def _write(tmp_path, text):
    p = tmp_path / "portfolio.csv"
    p.write_text(text, encoding="utf-8")
    return p


def test_csv_basic_parse(tmp_path):
    csv_file = _write(tmp_path, "symbol,quantity\nNVDA.US,11\nTASE.TA,33\nCASH.US,8000\n")
    result = load_portfolio_csv(csv_file, SYMBOL_MAP)

    assert [h.symbol for h in result.holdings_for("SP500")] == ["NVDA.US"]
    assert result.holdings_for("SP500")[0].quantity == 11
    assert [h.symbol for h in result.holdings_for("TASE125")] == ["TASE.TA"]
    assert result.cash_for("SP500") == 8000.0
    assert result.cash_for("TASE125") == 0.0


def test_csv_duplicate_symbols_are_summed(tmp_path):
    csv_file = _write(tmp_path, "symbol,quantity\nNVDA.US,10\nNVDA.US,5\n")
    result = load_portfolio_csv(csv_file, SYMBOL_MAP)

    holdings = result.holdings_for("SP500")
    assert len(holdings) == 1
    assert holdings[0].quantity == 15
    assert any("סוכמו" in w for w in result.warnings)


def test_csv_cash_flag_and_row_add_together(tmp_path):
    csv_file = _write(tmp_path, "symbol,quantity\nCASH.US,1000\n")
    result = load_portfolio_csv(csv_file, SYMBOL_MAP, cash_overrides={"SP500": 500.0})
    assert result.cash_for("SP500") == 1500.0


def test_csv_bare_cash_errors_without_index(tmp_path):
    csv_file = _write(tmp_path, "symbol,quantity\nCASH,1000\n")
    with pytest.raises(ValueError, match="ללא סיומת"):
        load_portfolio_csv(csv_file, SYMBOL_MAP)


def test_csv_bare_cash_ok_with_restrict(tmp_path):
    csv_file = _write(tmp_path, "symbol,quantity\nCASH,1000\n")
    result = load_portfolio_csv(csv_file, SYMBOL_MAP, restrict_to="SP500")
    assert result.cash_for("SP500") == 1000.0


def test_csv_bad_header_errors(tmp_path):
    csv_file = _write(tmp_path, "ticker_name,amount\nNVDA.US,11\n")
    with pytest.raises(ValueError, match="כותרת CSV חסרה"):
        load_portfolio_csv(csv_file, SYMBOL_MAP)


def test_csv_non_numeric_quantity_errors(tmp_path):
    csv_file = _write(tmp_path, "symbol,quantity\nNVDA.US,abc\n")
    with pytest.raises(ValueError, match="לא מספרית"):
        load_portfolio_csv(csv_file, SYMBOL_MAP)


def test_csv_fractional_quantity_errors(tmp_path):
    csv_file = _write(tmp_path, "symbol,quantity\nNVDA.US,10.5\n")
    with pytest.raises(ValueError, match="שברית"):
        load_portfolio_csv(csv_file, SYMBOL_MAP)


def test_csv_negative_quantity_errors(tmp_path):
    csv_file = _write(tmp_path, "symbol,quantity\nNVDA.US,-5\n")
    with pytest.raises(ValueError, match="שלילית"):
        load_portfolio_csv(csv_file, SYMBOL_MAP)


def test_csv_missing_file_errors(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_portfolio_csv(tmp_path / "nope.csv", SYMBOL_MAP)


def test_csv_blank_lines_and_whitespace_tolerated(tmp_path):
    csv_file = _write(tmp_path, "symbol,quantity\n\n  nvda.us , 11 \n\n")
    result = load_portfolio_csv(csv_file, SYMBOL_MAP)
    assert result.holdings_for("SP500")[0].symbol == "NVDA.US"
    assert result.holdings_for("SP500")[0].quantity == 11


# ------------------------------------------------------------------ IBI export

IBI_HEADER = (
    "שם נייר,סימול,כמות נוכחית,שער,שווי בשקל,אחוז מהתיק,שינוי בעלות,"
    "שינוי בעלות ב%,שינוי בעלות במטבע מקור ב%,עלות,% שינוי,רווח/הפסד יומי,"
    "קרן צמודה למדד,מטבע מקור,פוטנציאל תשואה,מטבע,שינוי בעלות במטבע מקור,"
    "מחיר ממוצע,מחיר ממוצע במטבע מקור,מספר נייר"
)
IBI_US = "Nvidia Corp,NVDA,105,217.55,67797.28,7.03,2207.17,3.37,5.45,65590.11,0.00%,0,,,,דולר ארהב 001,1179.82,624.67,206.31,119636"
IBI_TA = "אלביט מערכות,אלבמע,7,210970,14755.3,1.53,-747.98,-4.82,0,15503.28,-0.1%,-28,,,,שקל חדש 000,0,221475.42,2214.75,1081124"
IBI_UNKNOWN = "בית עסקי,ביתע,28,26510,7422.8,0.77,685.37,10.17,0,6737.43,1.18%,86.8,,,,שקל חדש 000,0,24062.25,240.62,999999"


def _ibi(tmp_path, *rows):
    p = tmp_path / "ibi.csv"
    p.write_text("\n".join([IBI_HEADER, *rows]) + "\n", encoding="utf-8")
    return p


def test_ibi_format_is_detected(tmp_path):
    from rebalance.ibi_csv import detect_ibi_format
    assert detect_ibi_format(_ibi(tmp_path, IBI_US)) is True

    plain = tmp_path / "plain.csv"
    plain.write_text("symbol,quantity\nNVDA.US,11\n", encoding="utf-8")
    assert detect_ibi_format(plain) is False


class _Ticker:
    def __init__(self, symbol):
        self.ticker = f"{symbol}.TA"


class FakeLookup:
    """Stands in for marketcore's live TaseTickerLookup (no network, no key)."""

    def __init__(self, mapping=None, error=None):
        self.mapping = {"1081124": "ESLT"} if mapping is None else mapping
        self.error = error
        self.calls = []

    def resolve(self, ids):
        from marketcore.sources.tase_datahub import TaseTickerError

        ids = list(ids)
        self.calls.append(ids)
        if self.error:
            raise self.error
        missing = [i for i in ids if i not in self.mapping]
        if missing:
            raise TaseTickerError(f"cannot convert {', '.join(missing)}", missing)
        return {i: _Ticker(self.mapping[i]) for i in ids}


@pytest.fixture
def fake_lookup(monkeypatch):
    lookup = FakeLookup()
    monkeypatch.setattr("rebalance.ibi_csv.default_lookup", lambda: lookup)
    return lookup


def test_ibi_routes_us_and_tase_by_currency_column(tmp_path, fake_lookup):
    from rebalance.ibi_csv import parse_ibi_csv
    holdings, warnings, unresolved = parse_ibi_csv(_ibi(tmp_path, IBI_US, IBI_TA))

    assert [(h.symbol, h.quantity) for h in holdings["SP500"]] == [("NVDA.US", 105)]
    assert [(h.symbol, h.quantity) for h in holdings["TASE125"]] == [("ESLT.TA", 7)]
    assert unresolved == []
    assert fake_lookup.calls == [["1081124"]]  # one lookup for all TASE rows


def test_ibi_unknown_tase_id_is_reported_not_dropped(tmp_path, fake_lookup):
    """מזהה שלא הומר חייב להיות מדווח: אחזקה חסרה מקטינה את התקציב בשקט"""
    from rebalance.ibi_csv import parse_ibi_csv
    holdings, warnings, unresolved = parse_ibi_csv(_ibi(tmp_path, IBI_TA, IBI_UNKNOWN))

    assert [h.symbol for h in holdings["TASE125"]] == ["ESLT.TA"]
    assert len(unresolved) == 1
    assert "999999" in unresolved[0]
    assert any("999999" in w for w in warnings)


def test_ibi_hub_failure_blocks_every_tase_row(tmp_path):
    """Data Hub לא זמין: אף נייר ת"א לא מתומחר בניחוש, והסיבה מדווחת"""
    from marketcore.sources.tase_datahub import TaseDataHubError
    from rebalance.ibi_csv import parse_ibi_csv

    lookup = FakeLookup(error=TaseDataHubError("HTTP 503: maintenance"))
    holdings, warnings, unresolved = parse_ibi_csv(
        _ibi(tmp_path, IBI_US, IBI_TA, IBI_UNKNOWN), lookup=lookup
    )
    assert holdings["TASE125"] == []
    assert [h.symbol for h in holdings["SP500"]] == ["NVDA.US"]
    assert len(unresolved) == 2
    assert any("HTTP 503" in w for w in warnings)


def test_ibi_ids_once_wrong_in_the_old_table_come_from_the_hub(tmp_path):
    """
    The hand-made table had 5 of 9 tickers wrong (checked against TASE on
    2026-12-17). The parser now takes whatever the hub says for each number.
    """
    from rebalance.ibi_csv import parse_ibi_csv

    hub = {"161018": "ONE", "175018": "IBI", "585018": "HARL",
           "1081843": "MTAV", "1159029": "TASE"}
    rows = [IBI_TA.replace("1081124", sid) for sid in hub]
    holdings, _, unresolved = parse_ibi_csv(
        _ibi(tmp_path, *rows), lookup=FakeLookup(hub)
    )
    assert unresolved == []
    assert [h.symbol for h in holdings["TASE125"]] == [
        "ONE.TA", "IBI.TA", "HARL.TA", "MTAV.TA", "TASE.TA"
    ]


def test_no_hand_made_ticker_table_is_left():
    from pathlib import Path
    import rebalance

    assert not (Path(rebalance.__file__).parent / "tase_ids.json").exists()


def test_ibi_routed_through_load_portfolio_csv(tmp_path, fake_lookup):
    """הזיהוי האוטומטי חייב לעבוד גם דרך נקודת הכניסה הרגילה"""
    result = load_portfolio_csv(_ibi(tmp_path, IBI_US, IBI_TA), SYMBOL_MAP,
                                cash_overrides={"SP500": 5000.0, "TASE125": 2000000.0})
    assert [h.symbol for h in result.holdings_for("SP500")] == ["NVDA.US"]
    assert [h.symbol for h in result.holdings_for("TASE125")] == ["ESLT.TA"]
    assert result.cash_for("SP500") == 5000.0
    assert result.cash_for("TASE125") == 2000000.0


def test_ibi_value_column_is_not_used_for_budget(tmp_path):
    """
    עמודת 'שווי בשקל' מכילה גם ניירות ארה"ב מומרים לשקל (2.9680 בקובץ שנבדק).
    התקציב חייב להיחשב מ-כמות × שער במטבע המקורי, אחרת מטבעות מתערבבים.
    """
    from rebalance.ibi_csv import parse_ibi_csv
    holdings, _, _ = parse_ibi_csv(_ibi(tmp_path, IBI_US))
    h = holdings["SP500"][0]
    prices = _prices("SP500", **{"NVDA.US": 217.55})

    r = build_sleeve_result("SP500", [h], 0.0, _targets(("NVDA.US", 1.0)),
                            prices, BUFFER)
    # 105 × 217.55 = 22,842.75 USD — ולא 67,797.28 שהם שקלים
    assert r.holdings_value == pytest.approx(22842.75)


# ------------------------------------------------------------------ algorithm

def test_floor_never_overspends():
    targets = _targets(("A.US", 0.6), ("B.US", 0.4))
    prices = _prices("SP500", **{"A.US": 33.0, "B.US": 7.0})

    r = build_sleeve_result("SP500", [], 10000.0, targets, prices, BUFFER)

    assert r.allocated <= r.investable
    assert r.investable == pytest.approx(10000.0 * 0.98)
    assert r.residual >= 10000.0 * 0.02


def test_target_shares_use_floor():
    targets = _targets(("A.US", 1.0))
    prices = _prices("SP500", **{"A.US": 300.0})

    r = build_sleeve_result("SP500", [], 1000.0, targets, prices, BUFFER)

    # investable = 980 -> floor(980/300) = 3
    assert r.orders[0].target_shares == 3
    assert r.orders[0].action == ACTION_BUY


def test_holding_absent_from_target_is_fully_liquidated():
    targets = _targets(("A.US", 1.0))
    holdings = [Holding("LEGACY.US", 7, "SP500"), Holding("A.US", 1, "SP500")]
    prices = _prices("SP500", **{"A.US": 100.0, "LEGACY.US": 50.0})

    r = build_sleeve_result("SP500", holdings, 0.0, targets, prices, BUFFER)

    legacy = next(o for o in r.orders if o.symbol == "LEGACY.US")
    assert legacy.action == ACTION_SELL
    assert legacy.target_shares == 0
    assert legacy.delta_shares == -7
    assert legacy.target_weight == 0.0


def test_hold_when_already_at_target():
    targets = _targets(("A.US", 1.0))
    prices = _prices("SP500", **{"A.US": 100.0})
    # gross = 1000 -> investable 980 -> floor(980/100) = 9
    holdings = [Holding("A.US", 9, "SP500")]

    r = build_sleeve_result("SP500", holdings, 100.0, targets, prices, BUFFER)

    assert r.orders[0].target_shares == 9
    assert r.orders[0].action == ACTION_HOLD
    assert r.orders[0].delta_shares == 0


def test_cash_only_portfolio_is_all_buys():
    targets = _targets(("A.US", 0.5), ("B.US", 0.5))
    prices = _prices("SP500", **{"A.US": 10.0, "B.US": 20.0})

    r = build_sleeve_result("SP500", [], 5000.0, targets, prices, BUFFER)

    assert r.holdings_value == 0.0
    assert all(o.action == ACTION_BUY for o in r.orders)


def test_empty_sleeve_is_skipped():
    targets = _targets(("A.US", 1.0))
    r = build_sleeve_result("SP500", [], 0.0, targets, {}, BUFFER)

    assert r.skipped is True
    assert r.orders == []


def test_unpriced_symbol_aborts_sleeve():
    targets = _targets(("A.US", 0.5), ("B.US", 0.5))
    prices = _prices("SP500", **{"A.US": 10.0, "B.US": 0.0})

    r = build_sleeve_result("SP500", [], 1000.0, targets, prices, BUFFER)

    assert r.aborted is True
    assert r.unpriced == ["B.US"]
    assert r.orders == []


def test_allow_partial_renormalizes_weights():
    targets = _targets(("A.US", 0.5), ("B.US", 0.5))
    prices = _prices("SP500", **{"A.US": 10.0, "B.US": 0.0})

    r = build_sleeve_result("SP500", [], 1000.0, targets, prices, BUFFER,
                            allow_partial=True)

    assert r.aborted is False
    assert len(r.orders) == 1
    assert r.orders[0].target_weight == pytest.approx(1.0)
    assert r.orders[0].target_shares == 98  # floor(980 / 10)


def test_unaffordable_position_is_flagged():
    # מחיר גבוה משווי היעד -> 0 מניות, מסומן במפורש
    targets = _targets(("ESLT.TA", 1.0))
    prices = _prices("TASE125", **{"ESLT.TA": 211190.0})

    r = build_sleeve_result("TASE125", [], 100000.0, targets, prices, BUFFER)

    assert r.orders[0].target_shares == 0
    assert r.orders[0].unaffordable is True


def test_unallocated_weight_is_reported_in_aggregate():
    """שלוש שורות לא-ניתנות-לרכישה חייבות להצטבר לאזהרה אחת ברורה"""
    targets = _targets(("CHEAP.TA", 0.8), ("PRICEY.TA", 0.2))
    prices = _prices("TASE125", **{"CHEAP.TA": 100.0, "PRICEY.TA": 900000.0})

    r = build_sleeve_result("TASE125", [], 100000.0, targets, prices, BUFFER)

    assert any("20% ממשקל היעד לא הוקצה" in w for w in r.warnings)
    assert r.residual > r.gross_budget * 0.02


def test_tase_unit_is_agorot():
    targets = _targets(("TASE.TA", 1.0))
    prices = _prices("TASE125", **{"TASE.TA": 12490.0})

    r = build_sleeve_result("TASE125", [], 1000000.0, targets, prices, BUFFER)

    assert r.currency_unit == "ILA"
    assert r.is_tase is True


def test_reconciliation_buys_covered_by_sells_and_cash():
    targets = _targets(("A.US", 0.5), ("B.US", 0.5))
    holdings = [Holding("A.US", 100, "SP500"), Holding("LEGACY.US", 20, "SP500")]
    prices = _prices("SP500", **{"A.US": 10.0, "B.US": 20.0, "LEGACY.US": 15.0})

    r = build_sleeve_result("SP500", holdings, 500.0, targets, prices, BUFFER)

    assert r.buy_cost - r.sell_proceeds - r.free_cash <= 1e-6
    assert r.warnings == []


def test_weights_and_budget_consistency():
    targets = _targets(("A.US", 0.18), ("B.US", 0.16), ("C.US", 0.66))
    prices = _prices("SP500", **{"A.US": 50.0, "B.US": 25.0, "C.US": 75.0})

    r = build_sleeve_result("SP500", [], 100000.0, targets, prices, BUFFER)

    assert sum(o.target_weight for o in r.orders) == pytest.approx(1.0)
    assert r.gross_budget == 100000.0
    assert r.allocated + r.residual == pytest.approx(r.gross_budget)


# ------------------------------------------------------------------ real files

def test_real_fund_files_parse_with_ten_positions():
    """הרכבי הקרן האמיתיים בריפו חייבים לעבור את בדיקת 10 פוזיציות / סכום 1.0"""
    base = Path(__file__).parent.parent / "Fund_Docs"
    for index_name in ("SP500", "TASE125"):
        from rebalance.distributor import find_target_fund_file
        target_file = find_target_fund_file(base, index_name)
        positions = load_target_fund(target_file)
        assert len(positions) == 10
        assert sum(p["weight"] for p in positions) == pytest.approx(1.0)


def test_malformed_fund_file_rejected(tmp_path):
    bad = tmp_path / "Bad_Update.md"
    bad.write_text(
        "## הרכב קרן סופי\n\n"
        "| שם חברה | סימול | סוג | משקל | ציון | מחיר נוכחי | מספר מניות ליחידת קרן |\n"
        "|---|---|---|---|---|---|---|\n"
        "| A | A.US | בסיס | 18.0% | 80.0 | 100.00 | 1 |\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="פוזיציות"):
        load_target_fund(bad)
