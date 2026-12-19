#!/usr/bin/env python3
"""AirPods card: glass popover with the AirPods' name, listening mode and battery.

LibrePods (local patch in ~/projects/librepods) writes
$XDG_RUNTIME_DIR/librepods/state.json whenever its tray changes; this card
watches that file. AIRPODS_CARD_STATE_DIR points it at another directory, for
trying out states without touching the real one.

Two ways it shows up:
- By itself when the AirPods connect, or when their audio moves here from
  another device, like macOS. It then takes no keyboard and puts down no
  backdrop (it must not eat typing or the next click), and hides after a few
  seconds unless the pointer is on it.
- From LibrePods' tray icon (popover.sh airpods-card): a normal popover that
  closes on Escape, a click outside, or a second click.

The look is macOS's Bluetooth menu: a device row (round blue badge, the name,
a dimmer line under it) and each battery as "94% [battery]" on the right, the
way macOS shows a device's battery there. Everything is drawn here, with cairo
and the bar's fonts.

hyprland.lua starts it with --daemon, so it is there when the AirPods connect.
"""
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import glasspop
from glasspop import Gdk, GLib, Gtk, LayerShell, Pango

import cairo
import gi
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gio, PangoCairo

STATE_DIR = os.environ.get("AIRPODS_CARD_STATE_DIR") or os.path.join(
    os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "librepods")
STATE_FILE = "state.json"
AUTO_HIDE_MS = 5000
LOW = 15
SAME = 5

GLYPH_PODS = "\U000f184f"
GLYPH_MAX = "\U000f02cb"
MODES = {1: "Off", 2: "Noise Cancellation", 3: "Transparency", 4: "Adaptive"}
MOVED_HERE = "Moved to This PC"
REFUSED = "Playing on iPhone"

BLUE = (0.04, 0.52, 1.0)
GREEN = (0.19, 0.82, 0.35)
RED = (1.0, 0.27, 0.23)
DIM = 0.62
BADGE = 30

CSS = b"""
.pods-head { padding: 6px 12px 6px 10px; }
.pods-name { font-weight: 600; }
.pods-sub { font-size: 11px; color: rgba(255, 255, 255, 0.62); }
.pods-rows { padding: 0 12px 2px 10px; }
.pods-row { min-height: 26px; }
.pods-level { color: rgba(255, 255, 255, 0.78); font-feature-settings: "tnum"; }
"""


def shown(widget, on):
    widget.set_no_show_all(not on)
    if on:
        widget.show_all()
    else:
        widget.hide()


def rounded(cr, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def centred_text(widget, cr, text, family, px, cx, cy, weight=Pango.Weight.NORMAL):
    """Draw text with the middle of its ink (not of its line box) on cx, cy."""
    font = Pango.FontDescription()
    font.set_family(family)
    font.set_absolute_size(px * Pango.SCALE)
    font.set_weight(weight)
    layout = widget.create_pango_layout(text)
    layout.set_font_description(font)
    ink, _logical = layout.get_extents()
    cr.move_to(cx - (ink.x + ink.width / 2) / Pango.SCALE,
               cy - (ink.y + ink.height / 2) / Pango.SCALE)
    PangoCairo.show_layout(cr, layout)


class Art(Gtk.DrawingArea):
    """A small fixed-size drawing; subclasses fill in paint()."""

    alpha = 1.0

    def __init__(self, width, height):
        super().__init__()
        self.set_size_request(width, height)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self.connect("draw", self._on_draw)

    def _on_draw(self, _area, cr):
        cr.push_group()
        self.paint(cr, self.get_allocated_width(), self.get_allocated_height())
        cr.pop_group_to_source()
        cr.paint_with_alpha(self.alpha)
        return False

    def paint(self, cr, w, h):
        pass


class Badge(Art):
    """The device's round badge: blue while connected, grey when not."""

    def __init__(self):
        super().__init__(BADGE, BADGE)
        self.on, self.glyph = False, GLYPH_PODS

    def set(self, on, glyph):
        self.on, self.glyph = on, glyph
        self.queue_draw()

    def paint(self, cr, w, h):
        cr.arc(w / 2, h / 2, BADGE / 2, 0, 2 * math.pi)
        cr.set_source_rgba(*(BLUE + (1,) if self.on else (1, 1, 1, 0.20)))
        cr.fill()
        cr.set_source_rgba(1, 1, 1, 1 if self.on else 0.85)
        centred_text(self, cr, self.glyph, "JetBrainsMono Nerd Font", 18, w / 2, h / 2)


class Mark(Art):
    """What a battery belongs to: L or R in a dot (as macOS marks the buds),
    both buds, or the case."""

    alpha = DIM

    def __init__(self, width=16):
        super().__init__(width, 16)
        self.kind = None

    def set(self, kind):
        self.kind = kind
        self.queue_draw()

    def paint(self, cr, w, h):
        cx, cy = w / 2, h / 2
        cr.set_source_rgba(1, 1, 1, 1)
        if self.kind in ("L", "R"):
            cr.arc(cx, cy, 7.5, 0, 2 * math.pi)
            cr.fill()
            cr.set_operator(cairo.OPERATOR_DEST_OUT)
            centred_text(self, cr, self.kind, "SF Pro Rounded", 10.5, cx, cy,
                         Pango.Weight.BOLD)
        elif self.kind == "buds":
            centred_text(self, cr, GLYPH_PODS, "JetBrainsMono Nerd Font", 16, cx, cy)
        elif self.kind == "case":
            cr.set_line_width(1.3)
            rounded(cr, cx - 6.85, cy - 5.85, 13.7, 11.7, 3.6)
            cr.stroke()
            cr.move_to(cx - 6.85, cy - 1.9)
            cr.line_to(cx + 6.85, cy - 1.9)
            cr.stroke()
            cr.arc(cx, cy + 1.6, 0.95, 0, 2 * math.pi)
            cr.fill()


class Battery(Art):
    """macOS's battery: a thin shell with the charge inside it, green with a
    bolt while charging, red when low."""

    BODY_W, BODY_H = 23.0, 11.5
    BOLT = ((0.595, 0.0), (0.0, 0.57), (0.43, 0.57), (0.33, 1.0), (1.0, 0.40), (0.55, 0.40))

    def __init__(self):
        super().__init__(27, 13)
        self.level, self.charging = None, False

    def set(self, level, charging):
        self.level, self.charging = level, charging
        self.queue_draw()

    def paint(self, cr, w, h):
        bw, bh = self.BODY_W, self.BODY_H
        x, y = 0.5, (h - bh) / 2
        cr.set_source_rgba(1, 1, 1, 0.45)
        cr.set_line_width(1)
        rounded(cr, x + 0.5, y + 0.5, bw - 1, bh - 1, 3.3)
        cr.stroke()
        cr.save()
        cr.rectangle(x + bw + 1, y, 3, bh)
        cr.clip()
        cr.arc(x + bw + 0.1, y + bh / 2, 2.5, 0, 2 * math.pi)
        cr.fill()
        cr.restore()
        if self.level is None:
            return
        if self.charging:
            cr.set_source_rgba(*GREEN, 1)
        elif self.level <= LOW:
            cr.set_source_rgba(*RED, 1)
        else:
            cr.set_source_rgba(1, 1, 1, 0.95)
        full = bw - 4
        rounded(cr, x + 2, y + 2, max(full * min(self.level, 100) / 100, 2.2), bh - 4, 1.7)
        cr.fill()
        if not self.charging:
            return
        bolt_h = 10.0
        bolt_w = bolt_h * 0.62
        ox, oy = x + (bw - bolt_w) / 2, y + (bh - bolt_h) / 2
        cr.new_path()
        for px, py in self.BOLT:
            cr.line_to(ox + px * bolt_w, oy + py * bolt_h)
        cr.close_path()
        cr.set_operator(cairo.OPERATOR_DEST_OUT)
        cr.set_source_rgba(0, 0, 0, 1)
        cr.set_line_width(2.4)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.stroke_preserve()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.set_source_rgba(1, 1, 1, 1)
        cr.fill()


class Level(Gtk.Box):
    """A battery the way macOS puts it at the end of a device's row: 94% [battery]."""

    def __init__(self):
        super().__init__(spacing=6)
        self.set_valign(Gtk.Align.CENTER)
        self.mark = Mark()
        shown(self.mark, False)
        self.value = glasspop.label("", "pods-level", 1.0)
        self.value.set_ellipsize(0)
        self.battery = Battery()
        for w in (self.mark, self.value, self.battery):
            self.pack_start(w, False, False, 0)

    def set(self, pod, mark=None):
        self.mark.set(mark)
        shown(self.mark, mark is not None)
        self.value.set_text(f"{pod['level']}%")
        self.battery.set(pod["level"], bool(pod.get("charging")))


class BatteryRow(Gtk.Box):
    """One battery of several: mark, what it is, and its level at the end."""

    def __init__(self):
        super().__init__(spacing=10)
        self.get_style_context().add_class("pods-row")
        self.mark = Mark(BADGE)
        self.text = glasspop.label()
        self.level = Level()
        self.pack_start(self.mark, False, False, 0)
        self.pack_start(self.text, True, True, 0)
        self.pack_end(self.level, False, False, 0)

    def set(self, mark, text, pod):
        self.mark.set(mark)
        self.text.set_text(text)
        self.level.set(pod)


def known(pod):
    """The pod if it reports a level, else None (unknown / not in reach)."""
    return pod if pod and isinstance(pod.get("level"), (int, float)) else None


def batteries(s):
    """[(mark, text, pod)]: the batteries to show for state s."""
    if not s.get("connected"):
        return []
    if known(s.get("headphone")):
        return [(None, "", s["headphone"])]
    left, right = known(s.get("left")), known(s.get("right"))
    found = []
    if (left and right and abs(left["level"] - right["level"]) <= SAME
            and bool(left.get("charging")) == bool(right.get("charging"))):
        found.append(("buds", "AirPods", min(left, right, key=lambda p: p["level"])))
    else:
        if left:
            found.append(("L", "Left", left))
        if right:
            found.append(("R", "Right", right))
    if known(s.get("case")):
        found.append(("case", "Case", s["case"]))
    return found


class AirPodsCard(glasspop.Popover):
    name = "airpods-card"
    width = 280
    side = "cursor"

    def build(self):
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)

        self.state, self.auto, self._hide_timer = {}, False, 0
        self.handover = False
        self.glyph = GLYPH_PODS

        head = Gtk.Box(spacing=10)
        head.get_style_context().add_class("pods-head")
        self.badge = Badge()
        head.pack_start(self.badge, False, False, 0)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text.set_valign(Gtk.Align.CENTER)
        self.title = glasspop.label("AirPods", "pods-name")
        self.sub = glasspop.label("", "pods-sub")
        self.sub.set_ellipsize(0)
        text.pack_start(self.title, False, False, 0)
        text.pack_start(self.sub, False, False, 0)
        head.pack_start(text, True, True, 0)
        self.inline = Level()
        head.pack_end(self.inline, False, False, 0)
        shown(self.inline, False)

        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.rows.pack_start(glasspop.separator(), False, False, 0)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.get_style_context().add_class("pods-rows")
        self.battery_rows = [BatteryRow() for _ in range(3)]
        for row in self.battery_rows:
            body.pack_start(row, False, False, 0)
        self.rows.pack_start(body, False, False, 0)

        self.card.pack_start(head, False, False, 0)
        self.card.pack_start(self.rows, False, False, 0)

        self.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.connect("enter-notify-event", self._on_enter)
        self.connect("leave-notify-event", self._on_leave)

        self._watch()
        self._load(popup=False)

    def _watch(self):
        os.makedirs(STATE_DIR, exist_ok=True)
        self.monitor = Gio.File.new_for_path(STATE_DIR).monitor_directory(
            Gio.FileMonitorFlags.WATCH_MOVES, None)
        self.monitor.connect("changed", self._on_changed)
        self._pending = 0

    def _on_changed(self, _mon, file, other, _event):
        names = {f.get_basename() for f in (file, other) if f is not None}
        if STATE_FILE in names and not self._pending:
            self._pending = GLib.timeout_add(40, self._reload)

    def _reload(self):
        self._pending = 0
        self._load(popup=True)
        return False

    def _load(self, popup):
        try:
            with open(os.path.join(STATE_DIR, STATE_FILE)) as f:
                state = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(state, dict):
            return
        was_connected = self.state.get("connected", False)
        was_here = self.state.get("audio_here")
        was_refused = self.state.get("refused_at")
        self.state = state
        if state.get("audio_here") is not True and self.handover == MOVED_HERE:
            self.handover = False
        if state.get("audio_here") is True and self.handover == REFUSED:
            self.handover = False
        self.render()
        if not popup or not state.get("connected"):
            return
        if not was_connected:
            self.auto_open()
        elif was_here is False and state.get("audio_here") is True:
            self.auto_open(handover=MOVED_HERE)
        elif state.get("refused_at") and state.get("refused_at") != was_refused:
            self.auto_open(handover=REFUSED)

    def render(self):
        s = self.state
        connected = bool(s.get("connected"))
        self.title.set_text(s.get("name") or "AirPods")
        if connected:
            self.glyph = GLYPH_MAX if s.get("headphone") else GLYPH_PODS
        self.badge.set(connected, self.glyph)
        if not connected:
            self.sub.set_text("Not Connected")
        elif self.handover:
            self.sub.set_text(self.handover)
        else:
            self.sub.set_text(MODES.get(s.get("listening_mode"), "Connected"))

        found = batteries(s)
        compact = len(found) == 1
        shown(self.inline, compact)
        if compact:
            mark, _text, pod = found[0]
            self.inline.set(pod, mark if mark in ("L", "R", "case") else None)
        shown(self.rows, len(found) > 1)
        for i, row in enumerate(self.battery_rows):
            on = len(found) > 1 and i < len(found)
            if on:
                row.set(*found[i])
            shown(row, on)
        self.fit()

    def refresh(self):
        self.render()

    def auto_open(self, handover=False):
        """Show without taking the keyboard or clicks; hide again by itself."""
        if self.shown and not self.auto:
            return
        self.handover = handover
        if self.shown:
            self.render()
            if self._hide_timer:
                self._arm_hide()
            return
        self.auto = True
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.NONE)
        _x, mon_w = glasspop.pointer_on_monitor()
        self.render()
        width = max(self.width, self.get_preferred_width()[0])
        LayerShell.set_margin(self, LayerShell.Edge.LEFT, mon_w - width - glasspop.EDGE)
        self.show()
        self.shown = True
        self._arm_hide()

    def open(self):
        self._cancel_hide()
        self.auto = self.handover = False
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.EXCLUSIVE)
        super().open()

    def toggle(self):
        if self.shown and self.auto:
            self._cancel_hide()
            self.auto = False
            if self.handover:
                self.handover = False
                self.render()
            LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.EXCLUSIVE)
            self.backdrop.show()
            return True
        return super().toggle()

    def _on_enter(self, _w, event):
        if event.detail != Gdk.NotifyType.INFERIOR:
            self._cancel_hide()
        return False

    def _on_leave(self, _w, event):
        if self.auto and event.detail != Gdk.NotifyType.INFERIOR:
            self._arm_hide()
        return False

    def close(self):
        self._cancel_hide()
        self.auto = self.handover = False
        super().close()

    def _arm_hide(self):
        self._cancel_hide()
        self._hide_timer = GLib.timeout_add(AUTO_HIDE_MS, self._auto_hide)

    def _cancel_hide(self):
        if self._hide_timer:
            GLib.source_remove(self._hide_timer)
            self._hide_timer = 0

    def _auto_hide(self):
        self._hide_timer = 0
        if self.auto:
            self.close()
        return False


if __name__ == "__main__":
    glasspop.run(AirPodsCard)
