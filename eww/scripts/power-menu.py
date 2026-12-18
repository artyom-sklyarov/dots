#!/usr/bin/env python3
"""Power menu: glass popover under the bar's Arch button."""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import glasspop
from glasspop import GLib

ARM_MS = 3000

ACTIONS = [
    ("\U000f033e", "Lock", "pidof hyprlock || ~/.config/hypr/lock.sh", False),
    ("\U000f04b2", "Sleep", "systemctl suspend", False),
    None,
    ("\U000f0343", "Log out", "hyprctl dispatch 'hl.dsp.exit()'", True),
    ("\U000f0709", "Restart", "systemctl reboot", True),
    ("\U000f0425", "Shut down", "systemctl -i poweroff", True),
]


class PowerMenu(glasspop.Popover):
    name = "power-menu"
    width = 220
    side = "left"

    def build(self):
        self.armed = None
        for action in ACTIONS:
            if action is None:
                self.card.pack_start(glasspop.separator(), False, False, 0)
                continue
            icon, text, cmd, confirm = action
            row = glasspop.Row(icon, text)
            row.connect("clicked", self.on_click, text, cmd, confirm)
            self.card.pack_start(row, False, False, 0)

    def on_click(self, row, text, cmd, confirm):
        if confirm and not (self.armed and self.armed[0] is row):
            self.disarm()
            row.text.set_text(f"Click again to {text.lower()}")
            glasspop.set_class(row, "on", True)
            self.armed = (row, text, GLib.timeout_add(ARM_MS, self.disarm))
            return
        self.close()
        subprocess.Popen(cmd, shell=True, start_new_session=True)

    def disarm(self):
        if self.armed:
            row, text, timer = self.armed
            self.armed = None
            GLib.source_remove(timer)
            row.text.set_text(text)
            glasspop.set_class(row, "on", False)
        return False

    def closed(self):
        self.disarm()


if __name__ == "__main__":
    glasspop.run(PowerMenu)
