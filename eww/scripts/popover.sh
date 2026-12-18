#!/bin/sh

name=$1
pid=$(cat "${XDG_RUNTIME_DIR:-/tmp}/$name.pid" 2>/dev/null)
if [ -n "$pid" ] && grep -q "$name.py" "/proc/$pid/cmdline" 2>/dev/null; then
    kill -USR1 "$pid"
else
    setsid -f python3 "$(dirname "$0")/$name.py" >/dev/null 2>&1
fi
