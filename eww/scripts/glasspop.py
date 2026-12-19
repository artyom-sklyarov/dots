"""Shared base for the bar's glass popovers (power menu, brightness, mixer).

Each popover is a small layer-shell card that drops down under the bar. They
all use the namespace "glass-popover", which hyprland.lua hands to hyprglass,
so the card gets the same glass as the bar's islands. The CSS here only adds
the sheen and hairline on top, like eww.scss does for the islands.

A popover is a resident process: the bar starts it on the first click and
toggles it with SIGUSR1 after that (see `run`).

It closes on Escape, on a click anywhere outside the card, on a second click
on its bar icon, or when another popover opens. It does not close on focus
loss or when the pointer leaves: with focus-follows-mouse both happen on the
way from the bar icon to the card.
"""
import glob
import json
import os
import signal
import subprocess
import sys
import time

os.environ["GTK_THEME"] = "adw-gtk3-dark"

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GLib, Gtk, Pango
from gi.repository import GtkLayerShell as LayerShell

NAMESPACE = "glass-popover"
GAP = 6
EDGE = 10
POPOVERS = ("power-menu", "brightness-slider", "mixer-popover", "airpods-card")

CSS = b"""
* {
    font-family: "SF Pro Text", "JetBrainsMono Nerd Font", sans-serif;
    font-size: 13px;
    font-weight: 500;
    color: #ffffff;
    -gtk-icon-style: regular;
    transition-duration: 0s;
    animation-duration: 0s;
}
window { background-color: transparent; }

/* Class names here must not be ones the GTK theme styles: "card" and "heading"
   are libadwaita classes, and adw-gtk3 gives .card an opaque fill. */
.glass-card {
    background-color: transparent;
    background-image: linear-gradient(to bottom, rgba(255, 255, 255, 0.14), rgba(255, 255, 255, 0.07));
    border: 1px solid rgba(255, 255, 255, 0.16);
    border-radius: 22px;
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.22);
    padding: 8px;
}
label { text-shadow: 0 1px 2px rgba(0, 0, 0, 0.32); }

button {
    background: none;
    border: none;
    box-shadow: none;
    outline: none;
    padding: 0;
    margin: 0;
    min-width: 0;
    min-height: 0;
}

/* A clickable line: icon + text. */
.row {
    min-height: 34px;
    padding: 0 12px;
    border-radius: 14px;
}
.row:hover { background-color: rgba(255, 255, 255, 0.18); }
/* Selected / armed: the same white pill as the bar's current workspace. */
.row.on {
    background-color: rgba(255, 255, 255, 0.92);
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.25);
}
.row.on label { color: #1c1c1e; text-shadow: none; }

.glyph {
    font-family: "JetBrainsMono Nerd Font";
    font-size: 17px;
    min-width: 22px;
}
.section {
    font-size: 11px;
    font-weight: 600;
    color: rgba(255, 255, 255, 0.62);
    margin: 6px 12px 2px 12px;
}
.note {
    color: rgba(255, 255, 255, 0.62);
    margin: 6px 12px 8px 12px;
}
.sep {
    min-height: 1px;
    background-color: rgba(255, 255, 255, 0.16);
    margin: 6px 10px;
}

/* Title + value over a fat slider. */
.slider-row { padding: 6px 12px 8px 12px; }
.value { color: rgba(255, 255, 255, 0.78); }
.glyph-btn { border-radius: 12px; min-width: 26px; min-height: 24px; }
.glyph-btn:hover { background-color: rgba(255, 255, 255, 0.18); }

scale { padding: 0; margin: 0; min-height: 22px; }
scale trough {
    min-height: 22px;
    border: none;
    border-radius: 11px;
    background-image: none;
    background-color: rgba(255, 255, 255, 0.18);
    box-shadow: none;
}
scale highlight {
    min-height: 22px;
    border: none;
    border-radius: 11px;
    background-image: none;
    background-color: rgba(255, 255, 255, 0.92);
}
scale slider {
    min-width: 22px;
    min-height: 22px;
    margin: 0;
    border: none;
    border-radius: 11px;
    background-image: none;
    background-color: #ffffff;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.30);
}
"""


def hyprctl(what):
    out = subprocess.run(["hyprctl", "-j", what], capture_output=True, text=True, timeout=2).stdout
    return json.loads(out)


def pointer_on_monitor():
    """(pointer x relative to its monitor, that monitor's logical width)."""
    try:
        cur = hyprctl("cursorpos")
        for m in hyprctl("monitors"):
            w, h = m["width"] / m["scale"], m["height"] / m["scale"]
            if m["x"] <= cur["x"] < m["x"] + w and m["y"] <= cur["y"] < m["y"] + h:
                return int(cur["x"] - m["x"]), int(w)
    except Exception:
        pass
    return 0, 1920


def hand_cursor(widget):
    def on_realize(w):
        win = w.get_window()
        if win is not None:
            win.set_cursor(Gdk.Cursor.new_from_name(w.get_display(), "pointer"))
    widget.connect("realize", on_realize)


def set_class(widget, name, on):
    ctx = widget.get_style_context()
    (ctx.add_class if on else ctx.remove_class)(name)


def label(text="", css=None, xalign=0.0):
    lbl = Gtk.Label(label=text, xalign=xalign)
    lbl.set_ellipsize(Pango.EllipsizeMode.END)
    if css:
        lbl.get_style_context().add_class(css)
    return lbl


def separator():
    sep = Gtk.Box()
    sep.get_style_context().add_class("sep")
    return sep


class Row(Gtk.Button):
    """A clickable line: icon glyph + text."""

    def __init__(self, icon, text, on_click=None):
        super().__init__()
        self.get_style_context().add_class("row")
        self.set_can_focus(False)
        box = Gtk.Box(spacing=10)
        self.icon = label(icon, "glyph", 0.5)
        self.text = label(text)
        box.pack_start(self.icon, False, False, 0)
        box.pack_start(self.text, True, True, 0)
        self.add(box)
        if on_click:
            self.connect("clicked", lambda _b: on_click())
        hand_cursor(self)


class SliderRow(Gtk.Box):
    """Title and value on one line, icon and a fat slider on the next."""

    def __init__(self, icon, title, on_change, on_icon=None, lo=0, hi=100, delay_ms=40):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self.get_style_context().add_class("slider-row")
        self._on_change, self._delay = on_change, delay_ms
        self._timer = 0
        self._quiet = False
        self._touched = 0.0

        top = Gtk.Box(spacing=8)
        self.title = label(title)
        self.value = label("", "value", 1.0)
        top.pack_start(self.title, True, True, 0)
        top.pack_end(self.value, False, False, 0)

        bottom = Gtk.Box(spacing=6)
        self.icon = Gtk.Button()
        self.icon.set_can_focus(False)
        self.icon.get_style_context().add_class("glyph-btn")
        self._glyph = label(icon, "glyph", 0.5)
        self.icon.add(self._glyph)
        if on_icon:
            self.icon.connect("clicked", lambda _b: on_icon())
            hand_cursor(self.icon)
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, 1)
        self.scale.set_draw_value(False)
        self.scale.set_can_focus(False)
        self.scale.connect("value-changed", self._changed)
        hand_cursor(self.scale)
        bottom.pack_start(self.icon, False, False, 0)
        bottom.pack_start(self.scale, True, True, 0)

        self.pack_start(top, False, False, 0)
        self.pack_start(bottom, False, False, 0)
        self.value.set_text(f"{lo}%")

    def set_icon(self, icon):
        self._glyph.set_text(icon)

    def set(self, value):
        """Show a value read from the system, unless the user is mid-drag."""
        if time.monotonic() - self._touched < 1.0:
            return
        self._quiet = True
        self.scale.set_value(value)
        self._quiet = False

    def _changed(self, scale):
        value = int(scale.get_value())
        self.value.set_text(f"{value}%")
        if self._quiet:
            return
        self._touched = time.monotonic()
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(self._delay, self._fire, value)

    def _fire(self, value):
        self._timer = 0
        self._on_change(value)
        return False


class Popover(Gtk.Window):
    name = "popover"
    width = 260
    side = "cursor"

    def __init__(self):
        super().__init__()
        self.shown = False

        LayerShell.init_for_window(self)
        LayerShell.set_namespace(self, NAMESPACE)
        LayerShell.set_layer(self, LayerShell.Layer.OVERLAY)
        LayerShell.set_anchor(self, LayerShell.Edge.TOP, True)
        LayerShell.set_anchor(self, LayerShell.Edge.LEFT, True)
        LayerShell.set_margin(self, LayerShell.Edge.TOP, GAP)
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.EXCLUSIVE)
        self.set_decorated(False)
        self.connect("key-press-event", self._on_key)

        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.card.get_style_context().add_class("glass-card")
        self.card.set_size_request(self.width, -1)
        self.add(self.card)

        self.backdrop = Gtk.Window()
        LayerShell.init_for_window(self.backdrop)
        LayerShell.set_namespace(self.backdrop, "popover-backdrop")
        LayerShell.set_layer(self.backdrop, LayerShell.Layer.TOP)
        for edge in (LayerShell.Edge.TOP, LayerShell.Edge.BOTTOM,
                     LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT):
            LayerShell.set_anchor(self.backdrop, edge, True)
        self.backdrop.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.backdrop.connect("button-press-event", lambda *_: self.close())

        self.build()
        self.card.show_all()

    def build(self):
        """Create the card's widgets (once)."""

    def refresh(self):
        """Bring the content up to date; called right before the card shows."""

    def opened(self):
        pass

    def closed(self):
        pass

    def toggle(self):
        if self.shown:
            self.close()
        else:
            self.open()
        return True

    def dismiss(self):
        self.close()
        return True

    def open(self):
        for name, pid in _instances().items():
            if name != self.name:
                os.kill(pid, signal.SIGUSR2)
        self.refresh()
        x, mon_w = pointer_on_monitor()
        if self.side == "left":
            left = EDGE
        elif self.side == "right":
            left = mon_w - self.width - EDGE
        else:
            left = min(x - self.width // 2, mon_w - self.width - EDGE)
        LayerShell.set_margin(self, LayerShell.Edge.LEFT, max(left, EDGE))
        self.fit()
        self.backdrop.show()
        self.show()
        self.shown = True
        self.opened()

    def close(self):
        if not self.shown:
            return
        self.hide()
        self.backdrop.hide()
        self.shown = False
        self.closed()

    def fit(self):
        """Shrink the window back to its content (GTK only ever grows it)."""
        self.resize(1, 1)

    def _on_key(self, _widget, event):
        if event.keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

def _instances():
    """{popover name: pid} for every popover process running, except this one."""
    found = {}
    for path in glob.glob("/proc/[0-9]*/cmdline"):
        pid = int(path.split("/")[2])
        if pid == os.getpid():
            continue
        try:
            with open(path, "rb") as f:
                args = f.read().split(b"\0")
        except OSError:
            continue
        if b"python" not in args[0]:
            continue
        for name in POPOVERS:
            if any(a.endswith(f"/{name}.py".encode()) for a in args[1:]):
                found[name] = pid
    return found


def run(cls):
    """Start the popover, or toggle the instance that is already running.

    `--daemon` starts it hidden (autostart) and never toggles.
    """
    pidfile = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), f"{cls.name}.pid")
    daemon = "--daemon" in sys.argv[1:]
    signal.signal(signal.SIGUSR1, signal.SIG_IGN)
    signal.signal(signal.SIGUSR2, signal.SIG_IGN)
    other = _instances().get(cls.name)
    if other:
        with open(pidfile, "w") as f:
            f.write(str(other))
        if not daemon:
            os.kill(other, signal.SIGUSR1)
        return

    with open(pidfile, "w") as f:
        f.write(str(os.getpid()))
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    win = cls()
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, win.toggle)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR2, win.dismiss)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, Gtk.main_quit)
    if not daemon:
        win.open()
    try:
        Gtk.main()
    finally:
        try:
            with open(pidfile) as f:
                ours = f.read().strip() == str(os.getpid())
            if ours:
                os.remove(pidfile)
        except OSError:
            pass
