#!/usr/bin/env bash
# ---------------------------------------------------------------------
# התקנת ארבע פקודות ההרצה ב-~/.local/bin כך שירוצו מכל תיקייה.
# אידמפוטנטי — הרצה חוזרת רק מעדכנת את הקישורים.
#
#   ./scripts/install_commands.sh            # התקנה/עדכון
#   ./scripts/install_commands.sh --remove   # הסרה
# ---------------------------------------------------------------------
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
BIN_DIR="${BIN_DIR:-$HOME/.local/bin}"

# שם הפקודה → הסקריפט שמאחוריה
COMMANDS=(
    "fund-build-tase:build_tase125.sh"
    "fund-update-tase:update_tase125.sh"
    "fund-build-sp500:build_sp500.sh"
    "fund-update-sp500:update_sp500.sh"
)

if [[ "${1:-}" == "--remove" ]]; then
    for entry in "${COMMANDS[@]}"; do
        name="${entry%%:*}"
        rm -f "$BIN_DIR/$name" && echo "הוסר: $BIN_DIR/$name"
    done
    exit 0
fi

mkdir -p "$BIN_DIR"

for entry in "${COMMANDS[@]}"; do
    name="${entry%%:*}"
    target="$SCRIPT_DIR/${entry#*:}"
    chmod +x "$target"
    ln -sfn "$target" "$BIN_DIR/$name"
    echo "הותקן: $BIN_DIR/$name → $target"
done

# ~/.local/bin לא תמיד ב-PATH (למשל בהתחברות חדשה או מ-cron)
case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *)
        echo
        echo "שים לב: $BIN_DIR אינו ב-PATH. הוסף לקובץ ~/.bashrc:"
        echo "    export PATH=\"\$HOME/.local/bin:\$PATH\""
        ;;
esac
