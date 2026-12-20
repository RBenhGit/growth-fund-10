#!/usr/bin/env bash
# ---------------------------------------------------------------------
# מעטפת הרצה לבניית/עדכון הקרן (מקבילה ל-run_fund.ps1 בחלונות).
# נקראת מ-cron. ראה scripts/install_cron.sh
#
# Usage:
#   ./run_fund.sh full        # בנייה מלאה לשני המדדים + עדכון LTM
#   ./run_fund.sh update      # עדכון רבעוני (LTM) בלבד
#   ./run_fund.sh deploy      # פריסת הרבעון האחרון ל-Google Drive (ללא API)
#   ./run_fund.sh deploy-all  # פריסת כל עץ Fund_Docs, כולל רבעונים היסטוריים
# ---------------------------------------------------------------------
set -uo pipefail

MODE="${1:-update}"

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR="$PROJECT_ROOT/logs"
LOG_FILE="$LOG_DIR/scheduled_$(date +%F).log"

mkdir -p "$LOG_DIR"

# cron מריץ עם סביבה מינימלית — Hebrew output דורש UTF-8 מפורש
export PYTHONIOENCODING=utf-8
export LANG="${LANG:-C.UTF-8}"
export LC_ALL="${LC_ALL:-C.UTF-8}"

# venv אם קיים, אחרת python3 מהמערכת
if [[ -x "$PROJECT_ROOT/venv/bin/python" ]]; then
    PY="$PROJECT_ROOT/venv/bin/python"
else
    PY="$(command -v python3)"
fi

log() { echo "[$(date '+%F %T')] $*" >> "$LOG_FILE"; }

run_step() {
    local desc="$1"; shift
    log "START: $desc"
    if "$@" >> "$LOG_FILE" 2>&1; then
        log "OK: $desc"
        return 0
    else
        local rc=$?
        log "FAILED (exit $rc): $desc"
        return $rc
    fi
}

cd "$PROJECT_ROOT" || exit 1

log "=============================================================="
log "Fund runner starting — mode=$MODE  python=$PY"

failures=0

case "$MODE" in
    full)
        # Feb: דוחות שנתיים מלאים זמינים → בנייה מלאה, ואז עדכון LTM
        for idx in SP500 TASE125; do
            run_step "full build $idx"  "$PY" build_fund.py --index "$idx" || ((failures++))
        done
        for idx in SP500 TASE125; do
            run_step "LTM update $idx"  "$PY" build_fund.py --index "$idx" --update || ((failures++))
        done
        ;;
    update)
        for idx in SP500 TASE125; do
            run_step "LTM update $idx"  "$PY" build_fund.py --index "$idx" --update || ((failures++))
        done
        ;;
    deploy)
        run_step "deploy latest to Google Drive"  "$PY" scripts/deploy_latest.py || ((failures++))
        ;;
    deploy-all)
        run_step "deploy ALL fund documents to Google Drive"  "$PY" scripts/deploy_latest.py --all || ((failures++))
        ;;
    *)
        log "ERROR: unknown mode '$MODE' (expected: full | update | deploy | deploy-all)"
        exit 2
        ;;
esac

if (( failures > 0 )); then
    log "COMPLETED WITH ERRORS ($failures step(s) failed)"
    # cron כאן לא שולח מייל, אז כשל היה נשאר רק בלוג. התראה במייל דרך marketcore
    # (IMAP_USER + IMAP_APP_PASSWORD בקובץ המפתחות המרכזי). כשל בשליחה לא משנה את קוד היציאה.
    if "$PY" -c "import marketcore.notify" >/dev/null 2>&1; then
        "$PY" -m marketcore.notify \
            --subject "Fund 10: $MODE run failed ($failures step(s))" \
            --body "Status per index: logs/index_constituents_status.txt" \
            --log-file "$LOG_FILE" >> "$LOG_FILE" 2>&1 \
            || log "failure alert not sent"
    else
        log "failure alert not sent: marketcore not installed in this Python"
    fi
    exit 1
fi

log "COMPLETED SUCCESSFULLY"
exit 0
