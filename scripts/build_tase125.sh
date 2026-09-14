#!/usr/bin/env bash
# בנייה מלאה של קרן TA-125 (כל המדד, נתונים שנתיים טריים מה-API).
#
#   fund-build-tase                       # בנייה מלאה, רבעון נוכחי
#   fund-build-tase -y                    # ללא שאלת אישור
#   fund-build-tase --log                 # שמירת פלט ל-logs/manual_*.log
#   fund-build-tase --quarter Q4 --year 2026 --no-cache
source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/_fund_lib.sh"

fund_run "build_tase125" "TASE125" "full" "$@"
