#!/usr/bin/env bash
# ---------------------------------------------------------------------
# הרשאה חד-פעמית של rclone מול Google Drive, ואז אימות ופריסה מיידית.
#
#   ./authorize_drive.sh
#
# זהו הצעד היחיד שדורש אדם: Google OAuth מחייב אישור אינטראקטיבי ואי אפשר
# לבצע אותו אוטומטית. כל השאר (cron, פריסה, השלמה יומית) כבר מותקן ונבדק.
#
# ללא דפדפן במכונה הזו (SSH): ענה "n" כשנשאל אם לפתוח דפדפן — rclone ידפיס
# פקודת `rclone authorize` להרצה במכונה כלשהי עם דפדפן, ותדביק את התוצאה בחזרה.
# ---------------------------------------------------------------------
set -uo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# שם ה-remote נגזר מ-.env כדי שלא יתפצל משם משני מקומות
REMOTE_SPEC="$(grep -E '^\s*GOOGLE_DRIVE_RCLONE_REMOTE=' "$PROJECT_ROOT/.env" 2>/dev/null \
    | tail -1 | cut -d= -f2- | tr -d '"'"'"' \r')"

if [[ -z "$REMOTE_SPEC" ]]; then
    echo "ERROR: GOOGLE_DRIVE_RCLONE_REMOTE is not set in .env" >&2
    exit 1
fi

REMOTE_NAME="${REMOTE_SPEC%%:*}"

echo "=============================================================="
echo " Google Drive authorisation for rclone remote: $REMOTE_NAME:"
echo " Target folder: $REMOTE_SPEC"
echo "=============================================================="
echo

if rclone lsd "${REMOTE_NAME}:" >/dev/null 2>&1; then
    echo "✓ Already authorised — skipping the consent step."
else
    echo "Launching OAuth consent."
    echo "No browser on this machine? Answer 'n' when asked, and follow the"
    echo "'rclone authorize' instructions it prints."
    echo
    if ! rclone config reconnect "${REMOTE_NAME}:"; then
        echo >&2
        echo "ERROR: authorisation did not complete." >&2
        exit 1
    fi
fi

echo
echo "--- Verifying remote is reachable ---"
if ! rclone lsd "${REMOTE_NAME}:" >/dev/null 2>&1; then
    echo "ERROR: remote still unreachable after authorisation." >&2
    exit 1
fi
echo "✓ $REMOTE_NAME: is reachable"

echo
# פריסה מלאה (ולא רק הרבעון האחרון): זו ההזדמנות ליישר את Drive למצב מלא,
# כולל רבעונים היסטוריים שנוצרו לפני שהפריסה האוטומטית הופעלה.
echo "--- Deploying ALL fund documents (full mirror) ---"
if ! "$PROJECT_ROOT/scripts/run_fund.sh" deploy-all; then
    echo >&2
    echo "Deploy failed. Status:" >&2
    cat "$PROJECT_ROOT/logs/deploy_status.txt" 2>/dev/null >&2
    exit 1
fi

echo
echo "--- Contents now in Google Drive ---"
rclone lsf -R "$REMOTE_SPEC" 2>/dev/null | sort

echo
cat "$PROJECT_ROOT/logs/deploy_status.txt" 2>/dev/null
echo
echo "✓ Done. Deployment is now fully automatic:"
echo "    • every build / --update deploys on completion"
echo "    • daily 07:30 cron catch-up sync (self-healing)"
echo "    • check health any time: cat logs/deploy_status.txt"
