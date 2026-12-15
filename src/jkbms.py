"""Read-only JK BMS client over Bluetooth LE (BlueZ D-Bus + GLib main loop).

Only two requests are ever sent: 0x97 (device info) and 0x96 (cell info).
No settings or switch commands exist in this file, on purpose.

Frame layout facts come from https://github.com/syssi/esphome-jk-bms
"""
import struct
import time

from gi.repository import Gio, GLib

BLUEZ = "org.bluez"
SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
JK_MANUFACTURER = 0x0B65
CHAR = "0000ffe1-0000-1000-8000-00805f9b34fb"
HEADER = b"\x55\xaa\xeb\x90"
FRAME_LEN = 300
CMD_CELL_INFO = 0x96
CMD_DEVICE_INFO = 0x97
STALE_S = 20
RETRY_S = 5
CONNECT_TIMEOUT_S = 40


def request(cmd):
    if cmd not in (CMD_CELL_INFO, CMD_DEVICE_INFO):
        raise ValueError("read-only client: command not allowed")
    body = b"\xaa\x55\x90\xeb" + bytes([cmd]) + bytes(14)
    return body + bytes([sum(body) & 0xFF])


class Assembler:
    """Joins notification chunks into checksum-verified 300-byte frames."""

    def __init__(self):
        self.buf = bytearray()

    def feed(self, chunk):
        self.buf += chunk
        frames = []
        while True:
            start = self.buf.find(HEADER)
            if start < 0:
                del self.buf[:-3]  # keep a possibly split header
                return frames
            del self.buf[:start]
            if len(self.buf) < FRAME_LEN:
                return frames
            frame = bytes(self.buf[:FRAME_LEN])
            if sum(frame[:-1]) & 0xFF == frame[-1]:
                frames.append(frame)
                del self.buf[:FRAME_LEN]
            else:
                del self.buf[:4]  # lost a chunk: resync on the next header


def _text(raw):
    return raw.split(b"\0")[0].decode("ascii", "replace").strip()


def parse_device_info(f):
    # Passcodes also live in this frame; they are deliberately not read.
    return {"model": _text(f[6:22]), "hw": _text(f[22:30]),
            "sw": _text(f[30:38]), "name": _text(f[46:62])}


def is_32s(info):
    """Hardware 11 and newer uses the 32-cell layout."""
    digits = ""
    for c in info["hw"].lstrip("Vv"):
        if not c.isdigit():
            break
        digits += c
    return bool(digits) and int(digits) >= 11


def parse_cell_info(f, wide):
    def get(fmt, pos):
        return struct.unpack_from("<" + fmt, f, pos)[0]

    o = 32 if wide else 0
    mask = get("I", 70 if wide else 54)
    cells = [(i + 1, get("H", 6 + 2 * i) / 1000)
             for i in range(32 if wide else 24) if mask >> i & 1]
    volts = [v for _, v in cells]
    temps = {"Battery 1": get("h", 130 + o) / 10,
             "Battery 2": get("h", 132 + o) / 10,
             "MOSFET": get("h", 112 + o if wide else 134) / 10}
    voltage = get("I", 118 + o) / 1000
    current = get("i", 126 + o) / 1000  # + charging, - discharging
    return {
        "cells": cells,
        "delta": max(volts) - min(volts) if volts else 0.0,
        "voltage": voltage,
        "current": current,
        "power": voltage * current,
        # -200 C and similar mean "no sensor fitted"
        "temps": {k: t for k, t in temps.items() if -60 < t < 200},
        "alarms": get("H", 134 + o if wide else 136),
        "balancing": f[140 + o] != 0,
        "soc": f[141 + o],
        "remaining_ah": get("I", 142 + o) / 1000,
        "capacity_ah": get("I", 146 + o) / 1000,
        "cycles": get("I", 150 + o),
        "charge_on": bool(f[166 + o]),
        "discharge_on": bool(f[167 + o]),
    }


def plausible(d):
    """False when the numbers show this BMS uses a layout we do not know."""
    total = sum(v for _, v in d["cells"])
    return (bool(d["cells"]) and d["soc"] <= 100
            and all(v < 5 for _, v in d["cells"])
            and abs(total - d["voltage"]) <= 0.5 + 0.1 * total)


class JkClient:
    """Keeps a connection alive. Callbacks run on the GLib main loop.

    on_state(state, text): state is off | searching | connecting | connected | paused |
                           setup | unsupported
    on_data(dict)
    """

    def __init__(self, address, on_state, on_data):
        self.address = address.upper() if address else None
        self.browsing = False
        self.on_state, self.on_data = on_state, on_data
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        self.info = None
        self.state = None
        self.dev = self.char = self.adapter = None
        self.scanning = False
        self.paused = False
        self.busy_since = None
        self.last_rx = 0
        self.asm = Assembler()
        self.next_try = 0
        self.bus.signal_subscribe(
            BLUEZ, "org.freedesktop.DBus.Properties", "PropertiesChanged",
            None, None, Gio.DBusSignalFlags.NONE, self._changed)
        GLib.timeout_add(1000, self._tick)

    # --- D-Bus helpers
    def _call(self, path, iface, method, args=None, done=None, timeout=30000):
        def finish(bus, res):
            err = None
            try:
                bus.call_finish(res)
            except GLib.Error as e:
                err = e.message
            if done:
                done(err)
        self.bus.call(BLUEZ, path, iface, method, args, None,
                      Gio.DBusCallFlags.NONE, timeout, None, finish)

    def _objects(self):
        try:
            return self.bus.call_sync(
                BLUEZ, "/", "org.freedesktop.DBus.ObjectManager",
                "GetManagedObjects", None, None, Gio.DBusCallFlags.NONE,
                3000, None).unpack()[0]
        except GLib.Error:
            return {}

    def _set(self, state, text=""):
        if (state, text) != self.state:
            self.state = (state, text)
            self.on_state(state, text)

    # --- connection state machine, once a second
    def _tick(self):
        if self.paused and not self.browsing:
            return True
        now = time.monotonic()
        if self.char:
            if now - self.last_rx > STALE_S:
                self._drop("No data from the battery")
            elif now - self.last_rx > 5:
                self._ask()  # nudge
            return True
        if self.busy_since:
            if now - self.busy_since > CONNECT_TIMEOUT_S:
                self._drop("Connection timed out")
            return True
        if now < self.next_try:
            return True

        objs = self._objects()
        adapters = [(p, i["org.bluez.Adapter1"]) for p, i in objs.items()
                    if "org.bluez.Adapter1" in i]
        if not adapters:
            self._set("off", "No Bluetooth adapter found")
            return True
        self.adapter, props = adapters[0]
        if not props["Powered"]:
            self.scanning = False
            self._set("off", "Bluetooth is off")
            return True
        if self.browsing:
            self._set("searching", "Looking for batteries")
            self._scan()
            return True
        if not self.address:
            self._stop_scan()
            self._set("setup", "No battery chosen yet")
            return True
        self.dev = next((p for p, i in objs.items() if i.get(
            "org.bluez.Device1", {}).get("Address") == self.address), None)
        dev = objs[self.dev]["org.bluez.Device1"] if self.dev else {}
        if dev.get("Connected") or "RSSI" in dev:
            self._connect()
        else:
            self._set("searching", "Looking for the battery")
            self._scan()
        return True

    def candidates(self):
        """Nearby devices that look like a JK BMS: [(address, name)]."""
        found = []
        for ifaces in self._objects().values():
            d = ifaces.get("org.bluez.Device1")
            if d and "RSSI" in d and (JK_MANUFACTURER in d.get("ManufacturerData", {})
                                      or SERVICE in d.get("UUIDs", [])):
                found.append((d["Address"], d.get("Alias", "")))
        return sorted(found)

    def browse(self):
        """Release the battery and scan, so candidates() fills up."""
        self.close()
        self.browsing = True
        self.next_try = 0

    def stop_browsing(self, address=None):
        self.browsing = False
        self._stop_scan()
        if address:
            self.address = address.upper()
            self.paused = False
        self.next_try = 0

    def _scan(self):
        if self.scanning:
            return
        self.scanning = True

        def started(err):
            if err:
                self.scanning = False
                self.next_try = time.monotonic() + RETRY_S
        self._call(self.adapter, "org.bluez.Adapter1", "SetDiscoveryFilter",
                   GLib.Variant("(a{sv})", ({"Transport": GLib.Variant("s", "le")},)))
        self._call(self.adapter, "org.bluez.Adapter1", "StartDiscovery", None, started)

    def _stop_scan(self):
        if self.scanning:
            self.scanning = False
            self._call(self.adapter, "org.bluez.Adapter1", "StopDiscovery")

    def _connect(self):
        self._stop_scan()
        self.busy_since = time.monotonic()
        self._set("connecting", "Connecting to the battery")

        def done(err):
            if not self.busy_since:
                return
            if err:
                self._drop("Could not connect: " + err)
            else:
                self._find_char()
        self._call(self.dev, "org.bluez.Device1", "Connect", None, done, 35000)

    def _find_char(self):
        if self.char or not self.busy_since:
            return
        objs = self._objects()
        if not objs.get(self.dev, {}).get("org.bluez.Device1", {}).get("ServicesResolved"):
            return  # _changed calls again when services are resolved
        for path, ifaces in objs.items():
            c = ifaces.get("org.bluez.GattCharacteristic1")
            if (c and path.startswith(self.dev + "/") and c["UUID"] == CHAR
                    and "notify" in c["Flags"]):
                break
        else:
            self._drop("This device does not look like a JK BMS")
            return
        self.write_type = ("command" if "write-without-response" in c["Flags"]
                           else "request")
        self.char, self.busy_since = path, None
        self.asm = Assembler()
        self.info = None
        self.last_rx = time.monotonic()

        def notifying(err):
            if err:
                self._drop("Could not read: " + err)
            else:
                self._ask()
        self._call(path, "org.bluez.GattCharacteristic1", "StartNotify", None, notifying)

    def _ask(self):
        """Device info first (it decides the layout), then live data."""
        if not self.char:
            return
        cmd = CMD_CELL_INFO if self.info else CMD_DEVICE_INFO
        self._call(self.char, "org.bluez.GattCharacteristic1", "WriteValue",
                   GLib.Variant("(aya{sv})", (request(cmd),
                                {"type": GLib.Variant("s", self.write_type)})))

    def _drop(self, why):
        self.char = self.busy_since = None
        self.next_try = time.monotonic() + RETRY_S
        if self.dev:
            self._call(self.dev, "org.bluez.Device1", "Disconnect")
        self._set("searching", why)

    def _changed(self, _bus, _sender, path, _iface, _sig, params):
        _iface_name, props, _ = params.unpack()
        if path == self.char and "Value" in props:
            for frame in self.asm.feed(bytes(props["Value"])):
                self._frame(frame)
        elif self.dev and path == self.dev:
            if props.get("ServicesResolved"):
                self._find_char()
            elif props.get("Connected") is False and self.char:
                self._drop("Battery disconnected")

    def _frame(self, f):
        self.last_rx = time.monotonic()
        if f[4] == 0x03 and not self.info:
            self.info = parse_device_info(f)
            self._ask()
        elif f[4] == 0x02 and self.info:
            data = parse_cell_info(f, is_32s(self.info))
            if plausible(data):
                self._set("connected", "")
                self.on_data(data)
            else:
                self._set("unsupported", "This BMS model is not supported yet: "
                          f"{self.info['model']}, hardware {self.info['hw']}")

    def pause(self):
        """Let go of the battery until resume()."""
        self.paused = True
        self.close()
        self._set("paused", "Disconnected so the phone app can connect")

    def resume(self):
        self.paused = False
        self.next_try = 0
        self._set("searching", "Looking for the battery")

    def close(self):
        """Release the battery so the phone app can connect."""
        self._stop_scan()
        if self.dev and (self.char or self.busy_since):
            try:
                self.bus.call_sync(BLUEZ, self.dev, "org.bluez.Device1", "Disconnect",
                                   None, None, Gio.DBusCallFlags.NONE, 3000, None)
            except GLib.Error:
                pass
        self.char = self.busy_since = None
