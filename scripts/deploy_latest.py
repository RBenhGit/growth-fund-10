#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
פריסה אוטומטית של מסמכי הקרן האחרונים ל-Google Drive.

מיועד להרצה מ-cron: סורק את הרבעון האחרון הקיים לכל מדד ופורס אותו.
אין קריאות API לנתונים פיננסיים — הפעולה חינמית לחלוטין.

Idempotent: rclone מדלג על קבצים שכבר מסונכרנים, כך שהרצה חוזרת זולה.
זה גם מנגנון ההשלמה — אם פריסה נכשלה (למשל token פג תוקף), ההרצה הבאה
תשלים אותה אוטומטית ברגע שההרשאה תתוקן.

Exit codes:
    0 — הכל נפרס בהצלחה (או שפריסה אינה מוגדרת)
    1 — לפחות מדד אחד נכשל
"""

import sys
import os
from datetime import datetime
from pathlib import Path

# הקשר הרצה: cron לא טוען סביבת משתמש, ולכן נדרשת קביעה מפורשת
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from config import settings                                    # noqa: E402
from utils.date_utils import find_latest_fund_dir              # noqa: E402
from utils.deploy import deploy_fund_docs                      # noqa: E402

INDEXES = ["SP500", "TASE125"]

# תיקיות שאינן רבעונים ולכן אינן נפרסות אוטומטית (--all פורס גם אותן)
NON_QUARTER_DIRS = ["Gemini", "Reports"]

# קובץ סטטוס בשורה אחת — מקום יחיד לבדוק אם הסנכרון תקין.
# בלעדיו, כישלון יומי מ-cron נקבר בתוך קובץ לוג שאיש לא קורא.
STATUS_FILE = PROJECT_ROOT / "logs" / "deploy_status.txt"


def write_status(ok: bool, detail: str) -> None:
    try:
        STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        state = "OK" if ok else "FAILED"
        STATUS_FILE.write_text(f"{stamp}  {state}  {detail}\n", encoding="utf-8")
    except Exception:
        # דיווח סטטוס לעולם לא מפיל את הפריסה עצמה
        pass


def iter_all_doc_dirs():
    """
    כל תיקיות המסמכים, לא רק הרבעון האחרון.

    הפריסה השוטפת נוגעת רק ברבעון הנוכחי, ולכן רבעונים היסטוריים שנוצרו לפני
    שהפריסה הופעלה לעולם לא יגיעו ל-Drive. --all סוגר את הפער הזה.
    """
    for index_name in INDEXES:
        index_dir = settings.OUTPUT_DIR / index_name
        if not index_dir.is_dir():
            continue
        for quarter_dir in sorted(index_dir.iterdir()):
            # מדלג על עותקים ידניים כגון "Q2_2026 - Copy"
            if not quarter_dir.is_dir() or " " in quarter_dir.name:
                continue
            if any(quarter_dir.glob("*.md")):
                yield f"{index_name}/{quarter_dir.name}", quarter_dir

    for name in NON_QUARTER_DIRS:
        extra = settings.OUTPUT_DIR / name
        if extra.is_dir() and any(extra.glob("*.md")):
            yield name, extra


def deploy_all() -> int:
    """פורס את כל עץ Fund_Docs — מיישר את Drive למצב מלא, כולל היסטוריה."""
    failures, deployed = [], []
    for label, path in iter_all_doc_dirs():
        print(f"[{label}] deploying")
        if deploy_fund_docs(path):
            deployed.append(label)
        else:
            failures.append(label)

    if failures:
        print(f"FAILED for: {', '.join(failures)}", file=sys.stderr)
        write_status(False, f"--all: failed {', '.join(failures)}")
        return 1

    print(f"All {len(deployed)} document folder(s) deployed.")
    write_status(True, f"--all: deployed {len(deployed)} folder(s)")
    return 0


def main() -> int:
    if not settings.GOOGLE_DRIVE_RCLONE_REMOTE and not settings.GOOGLE_DRIVE_DEPLOY_PATH:
        print("Google Drive deployment is not configured — nothing to do.")
        write_status(True, "deployment not configured")
        return 0

    if "--all" in sys.argv[1:]:
        return deploy_all()

    failures = []
    deployed = []
    for index_name in INDEXES:
        latest = find_latest_fund_dir(settings.OUTPUT_DIR, index_name)
        if latest is None:
            print(f"[{index_name}] no fund documents found — skipping")
            continue

        print(f"[{index_name}] deploying {latest.name}")
        if deploy_fund_docs(latest):
            deployed.append(f"{index_name}/{latest.name}")
        else:
            failures.append(index_name)

    if failures:
        print(f"FAILED for: {', '.join(failures)}", file=sys.stderr)
        write_status(
            False,
            f"{', '.join(failures)} — see logs/scheduled_*.log "
            f"(if the rclone token is empty: rclone config reconnect)",
        )
        return 1

    print("All deployments succeeded.")
    write_status(True, f"deployed {', '.join(deployed) if deployed else 'nothing (no documents)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
