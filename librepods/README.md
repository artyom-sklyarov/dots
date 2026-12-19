# librepods

AirPods on Linux: [LibrePods](https://github.com/librepods-org/librepods)' Rust app (`linux/rust` branch), with three open PRs merged and local fixes on top. Nothing on the AUR carries these fixes.

`librepods-intern.patch` is one diff on top of `linux/rust` at `672e65a`. It contains:

- [#888](https://github.com/librepods-org/librepods/pull/888): hi-res AAC-ELD microphone (#655), robust audio, AAC over SBC-XQ, a fix for the takeover deadlock
- [#841](https://github.com/librepods-org/librepods/pull/841): fixes the connected-devices parser (opt-in `--handoff-probe` mode)
- [#877](https://github.com/librepods-org/librepods/pull/877): only its proximity-key fix (the rest of it switches the LE monitor to constant scanning)
- local fixes:
  - after a takeover, audio is restarted when the AirPods don't confirm this PC
  - if another device keeps the audio, local players pause
  - `$XDG_RUNTIME_DIR/librepods/state.json` for the bar's AirPods card (`eww/scripts/airpods-card.py`)
  - `LIBREPODS_TRAY_CLICK_CMD` to change what clicking the tray icon does

## Install

```sh
cd librepods && makepkg -si
```

## Setup

- `/etc/bluetooth/main.conf`, under `[General]`, then restart bluetooth: `DeviceID = bluetooth:004C:0000:0000`. The Apple vendor ID is what makes the AirPods keep both this PC and the phone connected, so handoff works.
- `hyprland.lua` starts LibrePods and the card.
- Microphone: `pactl set-default-source AirPodsHiRes` ("<name> Microphone"). Don't use `bluez_input.*`: that's the headset profile, and selecting it drops music to mono.

## Updating the patch

Rebuild the branch in a LibrePods checkout, then:

```sh
git diff 672e65ad36eebf21ff1c1a508066f9197ee56d17 -- linux-rust/ > librepods-intern.patch
updpkgsums
```
