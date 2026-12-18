#!/usr/bin/env bash

KB="${KB:-at-translated-set-2-keyboard}"
SOCK="$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket2.sock"
last=""

label_for() {
    case "$1" in
        *English*) echo "EN" ;;
        *Russian*) echo "RU" ;;
        "") return 1 ;;
        *) printf '%s\n' "${1:0:2}" | tr '[:lower:]' '[:upper:]' ;;
    esac
}

emit() {
    local label
    label=$(label_for "$1") || return
    [ "$label" != "$last" ] || return
    printf '%s\n' "$label"
    last=$label
}

emit "$(hyprctl devices -j 2>/dev/null \
    | jq -r --arg kb "$KB" '.keyboards | (map(select(.name == $kb)) + .)[0].active_keymap // empty')"

while IFS= read -r event; do
    case $event in
        "activelayout>>"*) emit "${event#*,}" ;;
    esac
done < <(socat -u "UNIX-CONNECT:$SOCK" - 2>/dev/null)
