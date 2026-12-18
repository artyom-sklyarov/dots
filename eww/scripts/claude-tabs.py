#!/usr/bin/env python3
"""Liquid-glass footers inside every window, with live status for Claude Code.

Every window (bar tiny popups) gets a gtk-layer-shell strip (namespace
"claude-tabs", glassed by hyprglass like the eww bar) inside its bottom edge:
app icon, window title, app name. kitty reserves 24px of padding for it in
kitty.conf; other apps just have their bottom 22px covered.

Kitty windows running `claude` get a status footer instead:

    ╭──────────────────────────────────╮
    │ > _                              │
    │ ⏵⏵ auto mode on                  │
    │ ✳ Image fix and testing…  giftbot │
    ╰──────────────────────────────────╯

The icon spins while Claude works, sits dim while it's idle, and the strip
turns amber when Claude is waiting on you. State comes from the files Claude
Code keeps in ~/.claude/sessions/<pid>.json, so no hooks needed.

Needs `window_padding_width 0 0 18 0` in kitty.conf (18pt = FOOTER_ROOM px),
otherwise the footer covers the terminal's last line.

A footer behaves like part of its window: where a floating window is stacked
above it, that part of the footer is cut away (layer surfaces can't sit between
windows, so the daemon clips them by hand).

Click a footer to focus its window. Autostarted from hyprland.lua; starting it
again replaces the running instance.
"""
import os

os.environ["GTK_THEME"] = "adw-gtk3-dark"

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, Gio, GLib, Gtk, GtkLayerShell, Pango

import cairo
import json
import re
import signal
import socket
import subprocess
import threading
import time
import unicodedata

NAMESPACE = "claude-tabs"
TERMINALS = {"kitty"}
APP_INFO = {
    "kitty": ("󰆍", "kitty"),
    "helium": ("󰖟", "Helium"),
    "blueman-manager": ("󰂯", "Bluetooth"),
    "com.saivert.pwvucontrol": ("󰕾", "Volume"),
    "pavucontrol": ("󰕾", "Volume"),
}
DEFAULT_ICON = "\uf2d0"
SKIP_CLASSES = {"", "hyprland-overview"}
SKIP_CLASS_RE = re.compile(r"telegram|spotify|gwenview|dolphin|zenity", re.I)
MIN_W, MIN_H = 240, 120
FOOTER_ROOM = 24
FOOTER_H = 22
MIN_META_W = 260
POLL_MS = 1000
DRAG_POLL_MS = 100
SPIN_MS = 140
SPINNER = ["·", "✢", "✳", "✶", "✻", "✽", "✻", "✶", "✳", "✢"]
IDLE_ICON = "✻"

SESS_DIR = os.path.expanduser("~/.claude/sessions")
RUNTIME = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
PIDFILE = os.path.join(RUNTIME, "claude-tabs.pid")
QUIET_EVENTS = {"activelayout", "urgent", "bell", "screencast", "screencastv2"}
TITLE_NOISE = re.compile(r"^[⠀-⣿✳✶✻✽✢·*]+\s*")
RANK = {"waiting": 3, "busy": 2, "idle": 1}

CSS = """
* {{ all: unset; }}
window {{ background-color: transparent; }}
.footer {{
    font-family: "SF Pro Text", "JetBrainsMono Nerd Font", sans-serif;
    font-size: 12px;
    color: #ffffff;
    background-color: rgba(255, 255, 255, 0.05);
    /* The focus highlight is a second layer that slides in and out sideways:
       from-left / from-right pick the edge it is anchored to, none = the middle. */
    background-image: linear-gradient(rgba(255, 255, 255, 0.06), rgba(255, 255, 255, 0.06));
    background-repeat: no-repeat;
    background-position: center;
    background-size: 0% 100%;
    transition: background-size 260ms cubic-bezier(0.22, 1, 0.36, 1);
    border-top: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 0 0 {radius}px {radius}px;
    padding: 0 12px 0 10px;
}}
.footer.from-left {{ background-position: left; }}
.footer.from-right {{ background-position: right; }}
.footer.active {{ background-size: 100% 100%; }}
.footer.waiting {{
    background-color: rgba(245, 192, 101, 0.16);
    border-top-color: rgba(245, 192, 101, 0.5);
}}
.icon {{ font-size: 13px; min-width: 14px; }}
.icon.busy {{ color: #d97757; }}
.icon.idle {{ color: rgba(255, 255, 255, 0.4); }}
.icon.waiting {{ color: #f5c065; }}
.icon.app {{ color: rgba(255, 255, 255, 0.7); }}
.meta {{ color: rgba(255, 255, 255, 0.5); }}
.meta.waiting {{ color: #f5c065; }}
"""



def hypr_dir():
    base = os.path.join(RUNTIME, "hypr")
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if sig and os.path.exists(os.path.join(base, sig, ".socket.sock")):
        return os.path.join(base, sig)
    try:
        dirs = [os.path.join(base, d) for d in os.listdir(base)]
    except OSError:
        return None
    dirs = [d for d in dirs if os.path.exists(os.path.join(d, ".socket.sock"))]
    return max(dirs, key=os.path.getmtime) if dirs else None


def hypr(cmd):
    d = hypr_dir()
    if not d:
        raise OSError("Hyprland socket not found")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(2)
        s.connect(os.path.join(d, ".socket.sock"))
        s.sendall(cmd.encode())
        buf = bytearray()
        while chunk := s.recv(65536):
            buf += chunk
    return buf.decode("utf-8", "replace")


def hypr_json(cmd):
    return json.loads(hypr(f"j/{cmd}"))


def int_option(name, fallback):
    try:
        return int(hypr_json(f"getoption {name}").get("int", fallback))
    except (OSError, ValueError):
        return fallback



def proc_stat(pid):
    """(ppid, starttime) of a process, or None if it's gone."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            s = f.read()
    except OSError:
        return None
    rest = s[s.rindex(")") + 2:].split()
    return int(rest[1]), rest[19]


def session_state(d):
    if d.get("waitingFor") or d.get("status") == "waiting":
        return "waiting"
    if d.get("status") in ("busy", "shell"):
        return "busy"
    return "idle"


class Sessions:
    def __init__(self):
        self.cache = {}

    def by_window(self, window_pids):
        """{window pid: (state, session dict)}, most urgent session per window."""
        best = {}
        seen = set()
        try:
            names = os.listdir(SESS_DIR)
        except OSError:
            return {}
        for name in names:
            if not name.endswith(".json"):
                continue
            path = os.path.join(SESS_DIR, name)
            seen.add(path)
            try:
                mtime = os.stat(path).st_mtime_ns
            except OSError:
                continue
            hit = self.cache.get(path)
            if hit and hit[0] == mtime:
                d = hit[1]
            else:
                try:
                    with open(path) as f:
                        d = json.load(f)
                except (OSError, ValueError):
                    continue
                self.cache[path] = (mtime, d)
            if d.get("kind", "interactive") != "interactive":
                continue
            pid = d.get("pid")
            st = proc_stat(pid) if isinstance(pid, int) else None
            if not st or (d.get("procStart") and str(d["procStart"]) != st[1]):
                continue
            win = self.owner(st[0], window_pids)
            if win is None:
                continue
            state = session_state(d)
            key = (RANK[state], d.get("statusUpdatedAt") or 0)
            if win not in best or key > best[win][0]:
                best[win] = (key, state, d)
        for p in set(self.cache) - seen:
            del self.cache[p]
        return {w: (state, d) for w, (_, state, d) in best.items()}

    @staticmethod
    def owner(pid, window_pids):
        """Walk up the process tree until we hit a window's pid."""
        for _ in range(16):
            if pid in window_pids:
                return pid
            if pid <= 1:
                return None
            st = proc_stat(pid)
            if not st:
                return None
            pid = st[0]
        return None



def set_class(widget, name, on):
    ctx = widget.get_style_context()
    (ctx.add_class if on else ctx.remove_class)(name)


class Footer:
    def __init__(self, addr):
        self.addr = addr
        self.last = None
        self.monitor = None
        self.state = None
        self.shown = False
        self.active = False
        self.clip = None

        w = self.win = Gtk.Window()
        GtkLayerShell.init_for_window(w)
        GtkLayerShell.set_namespace(w, NAMESPACE)
        GtkLayerShell.set_layer(w, GtkLayerShell.Layer.TOP)
        GtkLayerShell.set_anchor(w, GtkLayerShell.Edge.TOP, True)
        GtkLayerShell.set_anchor(w, GtkLayerShell.Edge.LEFT, True)
        GtkLayerShell.set_exclusive_zone(w, -1)
        GtkLayerShell.set_keyboard_mode(w, GtkLayerShell.KeyboardMode.NONE)
        visual = w.get_screen().get_rgba_visual()
        if visual:
            w.set_visual(visual)
        w.set_app_paintable(True)
        w.connect("draw", self.on_draw)

        ev = Gtk.EventBox()
        ev.set_visible_window(False)
        ev.connect("button-press-event", self.on_click)

        box = self.box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        box.get_style_context().add_class("footer")

        self.icon = Gtk.Label(label=IDLE_ICON)
        self.icon.get_style_context().add_class("icon")

        self.title = Gtk.Label()
        self.title.set_ellipsize(Pango.EllipsizeMode.END)
        self.title.set_xalign(0)
        self.title.set_hexpand(True)
        self.title.get_style_context().add_class("title")

        self.meta = Gtk.Label()
        self.meta.get_style_context().add_class("meta")

        box.pack_start(self.icon, False, False, 0)
        box.pack_start(self.title, True, True, 0)
        box.pack_end(self.meta, False, False, 0)
        ev.add(box)
        w.add(ev)

    def on_click(self, _widget, _event):
        subprocess.Popen(
            ["hyprctl", "dispatch", f'hl.dsp.focus({{ window = "address:{self.addr}" }})'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True

    def on_draw(self, _widget, cr):
        if self.clip is not None:
            Gdk.cairo_region(cr, self.clip)
            cr.clip()
        return False

    def update(self, gmon, x, y, width, icon, title, meta, state, active, holes=(), anchor=None):
        """holes: (x, y, w, h) rects in footer coordinates lying under other windows.
        anchor: "left"/"right", the edge the focus highlight slides from or to."""
        key = (gmon, x, y, width, icon, title, meta, state, active, holes)
        if key == self.last and self.shown:
            return
        clip = None
        if holes:
            clip = cairo.Region(cairo.RectangleInt(0, 0, width, FOOTER_H))
            for hole in holes:
                clip.subtract(cairo.RectangleInt(*hole))
            if clip.is_empty():
                self.hide()
                return
        self.last = key
        w = self.win
        if gmon is not None and gmon != self.monitor:
            GtkLayerShell.set_monitor(w, gmon)
            self.monitor = gmon
        GtkLayerShell.set_margin(w, GtkLayerShell.Edge.LEFT, x)
        GtkLayerShell.set_margin(w, GtkLayerShell.Edge.TOP, y)

        if active != self.active:
            set_class(self.box, "from-left", anchor == "left")
            set_class(self.box, "from-right", anchor == "right")
            self.active = active
        set_class(self.box, "active", active)
        set_class(self.box, "waiting", state == "waiting")
        for s in (*RANK, "app"):
            set_class(self.icon, s, s == state)
        set_class(self.meta, "waiting", state == "waiting")
        if state != "busy":
            self.icon.set_text(icon)
        self.state = state

        self.title.set_text(title)
        self.meta.set_text(meta)
        self.box.set_size_request(width, FOOTER_H)
        if not self.shown:
            w.show_all()
            self.shown = True
        self.meta.set_visible(bool(meta) and width >= MIN_META_W)
        w.resize(1, 1)
        self.clip = clip
        w.input_shape_combine_region(clip)
        w.queue_draw()

    def hide(self):
        if self.shown:
            self.win.hide()
            self.shown = False

    def destroy(self):
        self.win.destroy()



class App:
    def __init__(self):
        self.footers = {}
        self.sessions = Sessions()
        self.pending = False
        self.settle_id = 0
        self.spin_i = 0
        self.floating = False
        self.focused = None
        self.css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        self.read_options()

        try:
            self.file_mon = Gio.File.new_for_path(SESS_DIR).monitor_directory(
                Gio.FileMonitorFlags.NONE, None)
            self.file_mon.connect("changed", lambda *_: self.kick())
        except GLib.Error:
            self.file_mon = None

        GLib.timeout_add(POLL_MS, self.poll)
        GLib.timeout_add(SPIN_MS, self.spin)
        threading.Thread(target=self.listen, daemon=True).start()
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self.quit)
        self.refresh()

    def read_options(self):
        self.css.load_from_data(
            CSS.format(radius=int_option("decoration:rounding", 8)).encode())
        self.border = int_option("general:border_size", 2)


    def listen(self):
        while True:
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.connect(os.path.join(hypr_dir(), ".socket2.sock"))
                    GLib.idle_add(self.kick, "connected")
                    for line in s.makefile("r", encoding="utf-8", errors="replace"):
                        ev = line.split(">>", 1)[0]
                        if ev not in QUIET_EVENTS:
                            GLib.idle_add(self.kick, ev)
            except (OSError, TypeError):
                pass
            time.sleep(1)

    def kick(self, ev=None):
        if ev == "configreloaded":
            self.read_options()
        if not self.pending:
            self.pending = True
            GLib.timeout_add(30, self._refresh_now)
        if self.settle_id:
            GLib.source_remove(self.settle_id)
        self.settle_id = GLib.timeout_add(400, self._refresh_settled)
        return False

    def _refresh_now(self):
        self.pending = False
        self.refresh()
        return False

    def _refresh_settled(self):
        self.settle_id = 0
        self.refresh()
        return False

    def poll(self):
        self.refresh()
        GLib.timeout_add(DRAG_POLL_MS if self.floating else POLL_MS, self.poll)
        return False

    def spin(self):
        self.spin_i = (self.spin_i + 1) % len(SPINNER)
        for f in self.footers.values():
            if f.shown and f.state == "busy":
                f.icon.set_text(SPINNER[self.spin_i])
        return True


    @staticmethod
    def gdk_monitor(m):
        disp = Gdk.Display.get_default()
        mons = [disp.get_monitor(i) for i in range(disp.get_n_monitors())]
        for gm in mons:
            g = gm.get_geometry()
            if g.x == m["x"] and g.y == m["y"]:
                return gm
        for gm in mons:
            if gm.get_model() and gm.get_model() == m.get("model"):
                return gm
        return mons[0] if mons else None

    @staticmethod
    def visible(c, m, ws):
        if not c.get("mapped", True) or c.get("hidden"):
            return False
        if m.get("disabled") or m.get("dpmsStatus") is False:
            return False
        name = c["workspace"].get("name", "")
        special = (m.get("specialWorkspace") or {}).get("name") or ""
        if name.startswith("special:"):
            on_screen = name == special
        else:
            on_screen = not special and name == (m.get("activeWorkspace") or {}).get("name")
        return on_screen and not ws.get("hasfullscreen")

    @staticmethod
    def label(c, sessions):
        """(icon, title, meta, state) for a window that gets a footer, else None."""
        cls = c.get("class") or ""
        w, h = c.get("size") or (0, 0)
        if cls in SKIP_CLASSES or SKIP_CLASS_RE.search(cls) or w < MIN_W or h < MIN_H:
            return None
        hit = sessions.get(c.get("pid")) if cls in TERMINALS else None
        if not hit:
            icon, name = APP_INFO.get(cls, (DEFAULT_ICON, cls.rsplit(".", 1)[-1].capitalize()))
            title = "".join(ch for ch in c.get("title", "") if unicodedata.category(ch) != "Cf")
            title = re.sub(rf"\s+[-–—]\s+{re.escape(name)}$", "", title, flags=re.I).strip()
            return icon, title or name, name, "app"
        state, sess = hit
        title = TITLE_NOISE.sub("", c.get("title", "")).strip() or "claude"
        if state == "waiting":
            meta = "needs you"
        else:
            cwd = sess.get("cwd") or ""
            meta = "~" if cwd == os.path.expanduser("~") else os.path.basename(cwd)
        return IDLE_ICON, title, meta, state

    def holes(self, z, c, stack):
        """Parts of c's footer lying under windows stacked above it, in footer coordinates."""
        (ax, ay), (sw, sh) = c["at"], c["size"]
        fy = ay + sh - FOOTER_H
        b = self.border
        out = []
        for oz, o in stack:
            if oz <= z or not o.get("floating"):
                continue
            (ox, oy), (ow, oh) = o["at"], o["size"]
            x0, x1 = max(ox - b, ax), min(ox + ow + b, ax + sw)
            y0, y1 = max(oy - b, fy), min(oy + oh + b, fy + FOOTER_H)
            if x0 < x1 and y0 < y1:
                out.append((int(x0 - ax), int(y0 - fy), int(x1 - x0), int(y1 - y0)))
        return tuple(sorted(out))

    def refresh(self):
        try:
            clients = hypr_json("clients")
            monitors = {m.get("id"): m for m in hypr_json("monitors")}
            workspaces = {w.get("name"): w for w in hypr_json("workspaces")}
        except (OSError, ValueError):
            return
        sessions = self.sessions.by_window(
            {c["pid"] for c in clients if c.get("class") in TERMINALS and c.get("pid", -1) > 0})

        stack = {}
        for i, c in enumerate(clients):
            m = monitors.get(c.get("monitor"))
            ws = workspaces.get((c.get("workspace") or {}).get("name"), {})
            if m and self.visible(c, m, ws):
                stack[c["address"]] = ((bool(c.get("pinned")), bool(c.get("floating")), i), c)
        self.floating = any(c.get("floating") for _, c in stack.values())

        focused = next((a for a, (_, c) in stack.items() if c.get("focusHistoryID") == 0), None)
        anchors = {}
        if focused != self.focused:
            old, new = stack.get(self.focused), stack.get(focused)
            if old and new:
                ox = old[1]["at"][0] + old[1]["size"][0] / 2
                nx = new[1]["at"][0] + new[1]["size"][0] / 2
                if abs(nx - ox) >= 1:
                    anchors[self.focused] = "right" if nx > ox else "left"
                    anchors[focused] = "left" if nx > ox else "right"
            self.focused = focused

        seen = set()
        for c in clients:
            label = self.label(c, sessions)
            if label is None:
                continue
            icon, title, meta, state = label
            addr = c["address"]
            seen.add(addr)
            footer = self.footers.get(addr)
            if footer is None:
                footer = self.footers[addr] = Footer(addr)
            if addr not in stack:
                footer.hide()
                continue
            z = stack[addr][0]
            m = monitors[c["monitor"]]

            (ax, ay), (sw, sh) = c["at"], c["size"]
            x = int(ax - m["x"])
            y = int(ay + sh - FOOTER_H - m["y"])

            footer.update(self.gdk_monitor(m), x, y, int(sw), icon, title, meta, state,
                          c.get("focusHistoryID") == 0, self.holes(z, c, stack.values()),
                          anchors.get(addr))

        for addr in set(self.footers) - seen:
            self.footers.pop(addr).destroy()

    def quit(self):
        try:
            with open(PIDFILE) as f:
                if f.read().strip() == str(os.getpid()):
                    os.unlink(PIDFILE)
        except OSError:
            pass
        Gtk.main_quit()
        return False


def replace_running_instance():
    try:
        with open(PIDFILE) as f:
            old = int(f.read().strip())
        with open(f"/proc/{old}/cmdline", "rb") as f:
            if old != os.getpid() and b"claude-tabs" in f.read():
                os.kill(old, signal.SIGTERM)
                for _ in range(40):
                    if not os.path.exists(f"/proc/{old}"):
                        break
                    time.sleep(0.05)
    except (OSError, ValueError):
        pass
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))


if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    replace_running_instance()
    App()
    Gtk.main()
