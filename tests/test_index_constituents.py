"""
בדיקות להורדת הרכב מדד עדכני מ-TASE Data Hub (דרך marketcore)

No network: the Data Hub client is a fake. These pin the rule Ran set: the fund is
built from the current index list every run, and any problem stops the build instead
of falling back to an old saved list.
"""

import json
import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

pytest.importorskip(
    "marketcore.sources.tase_datahub", reason="pip install -r requirements-marketcore.txt"
)

from marketcore.sources.tase_datahub import (  # noqa: E402
    IndexComponent,
    IndexComposition,
    TaseDataHubAuthError,
    TaseDataHubError,
)

from data_sources import index_constituents as ic  # noqa: E402
from data_sources.exceptions import (  # noqa: E402
    DataSourceAuthenticationError,
    DataSourceDataQualityError,
    DataSourceError,
)
from data_sources.twelvedata_api import TwelveDataSource  # noqa: E402


def _composition(n=125, trade_date="2026-12-16T00:00:00", symbol=lambda i: f"S{i}"):
    return IndexComposition(
        index_id="137",
        index_name="TA-125",
        requested_for=date(2026, 12, 17),
        trade_date=trade_date,
        components=[
            IndexComponent(security_id=str(1000 + i), symbol=symbol(i), name=f"Co {i}", weight=0.8)
            for i in range(n)
        ],
    )


class FakeClient:
    def __init__(self, result):
        self.result = result
        self.asked = []

    def index_components(self, name):
        self.asked.append(name)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


TODAY = date(2026, 12, 17)


def test_returns_current_members_in_fund_format():
    client = FakeClient(_composition())
    members = ic.fetch_tase_constituents("TASE125", client=client, today=TODAY)
    assert client.asked == ["TA-125"]
    assert len(members) == 125
    first = members[0]
    assert first["symbol"] == "S0"
    assert first["name"] == "Co 0"
    assert first["sector"] == "" and first["sub_sector"] == ""
    assert first["source"] == "tase_datahub"
    assert first["index_id"] == "137"


def test_ta35_uses_its_own_name():
    client = FakeClient(_composition(n=35))
    ic.fetch_tase_constituents("TASE35", client=client, today=TODAY)
    assert client.asked == ["TA-35"]


def test_refused_key_is_an_authentication_error():
    client = FakeClient(TaseDataHubAuthError("TASE Data Hub refused the key (HTTP 403)"))
    with pytest.raises(DataSourceAuthenticationError, match="403"):
        ic.fetch_tase_constituents("TASE125", client=client, today=TODAY)


def test_any_hub_failure_raises():
    client = FakeClient(TaseDataHubError("HTTP 500"))
    with pytest.raises(ic.IndexConstituentsError, match="TA-125"):
        ic.fetch_tase_constituents("TASE125", client=client, today=TODAY)


@pytest.mark.parametrize("count", [0, 40, 300])
def test_wrong_member_count_stops(count):
    client = FakeClient(_composition(n=count))
    with pytest.raises(DataSourceDataQualityError, match="expected 110-140"):
        ic.fetch_tase_constituents("TASE125", client=client, today=TODAY)


def test_members_without_symbol_stop():
    client = FakeClient(_composition(symbol=lambda i: None if i == 3 else f"S{i}"))
    with pytest.raises(DataSourceDataQualityError, match="no symbol"):
        ic.fetch_tase_constituents("TASE125", client=client, today=TODAY)


def test_members_with_hebrew_symbols_stop():
    """A Hebrew symbol means the hub answered in Hebrew; no price source knows it."""
    client = FakeClient(_composition(symbol=lambda i: "לאומי" if i == 5 else f"S{i}"))
    with pytest.raises(DataSourceDataQualityError, match="English ticker"):
        ic.fetch_tase_constituents("TASE125", client=client, today=TODAY)


def test_each_member_carries_twelvedata_and_yahoo_tickers():
    members = ic.fetch_tase_constituents(
        "TASE125", client=FakeClient(_composition()), today=TODAY
    )
    assert members[0]["twelvedata_symbol"] == "S0"
    assert members[0]["twelvedata_exchange"] == "TASE"
    assert members[0]["yahoo_symbol"] == "S0.TA"


def test_old_list_stops():
    client = FakeClient(_composition(trade_date="2026-10-01"))
    with pytest.raises(DataSourceDataQualityError, match="days old"):
        ic.fetch_tase_constituents("TASE125", client=client, today=TODAY)


def test_twelvedata_source_never_reads_an_old_saved_list(tmp_path, monkeypatch):
    """The old code returned any saved TASE125_*.json; now it must download."""
    saved = tmp_path / "index_constituents"
    saved.mkdir()
    (saved / "TASE125_Q4_2025.json").write_text(
        json.dumps([{"symbol": "OLD", "name": "Old", "sector": "", "sub_sector": ""}])
    )
    monkeypatch.setattr(ic.settings, "CACHE_DIR", tmp_path)
    source = TwelveDataSource.__new__(TwelveDataSource)
    with patch.object(ic, "_client", return_value=FakeClient(TaseDataHubError("down"))):
        with pytest.raises(DataSourceError):
            source.get_index_constituents("TASE125")
    with patch.object(ic, "_client", return_value=FakeClient(_composition())):
        members = source.get_index_constituents("TASE125")
    assert "OLD" not in {m["symbol"] for m in members}
    assert len(members) == 125


def test_status_file_records_ok_and_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(ic.settings, "BASE_DIR", tmp_path)
    ic.write_status("TASE125", True, "125 members")
    ic.write_status("SP500", True, "500 members")
    ic.write_status("TASE125", False, "HTTP 403")
    lines = (tmp_path / "logs" / "index_constituents_status.txt").read_text().splitlines()
    assert len(lines) == 2
    assert lines[1].startswith("TASE125 ") and "FAILED HTTP 403" in lines[1]
    assert lines[0].startswith("SP500 ") and " OK " in lines[0]


def test_build_stops_with_exit_2_even_when_a_saved_list_exists(tmp_path, monkeypatch):
    """build_fund step 1: a failed download stops the build; the saved quarter file
    (which use_cache used to read) is ignored for TASE indexes."""
    import build_fund

    class FakeSource:
        def login(self):
            return True

        def get_index_constituents(self, index_name):  # must not be used for TASE
            raise AssertionError("TASE list must come from TASE Data Hub")

    class FakeRouter:
        def __init__(self):
            self.source = FakeSource()

        def get_financial_source(self, index_name):
            return self.source

        def get_pricing_source(self, index_name):
            return self.source

    monkeypatch.setattr(ic.settings, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(ic.settings, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(ic.settings, "BASE_DIR", tmp_path)
    saved = tmp_path / "cache" / "index_constituents"
    saved.mkdir(parents=True)
    (saved / "TASE125_Q4_2026.json").write_text('[{"symbol": "OLD", "name": "Old"}]')

    def failing_fetch(index_name):
        raise ic.IndexConstituentsError("TASE Data Hub returned HTTP 500")

    with (
        patch("data_sources.router.DataSourceRouter", FakeRouter),
        patch.object(ic, "fetch_tase_constituents", failing_fetch),
    ):
        with pytest.raises(SystemExit) as info:
            build_fund.build_fund("TASE125", "Q4", 2026, use_cache=True)
    assert info.value.code == 2
    status = (tmp_path / "logs" / "index_constituents_status.txt").read_text()
    assert "TASE125" in status and "FAILED" in status
