#!/usr/bin/env bash
# ---------------------------------------------------------------------
# התקנת משימות cron לבניית הקרן ולפריסה אוטומטית ל-Google Drive.
# מקבילה ל-schedule_tasks.ps1 בחלונות (Windows Task Scheduler).
#
# Idempotent — בטוח להריץ שוב; הבלוק הקיים מוחלף.
# לא דורש sudo (crontab של המשתמש).
#
#   ./install_cron.sh            # התקנה / עדכון
#   ./install_cron.sh --remove   # הסרה
# ---------------------------------------------------------------------
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNNER="$PROJECT_ROOT/scripts/run_fund.sh"

BEGIN_MARK="# >>> FundBuilder (managed) >>>"
END_MARK="# <<< FundBuilder (managed) <<<"

# crontab הקיים, ללא הבלוק המנוהל שלנו
current_without_block() {
    crontab -l 2>/dev/null | sed "\|^${BEGIN_MARK}\$|,\|^${END_MARK}\$|d" || true
}

if [[ "${1:-}" == "--remove" ]]; then
    current_without_block | crontab -
    echo "FundBuilder cron entries removed."
    crontab -l 2>/dev/null || echo "(crontab is now empty)"
    exit 0
fi

if [[ ! -x "$RUNNER" ]]; then
    echo "ERROR: $RUNNER is not executable. Run: chmod +x '$RUNNER'" >&2
    exit 1
fi

{
    current_without_block
    cat <<EOF
$BEGIN_MARK
# Managed by scripts/install_cron.sh — do not edit between the markers.
#
# Schedule mirrors the earnings calendar documented in CLAUDE.md:
#   Feb 25 — Q4 earnings season closed, annual reports complete -> full rebuild
#   May/Aug/Nov 25 — quarterly earnings closed -> LTM update only
# Each run deploys to Google Drive on completion.
0 7 25 2 * "$RUNNER" full
0 7 25 5,8,11 * "$RUNNER" update
#
# Daily catch-up sync. Cheap and idempotent (no financial API calls): rclone
# skips already-synced files. This is what makes deployment self-healing — if a
# deploy failed (expired token, network), the next run completes it with no
# manual step.
30 7 * * * "$RUNNER" deploy
$END_MARK
EOF
} | crontab -

echo "Installed FundBuilder cron entries:"
crontab -l | sed -n "\|^${BEGIN_MARK}\$|,\|^${END_MARK}\$|p"
