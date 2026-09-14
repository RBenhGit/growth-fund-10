#!/usr/bin/env bash
# בנייה מלאה של קרן S&P 500 (כל המדד, נתונים שנתיים טריים מה-API).
#
#   fund-build-sp500                      # בנייה מלאה, רבעון נוכחי
#   fund-build-sp500 -y                   # ללא שאלת אישור
#   fund-build-sp500 --log                # שמירת פלט ל-logs/manual_*.log
#   fund-build-sp500 --quarter Q4 --year 2026 --no-cache
source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/_fund_lib.sh"

fund_run "build_sp500" "SP500" "full" "$@"
