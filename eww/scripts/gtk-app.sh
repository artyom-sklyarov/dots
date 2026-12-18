#!/bin/sh

theme=$(sed -n 's/^gtk-theme-name=//p' "${XDG_CONFIG_HOME:-$HOME/.config}/gtk-3.0/settings.ini" 2>/dev/null | head -n 1)
if [ -n "$theme" ]; then
    export GTK_THEME="$theme"
else
    unset GTK_THEME
fi
exec setsid -f "$@"
