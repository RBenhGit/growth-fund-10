#!/usr/bin/env bash
# עדכון רבעוני (LTM) של קרן TA-125 — כ-50 מניות מועמדות בלבד.
#
#   fund-update-tase                      # עדכון רבעוני, רבעון נוכחי
#   fund-update-tase --dry-run            # תצוגה מקדימה ללא שמירת קבצים
#   fund-update-tase --log                # שמירת פלט ל-logs/manual_*.log
#   fund-update-tase --quarter Q3 --year 2026
source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/_fund_lib.sh"

fund_run "update_tase125" "TASE125" "update" "$@"
