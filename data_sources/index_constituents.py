"""Current TASE index members from the official TASE Data Hub, through marketcore.

Fund 10 must be built from the index as it stands today. This module downloads the
members on every run and fails loudly: any problem raises, and nothing here falls
back to an older saved list. A wrong list builds a wrong fund silently; a stopped
build is noticed.
"""

from __future__ import annotations

import logging
import re
from datetime import date
from typing import Dict, List, Optional

from config import settings
from data_sources.exceptions import (
    DataSourceAuthenticationError,
    DataSourceConfigurationError,
    DataSourceDataQualityError,
    DataSourceError,
)

logger = logging.getLogger(__name__)

# Fund index name -> name in the TASE Data Hub indices list (resolved to an id there,
# so no index number is hardcoded).
TASE_INDEX_NAMES = {
    "TASE125": "TA-125",
    "TASE35": "TA-35",
}

# A member count outside these bounds means the answer is not the index we asked for.
EXPECTED_MEMBERS = {
    "TASE125": (110, 140),
    "TASE35": (30, 40),
}

MAX_AGE_DAYS = 10

# The English TASE symbol that Twelve Data (with exchange=TASE) and Yahoo (SYMBOL.TA)
# both use. A Hebrew symbol means the hub answered in Hebrew: no price source knows it.
_ENGLISH_SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,11}$")


class IndexConstituentsError(DataSourceError):
    """The current index members could not be downloaded. The build must stop."""


def is_tase_index(index_name: str) -> bool:
    return index_name in TASE_INDEX_NAMES


def _client():
    try:
        from marketcore.sources.tase_datahub import TaseDataHubClient
    except ImportError as exc:
        raise DataSourceConfigurationError(
            "marketcore is not installed, so the TASE index members cannot be "
            "downloaded. Run: pip install -r requirements-marketcore.txt"
        ) from exc
    return TaseDataHubClient(api_key=settings.TASE_DATAHUB_API_KEY or None)


def fetch_tase_constituents(
    index_name: str, client=None, today: Optional[date] = None
) -> List[Dict]:
    """Download the current members of a TASE index. Raises on any problem."""
    if index_name not in TASE_INDEX_NAMES:
        raise IndexConstituentsError(f"not a TASE index: {index_name}")

    try:
        from marketcore.sources.base import MissingCredentials
        from marketcore.sources.tase_datahub import (
            TaseDataHubAuthError,
            TaseDataHubError,
        )
    except ImportError as exc:
        raise DataSourceConfigurationError(
            "marketcore is not installed. Run: pip install -r requirements-marketcore.txt"
        ) from exc

    hub_name = TASE_INDEX_NAMES[index_name]
    try:
        client = client or _client()
        composition = client.index_components(hub_name)
    except TaseDataHubAuthError as exc:
        raise DataSourceAuthenticationError(
            f"TASE Data Hub refused the key while fetching {hub_name}: {exc}"
        ) from exc
    except MissingCredentials as exc:
        raise DataSourceConfigurationError(
            f"No TASE Data Hub key: {exc}"
        ) from exc
    except TaseDataHubError as exc:
        raise IndexConstituentsError(
            f"Could not download the members of {hub_name} from TASE Data Hub: {exc}"
        ) from exc

    members = composition.components
    low, high = EXPECTED_MEMBERS[index_name]
    if not low <= len(members) <= high:
        raise DataSourceDataQualityError(
            f"TASE Data Hub returned {len(members)} members for {hub_name} "
            f"(index {composition.index_id}); expected {low}-{high}. Stopping."
        )

    no_symbol = [m for m in members if not m.symbol]
    if no_symbol:
        ids = ", ".join(str(m.security_id) for m in no_symbol[:10])
        raise DataSourceDataQualityError(
            f"{len(no_symbol)} members of {hub_name} have no symbol "
            f"(security numbers: {ids}). Stopping."
        )

    not_english = [m for m in members if not _ENGLISH_SYMBOL.match(m.symbol.upper())]
    if not_english:
        ids = ", ".join(f"{m.security_id} ({m.symbol})" for m in not_english[:10])
        raise DataSourceDataQualityError(
            f"{len(not_english)} members of {hub_name} came without an English ticker "
            f"that Twelve Data and Yahoo recognise: {ids}. Stopping."
        )

    traded = composition.trade_day()
    today = today or date.today()
    if traded is not None and (today - traded).days > MAX_AGE_DAYS:
        raise DataSourceDataQualityError(
            f"TASE Data Hub list for {hub_name} is from {traded.isoformat()}, "
            f"more than {MAX_AGE_DAYS} days old. Stopping."
        )

    logger.info(
        "Downloaded %d members of %s (index %s, trade date %s) from TASE Data Hub",
        len(members),
        hub_name,
        composition.index_id,
        composition.trade_date,
    )
    return [
        {
            "symbol": m.symbol.upper(),
            "twelvedata_symbol": m.symbol.upper(),
            "twelvedata_exchange": "TASE",
            "yahoo_symbol": f"{m.symbol.upper()}.TA",
            "name": m.name or m.symbol,
            "sector": "",
            "sub_sector": "",
            "security_id": m.security_id,
            "isin": m.isin,
            "weight": m.weight,
            "source": "tase_datahub",
            "index_id": composition.index_id,
            "trade_date": composition.trade_date,
        }
        for m in members
    ]


def write_status(index_name: str, ok: bool, detail: str) -> None:
    """One line per index in logs/index_constituents_status.txt (like deploy_status.txt),
    so a failed download is visible without opening the dated cron log."""
    from datetime import datetime

    path = settings.BASE_DIR / "logs" / "index_constituents_status.txt"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = {}
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.split(" ", 1)[0]:
                    lines[line.split(" ", 1)[0]] = line
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        lines[index_name] = f"{index_name} {stamp} {'OK' if ok else 'FAILED'} {detail}"
        path.write_text("\n".join(lines[k] for k in sorted(lines)) + "\n", encoding="utf-8")
    except OSError as exc:
        logger.warning(f"Could not write {path}: {exc}")
