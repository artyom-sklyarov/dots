#!/bin/sh

SOCK="$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket2.sock"

emit() {
    ws=$(hyprctl workspaces -j) || return 1
    mon=$(hyprctl monitors -j) || return 1
    cl=$(hyprctl clients -j) || return 1
    jq -cn --argjson ws "$ws" --argjson mon "$mon" --argjson cl "$cl" '
        def pretty:
            {"org.telegram.desktop": "Telegram", "org.kde.dolphin": "Dolphin", "helium": "Helium",
             "blueman-manager": "Bluetooth", "com.saivert.pwvucontrol": "Volume",
             "pavucontrol": "Volume", "kitty": "kitty"}[.]
            // (split(".") | last | (.[:1] | ascii_upcase) + .[1:]);
        ($ws | map({key: .name, value: .}) | from_entries) as $w
        | ($cl | map({key: .address, value: .class}) | from_entries) as $c
        | $mon
        | map((.specialWorkspace.name // "") as $sp
              | (if $sp != "" then $sp else .activeWorkspace.name end) as $n
              | $w[$n] as $x
              | {(.name): (if $x == null or $x.windows == 0 then {title: "", app: ""}
                           else {title: $x.lastwindowtitle,
                                 app: (($c[$x.lastwindow] // "") | if . == "" then "" else pretty end)}
                           end)})
        | add // {}'
}

last=
{ echo init; exec socat -u "UNIX-CONNECT:$SOCK" - 2>/dev/null; } | while IFS= read -r ev; do
    case $ev in activelayout*|urgent*|bell*) continue ;; esac
    out=$(emit) || continue
    [ "$out" = "$last" ] && continue
    printf '%s\n' "$out"
    last=$out
done
