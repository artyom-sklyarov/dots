#!/usr/bin/env python3
"""Volume: glass popover with the output volume, the output device and a
slider per app that is playing. Opened by the bar's volume icon.

Talks to PipeWire through pactl (pipewire-pulse).
"""
import json
import os
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import glasspop
from glasspop import GLib, Gtk

ICON_VOL = "\U000f057e"
ICON_MUTE = "\U000f0581"
ICON_CHECK = "\U000f012c"
ICON_APP = "\U000f075a"
ICON_SETTINGS = "\U000f0493"
SETTINGS_CMD = "~/.config/eww/scripts/gtk-app.sh pavucontrol"
SKIP_APP_IDS = {"org.PulseAudio.pavucontrol"}
SKIP_MEDIA = {"pulsesink probe"}
LINGER_S = 4


def pactl(*args):
    try:
        return subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return ""


def pactl_list(what):
    try:
        return json.loads(pactl("-f", "json", "list", what) or "[]")
    except ValueError:
        return []


def sink_label(sink):
    """The output's description without the sound card's name in front of it."""
    desc = sink.get("description") or sink.get("name") or "Output"
    card = sink.get("properties", {}).get("device.description") or ""
    short = desc[len(card):].strip() if card and desc.startswith(card) else desc
    return short or desc


def plugged_in(sink):
    """False for an output whose jack/HDMI port reports nothing connected."""
    for port in sink.get("ports") or []:
        if port.get("name") == sink.get("active_port"):
            return port.get("availability") != "not available"
    return True


def percent(obj):
    vols = [int(ch["value_percent"].rstrip("%")) for ch in obj.get("volume", {}).values()]
    return round(sum(vols) / len(vols)) if vols else 0


class Mixer(glasspop.Popover):
    name = "mixer-popover"
    width = 340

    def build(self):
        self.default = ""
        self.sink_rows = {}
        self.events = None
        self.refresh_timer = 0
        self.app_rows = {}
        self.app_streams = {}
        self.app_seen = {}
        self.app_muted = {}
        self.app_chosen = {}
        self.known = set()

        self.master = glasspop.SliderRow(
            ICON_VOL, "Output",
            lambda v: pactl("set-sink-volume", "@DEFAULT_SINK@", f"{v}%"),
            on_icon=lambda: pactl("set-sink-mute", "@DEFAULT_SINK@", "toggle"))
        self.card.pack_start(self.master, False, False, 0)

        self.sinks_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.sinks_box.pack_start(glasspop.separator(), False, False, 0)
        self.sinks_box.pack_start(glasspop.label("Output", "section"), False, False, 0)
        self.card.pack_start(self.sinks_box, False, False, 0)

        self.card.pack_start(glasspop.separator(), False, False, 0)
        self.card.pack_start(glasspop.label("Apps", "section"), False, False, 0)
        self.apps_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.card.pack_start(self.apps_box, False, False, 0)
        self.no_apps = glasspop.label("Nothing is playing", "note")
        self.card.pack_start(self.no_apps, False, False, 0)

        self.card.pack_start(glasspop.separator(), False, False, 0)
        self.card.pack_start(
            glasspop.Row(ICON_SETTINGS, "Sound settings…", self.open_settings), False, False, 0)

    def open_settings(self):
        self.close()
        subprocess.Popen(SETTINGS_CMD, shell=True, start_new_session=True)

    def set_app_volume(self, app, value):
        self.app_chosen[app] = value
        for index in self.app_streams.get(app, []):
            pactl("set-sink-input-volume", str(index), f"{value}%")

    def toggle_app_mute(self, app):
        mute = "0" if self.app_muted.get(app) else "1"
        for index in self.app_streams.get(app, []):
            pactl("set-sink-input-mute", str(index), mute)

    def refresh_apps(self):
        """Returns True when rows were added or removed."""
        now = time.monotonic()
        groups = {}
        for s in pactl_list("sink-inputs"):
            props = s.get("properties", {})
            if props.get("application.id") in SKIP_APP_IDS or props.get("media.name") in SKIP_MEDIA:
                continue
            app = (props.get("application.name")
                   or props.get("application.process.binary") or "Unknown")
            groups.setdefault(app, []).append(s)

        for app, streams in groups.items():
            self.app_seen[app] = now
            for s in streams:
                if s["index"] not in self.known and app in self.app_chosen:
                    pactl("set-sink-input-volume", str(s["index"]), f"{self.app_chosen[app]}%")
                self.known.add(s["index"])
        self.app_seen = {app: seen for app, seen in self.app_seen.items()
                         if app in groups or now - seen < LINGER_S}
        self.app_streams = {app: [s["index"] for s in streams] for app, streams in groups.items()}
        if len(self.app_seen) > len(groups):
            GLib.timeout_add_seconds(LINGER_S, self.schedule_refresh)

        apps = sorted(self.app_seen, key=str.lower)
        changed = False
        for app in [a for a in self.app_rows if a not in apps]:
            self.apps_box.remove(self.app_rows.pop(app))
            changed = True
        for position, app in enumerate(apps):
            if app not in self.app_rows:
                row = glasspop.SliderRow(
                    ICON_APP, app,
                    lambda v, a=app: self.set_app_volume(a, v),
                    on_icon=lambda a=app: self.toggle_app_mute(a))
                row.show_all()
                self.apps_box.pack_start(row, False, False, 0)
                self.app_rows[app] = row
                changed = True
            self.apps_box.reorder_child(self.app_rows[app], position)

        for app, streams in groups.items():
            self.app_muted[app] = all(s.get("mute") for s in streams)
            row = self.app_rows[app]
            row.set_icon(ICON_MUTE if self.app_muted[app] else ICON_APP)
            row.set(min(max(percent(s) for s in streams), 100))
        self.no_apps.set_visible(not apps)
        return changed

    def refresh(self):
        self.refresh_timer = 0
        resized = False
        self.default = pactl("get-default-sink").strip()
        sinks = [s for s in pactl_list("sinks")
                 if s.get("name") == self.default or plugged_in(s)]

        for sink in sinks:
            if sink.get("name") == self.default:
                self.master.title.set_text(sink_label(sink))
                self.master.set_icon(ICON_MUTE if sink.get("mute") else ICON_VOL)
                self.master.set(min(percent(sink), 100))

        names = [s.get("name") for s in sinks]
        if names != list(self.sink_rows):
            for row in self.sink_rows.values():
                self.sinks_box.remove(row)
            self.sink_rows = {}
            for sink in sinks:
                row = glasspop.Row("", sink_label(sink),
                                   lambda n=sink.get("name"): pactl("set-default-sink", n))
                row.show_all()
                self.sinks_box.pack_start(row, False, False, 0)
                self.sink_rows[sink.get("name")] = row
            resized = True
        for name, row in self.sink_rows.items():
            row.icon.set_text(ICON_CHECK if name == self.default else "")
        self.sinks_box.set_visible(len(sinks) > 1)

        if self.refresh_apps():
            resized = True
        if resized:
            self.fit()
        return False

    def opened(self):
        self.events = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, text=True)
        threading.Thread(target=self.read_events, args=(self.events,), daemon=True).start()

    def read_events(self, proc):
        for line in proc.stdout:
            if "sink" in line or "server" in line:
                GLib.idle_add(self.schedule_refresh)

    def schedule_refresh(self):
        if self.shown and not self.refresh_timer:
            self.refresh_timer = GLib.timeout_add(60, self.refresh)
        return False

    def closed(self):
        if self.events:
            self.events.terminate()
            self.events = None
        self.app_chosen = {}
        self.known = set()


if __name__ == "__main__":
    glasspop.run(Mixer)
