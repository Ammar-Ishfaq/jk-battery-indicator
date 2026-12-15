#!/usr/bin/env python3
"""JK BMS battery percentage in the top bar; click for details."""
import ctypes
import signal
import subprocess
import sys
import time

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Notify", "0.7")
from gi.repository import Gio, GLib, Gtk, Notify

import config
from alerts import Alerts
from jkbms import JkClient
from picker import Picker

APP_ID = "local.jkbatteryindicator"
REDRAW_S = 2
LOST_S = 60


class Indicator:
    """The few libayatana-appindicator calls needed (no Python binding here)."""

    def __init__(self, ident, icon, menu):
        for name in ("libayatana-appindicator3.so.1", "libappindicator3.so.1"):
            try:
                lib = ctypes.CDLL(name)
                break
            except OSError:
                continue
        else:
            sys.exit("Missing library: install libayatana-appindicator3-1")
        p, s = ctypes.c_void_p, ctypes.c_char_p
        lib.app_indicator_new.argtypes = [s, s, ctypes.c_int]
        lib.app_indicator_new.restype = p
        for name, args in (("status", [p, ctypes.c_int]), ("menu", [p, p]),
                           ("label", [p, s, s]), ("icon_full", [p, s, s]),
                           ("title", [p, s])):
            fn = getattr(lib, "app_indicator_set_" + name)
            fn.argtypes, fn.restype = args, None
        self.lib = lib
        self.ptr = lib.app_indicator_new(ident.encode(), icon.encode(), 1)  # hardware
        lib.app_indicator_set_title(self.ptr, b"JK battery")
        lib.app_indicator_set_menu(self.ptr, hash(menu))  # hash() is the GObject pointer
        lib.app_indicator_set_status(self.ptr, 1)  # active

    def show(self, icon, label):
        self.lib.app_indicator_set_icon_full(self.ptr, icon.encode(), b"Battery")
        self.lib.app_indicator_set_label(self.ptr, label.encode(), b"100%")


def flow(current):
    if current > 0.1:
        return "Charging"
    return "Discharging" if current < -0.1 else "Idle"


def icon_for(soc, current):
    level = min(100, max(0, round(soc / 10) * 10))
    if current > 0.1:
        return ("battery-level-100-charged-symbolic" if level == 100
                else f"battery-level-{level}-charging-symbolic")
    return f"battery-level-{level}-symbolic"


def detail_lines(d):
    state = flow(d["current"])
    lines = [f"{d['soc']}%  ·  {state}",
             f"{d['voltage']:.2f} V   {abs(d['current']):.1f} A   {abs(d['power']):.0f} W",
             f"{d['remaining_ah']:.1f} of {d['capacity_ah']:.0f} Ah   ·   {d['cycles']} cycles"]
    hours = None
    if d["current"] > 0.5:
        hours, what = (d["capacity_ah"] - d["remaining_ah"]) / d["current"], "until full"
    elif d["current"] < -0.5:
        hours, what = d["remaining_ah"] / -d["current"], "left"
    if hours and 0 < hours < 100:
        m = round(hours * 60)
        lines.append(f"About {m // 60} h {m % 60:02d} min {what} at this rate")
    lines.append("Temperature: " + ", ".join(f"{k} {t:.0f} °C" for k, t in d["temps"].items()))
    off = [n for n, k in (("charging", "charge_on"), ("discharging", "discharge_on")) if not d[k]]
    if off:
        lines.append("Switched off in BMS: " + " and ".join(off))
    if d["alarms"]:
        lines.append(f"BMS alarm code 0x{d['alarms']:04X}")
    return lines


def cell_lines(d):
    lines = [f"Cell gap {d['delta']:.3f} V" + ("  ·  balancing" if d["balancing"] else "")]
    return lines + [f"Cell {n}:  {v:.3f} V" for n, v in d["cells"]]


class Widget(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)
        self.client = self.picker = None

    def do_activate(self):
        if self.client:  # started a second time: the first one keeps running
            if not self.client.address:
                self.choose()
            return
        self.hold()
        Notify.init("JK battery")
        self.config = config.load()
        self.alerts = Alerts(self.config.get("limits"))
        self.drawn = 0
        self.lost_since = None
        self.seen = False

        self.menu = Gtk.Menu()
        self.details = [self._item() for _ in range(7)]
        self.menu.append(Gtk.SeparatorMenuItem())
        self.cells = [self._item() for _ in range(33)]
        self.menu.append(Gtk.SeparatorMenuItem())
        self.bt_item = self._item("Turn on Bluetooth", self._bluetooth_on)
        self.pause_item = self._item("Disconnect (to use phone app)", self._toggle)
        self._item("Choose battery…", self.choose)
        self._item("Quit", lambda *_: self.stop())
        self.menu.show_all()
        self.bar = Indicator("jk-battery", "battery-missing-symbolic", self.menu)

        self.client = JkClient(self.config.get("address"), self.on_state, self.on_data)
        if not self.client.address:
            self.choose()
        GLib.timeout_add_seconds(5, self._check_lost)
        for sig in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self.stop)

    def _item(self, text="", action=None):
        item = Gtk.MenuItem(label=text)
        if action:
            item.connect("activate", action)
        self.menu.append(item)
        return item

    @staticmethod
    def _fill(items, lines):
        for i, item in enumerate(items):
            text = lines[i] if i < len(lines) else ""
            if item.get_label() != text:
                item.set_label(text)
            item.set_visible(bool(text))

    def on_state(self, state, text):
        print(state, text, flush=True)
        self.bt_item.set_visible(state == "off")
        self.pause_item.set_visible(state != "setup")
        if self.picker:
            self.picker.set_status(text)
        self.pause_item.set_label("Connect to battery" if state == "paused"
                                  else "Disconnect (to use phone app)")
        if state == "connected":
            self.lost_since = None
            self.drawn = 0
            return
        # Never leave an old percentage on screen.
        self.bar.show("battery-missing-symbolic", "--%")
        self._fill(self.details, [text])
        self._fill(self.cells, [])
        if state == "paused":
            self.lost_since = None
        elif self.seen and self.lost_since is None:
            self.lost_since = time.monotonic()

    def on_data(self, d):
        self.seen = True
        for title, text in self.alerts.check(d):
            self.notify_user(title, text)
        if time.monotonic() - self.drawn < REDRAW_S:
            return
        self.drawn = time.monotonic()
        self.bar.show(icon_for(d["soc"], d["current"]), f"{d['soc']}%")
        self._fill(self.details, detail_lines(d))
        self._fill(self.cells, cell_lines(d))

    def choose(self, *_):
        if self.picker:
            self.picker.present()
            return
        self.seen = False  # a deliberate disconnect, not a lost battery
        self.lost_since = None
        self.client.browse()
        self.picker = Picker(self.client.candidates, self._chosen)

    def _chosen(self, address):
        self.picker = None
        if address:
            self.config["address"] = address
            config.save(self.config)
            self.alerts.active.clear()
        self.client.stop_browsing(address)

    def _check_lost(self):
        if self.lost_since and time.monotonic() - self.lost_since > LOST_S:
            self.lost_since = None
            self.seen = False  # warn once per loss
            self.notify_user("Battery connection lost",
                             "No readings for over a minute. The percentage is unknown.")
        return True

    def notify_user(self, title, text):
        print("notify:", title, text, flush=True)
        try:
            Notify.Notification.new(title, text, "battery-caution").show()
        except GLib.Error as e:
            print("notification failed:", e.message, flush=True)

    def _toggle(self, *_):
        self.client.resume() if self.client.paused else self.client.pause()

    def _bluetooth_on(self, *_):
        subprocess.run(["rfkill", "unblock", "bluetooth"], check=False)
        GLib.timeout_add_seconds(
            2, lambda: subprocess.Popen(["bluetoothctl", "power", "on"]) and False)

    def stop(self, *_):
        self.client.close()
        self.quit()
        return False


if __name__ == "__main__":
    sys.exit(Widget().run())
