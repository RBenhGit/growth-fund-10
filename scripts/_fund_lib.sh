#!/usr/bin/env bash
# ---------------------------------------------------------------------
# ספרייה משותפת לסקריפטי ההרצה הידניים (build_*.sh / update_*.sh).
# לא נועד להרצה ישירה — נטען עם source מתוך המעטפות.
#
# מספק:
#   PROJECT_ROOT  — שורש הפרויקט (עובד גם דרך symlink, מכל תיקייה)
#   PY            — הפייתון של venv אם קיים, אחרת python3
#   fund_run      — הרצת build_fund.py עם דגלים + לוג אופציונלי
# ---------------------------------------------------------------------
set -uo pipefail

# הנתיב האמיתי של המעטפת שקראה לנו — readlink -f פותח symlinks,
# כך שההרצה עובדת גם כש-~/.local/bin/fund-build-sp500 הוא קישור לכאן.
_SELF="$(readlink -f "${BASH_SOURCE[1]:-${BASH_SOURCE[0]}}")"
PROJECT_ROOT="$(cd "$(dirname "$_SELF")/.." && pwd)"

# פלט עברית תקין גם כשהסביבה מינימלית
export PYTHONIOENCODING=utf-8
export LANG="${LANG:-C.UTF-8}"
export LC_ALL="${LC_ALL:-C.UTF-8}"

if [[ -x "$PROJECT_ROOT/venv/bin/python" ]]; then
    PY="$PROJECT_ROOT/venv/bin/python"
else
    PY="$(command -v python3)"
fi

# fund_run <tag> <index> <mode: full|update> [ארגומנטים נוספים ל-build_fund.py]
#
# דגלים שנצרכים כאן ולא מועברים הלאה:
#   -y / --yes   דילוג על אישור לבנייה מלאה
#   --log        שמירת הפלט גם ל-logs/manual_<tag>_<timestamp>.log
fund_run() {
    local tag="$1" index="$2" mode="$3"; shift 3

    local assume_yes=0 want_log=0
    local -a passthru=()
    for arg in "$@"; do
        case "$arg" in
            -y|--yes) assume_yes=1 ;;
            --log)    want_log=1 ;;
            *)        passthru+=("$arg") ;;
        esac
    done

    local -a cmd=("$PY" "build_fund.py" "--index" "$index")
    [[ "$mode" == "update" ]] && cmd+=("--update")
    (( ${#passthru[@]} )) && cmd+=("${passthru[@]}")

    cd "$PROJECT_ROOT" || return 1

    # בנייה מלאה = ~45 דקות ו-~300K קרדיטים למדד. מאשרים לפני, אלא אם -y
    # או שאין טרמינל (הרצה מ-cron/pipe — שם prompt סתם ייתקע).
    if [[ "$mode" == "full" && $assume_yes -eq 0 && -t 0 ]]; then
        echo "בנייה מלאה של $index — כ-45 דקות, כ-300K קרדיטים ב-TwelveData."
        read -r -p "להמשיך? [y/N] " reply
        [[ "$reply" =~ ^[Yy]$ ]] || { echo "בוטל."; return 130; }
    fi

    echo "→ ${cmd[*]}"

    if (( want_log )); then
        mkdir -p "$PROJECT_ROOT/logs"
        local log_file="$PROJECT_ROOT/logs/manual_${tag}_$(date +%F_%H%M%S).log"
        echo "  לוג: $log_file"
        # הפלט עובר ב-pipe, לכן Rich מוותר על אנימציות — הטקסט עצמו מלא
        "${cmd[@]}" 2>&1 | tee "$log_file"
        return "${PIPESTATUS[0]}"
    fi

    "${cmd[@]}"
}
