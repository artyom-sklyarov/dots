#!/usr/bin/env python3
"""Brightness: glass popover with one slider per display.

Laptop panel through brightnessctl, external monitors through DDC/CI
(ddcutil). Autostarted with --daemon so the slow DDC probe is already done
by the time the bar's monitor icon is clicked.
"""
import glob
import os
import re
import subprocess
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import glasspop
from glasspop import GLib

POLL_S = 10
DDC_DELAY_MS = 150
ICON_MONITOR = "\U000f0379"
ICON_LAPTOP = "\U000f0322"


def laptop_backlights():
    """[(device, percent)] for the laptop panel, or [] while the panel is off."""
    try:
        if not any(m["name"].startswith("eDP") for m in glasspop.hyprctl("monitors")):
            return []
    except Exception:
        pass
    devs = []
    for path in glob.glob("/sys/class/backlight/*/"):
        name = os.path.basename(path.rstrip("/"))
        try:
            out = subprocess.check_output(["brightnessctl", "-d", name, "info", "-m"], text=True)
            devs.append((name, int(out.strip().split(",")[3].rstrip("%"))))
        except Exception:
            continue
    return devs


def ddc_monitors():
    """[(i2c bus, model, percent)] for every monitor that answers DDC/CI."""
    monitors = []
    try:
        out = subprocess.check_output(["ddcutil", "detect", "--brief"],
                                      stderr=subprocess.DEVNULL, timeout=10, text=True)
    except Exception:
        return monitors
    procs = {}
    for block in re.split(r"(?=Display \d+)", out):
        bus = re.search(r"I2C bus:\s+/dev/i2c-(\d+)", block)
        if not bus or not re.search(r"Display \d+", block):
            continue
        model = re.search(r"Monitor:\s+\w+:(.+?):", block)
        name = model.group(1).strip() if model else f"Display {bus.group(1)}"
        procs[bus.group(1)] = (name, subprocess.Popen(
            ["ddcutil", "--bus", bus.group(1), "getvcp", "10", "--brief"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True))
    for bus, (name, proc) in procs.items():
        try:
            stdout, _ = proc.communicate(timeout=5)
            monitors.append((bus, name, int(stdout.split()[3])))
        except Exception:
            continue
    return monitors


class Brightness(glasspop.Popover):
    name = "brightness-slider"
    width = 340

    def build(self):
        self.rows = {}
        self.displays = []
        self.probed = False
        self.poll_timer = 0
        self.note = glasspop.label("Looking for displays…", "note")
        self.card.pack_start(self.note, False, False, 0)
        self.probe()

    def probe(self):
        def worker():
            found = []
            backlights = laptop_backlights()
            if backlights:
                avg = sum(p for _, p in backlights) // len(backlights)
                found.append(("backlight", ICON_LAPTOP, "Built-in display", avg))
            found += [(bus, ICON_MONITOR, model, cur) for bus, model, cur in ddc_monitors()]
            GLib.idle_add(self.probe_done, found)
        threading.Thread(target=worker, daemon=True).start()

    def probe_done(self, found):
        self.probed = True
        self.displays = found
        self.sync()
        return False

    def sync(self):
        """Make the rows match self.displays."""
        keys = [d[0] for d in self.displays]
        if keys != list(self.rows):
            for row in self.rows.values():
                self.card.remove(row)
            self.rows = {}
            for key, icon, title, _ in self.displays:
                row = glasspop.SliderRow(icon, title, lambda v, k=key: self.apply(k, v),
                                         lo=1 if key == "backlight" else 0,
                                         delay_ms=DDC_DELAY_MS)
                row.show_all()
                self.card.pack_start(row, False, False, 0)
                self.rows[key] = row
            self.fit()
        for key, _, _, percent in self.displays:
            self.rows[key].set(percent)
        self.note.set_text("No adjustable displays" if self.probed else "Looking for displays…")
        self.note.set_visible(not self.rows)

    def apply(self, key, value):
        if key == "backlight":
            for dev in glob.glob("/sys/class/backlight/*/"):
                subprocess.Popen(["brightnessctl", "-d", os.path.basename(dev.rstrip("/")),
                                  "set", f"{value}%"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["ddcutil", "--bus", key, "setvcp", "10", str(value), "--noverify"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def opened(self):
        self.probe()
        self.poll_timer = GLib.timeout_add_seconds(POLL_S, self.poll)

    def poll(self):
        self.probe()
        return True

    def closed(self):
        if self.poll_timer:
            GLib.source_remove(self.poll_timer)
            self.poll_timer = 0


if __name__ == "__main__":
    glasspop.run(Brightness)
