#!/usr/bin/env bash
# עדכון רבעוני (LTM) של קרן S&P 500 — כ-50 מניות מועמדות בלבד.
#
#   fund-update-sp500                     # עדכון רבעוני, רבעון נוכחי
#   fund-update-sp500 --dry-run           # תצוגה מקדימה ללא שמירת קבצים
#   fund-update-sp500 --log               # שמירת פלט ל-logs/manual_*.log
#   fund-update-sp500 --quarter Q3 --year 2026
source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/_fund_lib.sh"

fund_run "update_sp500" "SP500" "update" "$@"
