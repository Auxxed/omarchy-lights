#!/usr/bin/python3 -I
"""Talk to the local OpenRGB server and paint whole devices one color.

The shell has no TCP sockets, so this process is the socket. It accepts one
JSON command per line on stdin and writes one JSON event per line on stdout.

It does not animate, apart from a flash (below). Devices that only expose
Direct (the Apex 7) get one solid frame. Effects (breathe, cycle, rainbow, ...)
are the controllers' own firmware modes; a device without the effect, or a
close stand-in, stays solid.
Four RAM sticks that share a name stay four devices and one group.

The last paint is kept and put back on its own when OpenRGB restarts, when
the server reports a changed device list (a keyboard plugged back in), and
after the machine wakes from suspend, when the controllers have forgotten it.

Commands:
    {"op":"refresh"}
    {"op":"paint","color":"#rrggbb","look":<effect>,"brightness":0-100,"speed":0-100,
     "groups":{"keyboard":true,"board":false,...},
     "colors":{"gpu":"#rrggbb",...},
     "effects":{"memory":"rainbow",...},
     "zones":{"Device Name":{"Zone":32}}}
    {"op":"flash","color":"#rrggbb","times":1-5}
    {"op":"quit"}

colors and effects give a group its own color or effect in place of the
shared one. Brightness and speed apply to every group the same. speed runs
from each mode's slowest (0) to its fastest (100); some controllers count
that range backwards, which the mapping hides.

paint turns a group off by painting it black through a color mode. The
controller's own Off mode can drop the ARGB data line, and fans with a
fallback controller then run their built-in rainbow.

flash is for other programs: every group the last paint lit shows the color,
solid at the same brightness, for FLASH_ON seconds, then the last paint again
for FLASH_BACK, times over. The last paint stays the look: a flash is never
what a reconnect or resume puts back, a second flash starts the pulse over
and still ends on it, and any paint ends a flash.
"""

import json
import os
import select
import socket
import struct
import sys
import time

sys.dont_write_bytecode = True

HOST = "127.0.0.1"
PORT = 6742
CLIENT_PROTOCOL = 4
CLIENT_NAME = "lights"
MAX_PACKET = 1024 * 1024
MAX_DEVICES = 64
MAX_LINE = 8192
MAX_STDIN = 32768

# A flash pulse: the color this long, then the look this long.
FLASH_ON = 0.4
FLASH_BACK = 0.3
MAX_FLASHES = 5

MAGIC = b"ORGB"
HEADER = struct.Struct("<4sIII")

PKT_REQUEST_CONTROLLER_COUNT = 0
PKT_REQUEST_CONTROLLER_DATA = 1
PKT_REQUEST_PROTOCOL_VERSION = 40
PKT_SET_CLIENT_NAME = 50
PKT_DEVICE_LIST_UPDATED = 100
PKT_RGBCONTROLLER_RESIZEZONE = 1000
PKT_RGBCONTROLLER_UPDATELEDS = 1050
PKT_RGBCONTROLLER_UPDATEMODE = 1101

MODE_FLAG_HAS_SPEED = 1 << 0
MODE_FLAG_HAS_BRIGHTNESS = 1 << 4
MODE_FLAG_HAS_PER_LED_COLOR = 1 << 5
MODE_FLAG_HAS_MODE_SPECIFIC_COLOR = 1 << 6
MODE_FLAG_HAS_RANDOM_COLOR = 1 << 7

MODE_COLORS_NONE = 0
MODE_COLORS_PER_LED = 1
MODE_COLORS_MODE_SPECIFIC = 2
MODE_COLORS_RANDOM = 3

# Effects by fixed id. Each lists firmware mode names to try, best first; a
# later name is a close stand-in on hardware without the first. "color" means
# the effect wears the chosen color and needs a mode that takes one.
EFFECTS = {
    "solid": {"names": (), "color": True},
    "breathe": {"names": ("breathing", "breath"), "color": True},
    "flash": {"names": ("flashing", "flash", "blinking"), "color": True},
    "doubleflash": {"names": ("dual flashing", "double flash", "flashing"), "color": True},
    "chase": {"names": ("chase", "chase fade", "running"), "color": True},
    "cycle": {"names": ("spectrum cycle", "color cycle", "spectrum"), "color": False},
    "rainbow": {"names": ("rainbow", "rainbow wave", "wave", "spectrum cycle", "color cycle"), "color": False},
    "random": {"names": ("random flicker", "random"), "color": False},
}

EFFECT_ORDER = ["solid", "breathe", "flash", "doubleflash", "chase", "cycle", "rainbow", "random"]

DEVICE_TYPES = [
    "motherboard", "dram", "gpu", "cooler", "ledstrip", "keyboard", "mouse",
    "mousemat", "headset", "headset_stand", "gamepad", "light", "speaker",
    "virtual", "storage", "case", "microphone", "accessory", "keypad",
    "laptop", "monitor",
]

# Fixed ids. The shell never prints the controller's own name.
GROUP_OF_TYPE = {
    "keyboard": "keyboard",
    "motherboard": "board",
    "gpu": "gpu",
    "dram": "memory",
    "cooler": "cooler",
    "ledstrip": "strips",
    "mouse": "mouse",
    "headset": "headset",
}

GROUP_ORDER = [
    "keyboard", "board", "gpu", "memory", "cooler", "strips", "mouse", "headset",
]

# Headers the board reports as empty until something sets a length.
DEFAULT_ZONES = {
    "Z590 AORUS PRO AX": {"D_LED1": 29, "D_LED2": 32},
}


class ProtocolError(Exception):
    pass


class CommandError(Exception):
    pass


def emit(obj):
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def clean_error(exc):
    text = " ".join(str(exc).split())
    if len(text) > 160:
        text = text[:160]
    return "".join(ch for ch in text if ch.isprintable())


def parse_hex(value):
    s = str(value or "").strip()
    if s.startswith("#"):
        s = s[1:]
    if len(s) == 8:
        s = s[2:]
    if len(s) != 6:
        raise CommandError("invalid color")
    try:
        rgb = (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        raise CommandError("invalid color")
    return "#%02x%02x%02x" % rgb


def group_id(dev):
    return GROUP_OF_TYPE.get(dev.get("typeName"), "")


def takes_color(mode):
    flags = int(mode.get("flags") or 0)
    return bool(mode.get("acceptsColor")) or bool(flags & (MODE_FLAG_HAS_PER_LED_COLOR | MODE_FLAG_HAS_MODE_SPECIFIC_COLOR))


def _by_name(dev, colored=True):
    found = {}
    for mode in dev.get("modes") or []:
        if colored and not takes_color(mode):
            continue
        found.setdefault(str(mode.get("name") or "").strip().lower(), mode)
    return found


def effect_mode(dev, effect):
    """The firmware mode for an effect other than solid, or None."""
    spec = EFFECTS.get(effect)
    if not spec or effect == "solid":
        return None
    names = _by_name(dev, colored=spec["color"])
    for key in spec["names"]:
        if key in names:
            return names[key]
    return None


def effects_of(dev):
    out = ["solid"]
    for effect in EFFECT_ORDER[1:]:
        if effect_mode(dev, effect) is not None:
            out.append(effect)
    return out


def choose_mode(dev, look):
    """Pick a firmware mode. Never a software frame loop.

    Motherboard and memory prefer Static. On several Gigabyte boards Direct
    ignores the red/green swap OpenRGB recorded for the zone, and Static
    honors it. The keyboard and GPU have Direct as their solid color mode.
    """
    if look != "solid":
        found = effect_mode(dev, look)
        if found is not None:
            return found
    names = _by_name(dev)
    kind = dev.get("typeName")
    order = ("static", "direct", "custom") if kind in ("motherboard", "dram") else ("direct", "static", "custom")
    for key in order:
        if key in names:
            return names[key]
    for mode in dev.get("modes") or []:
        if mode.get("acceptsColor"):
            return mode
    return None


def can_breathe(dev):
    return effect_mode(dev, "breathe") is not None


def fold_groups(devices):
    buckets = {}
    for dev in devices:
        gid = group_id(dev)
        if not gid:
            continue
        bucket = buckets.get(gid)
        if bucket is None:
            bucket = {"id": gid, "count": 0, "colors": [], "modes": [], "canBreathe": False, "effects": set()}
            buckets[gid] = bucket
        bucket["count"] += 1
        color = dev.get("color") or ""
        if color:
            bucket["colors"].append(color)
        mode = dev.get("modeName") or ""
        if mode:
            bucket["modes"].append(mode)
        if can_breathe(dev):
            bucket["canBreathe"] = True
        bucket["effects"].update(effects_of(dev))
    ordered = []
    for gid in GROUP_ORDER:
        bucket = buckets.get(gid)
        if bucket is None:
            continue
        colors = bucket["colors"]
        modes = bucket["modes"]
        color = ""
        if colors:
            color = max(set(colors), key=colors.count)
            if color == "#000000" and any(c != "#000000" for c in colors):
                lit = [c for c in colors if c != "#000000"]
                color = max(set(lit), key=lit.count)
        mode = modes[0] if modes and len(set(modes)) == 1 else ""
        ordered.append({
            "id": gid,
            "count": bucket["count"],
            "color": color,
            "mode": _public_mode(mode),
            "canBreathe": bucket["canBreathe"],
            "effects": [e for e in EFFECT_ORDER if e in bucket["effects"]],
        })
    return ordered


def _public_mode(name):
    text = "".join(ch for ch in str(name) if ch.isalnum() or ch in " '+-./")
    text = " ".join(text.split())
    if len(text) > 24:
        text = text[:24]
    if not text or not text[0].isalnum():
        return ""
    return text


class Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def _take(self, fmt):
        size = struct.calcsize(fmt)
        if self.pos + size > len(self.data):
            raise ProtocolError("short packet")
        value = struct.unpack_from(fmt, self.data, self.pos)[0]
        self.pos += size
        return value

    def u16(self):
        return self._take("<H")

    def u32(self):
        return self._take("<I")

    def i32(self):
        return self._take("<i")

    def skip(self, n):
        if n < 0 or self.pos + n > len(self.data):
            raise ProtocolError("short packet")
        self.pos += n

    def string(self):
        n = self.u16()
        if n > 4096:
            raise ProtocolError("string too long")
        if self.pos + n > len(self.data):
            raise ProtocolError("short packet")
        raw = self.data[self.pos:self.pos + n]
        self.pos += n
        return raw.split(b"\0", 1)[0].decode("utf-8", "replace")

    def color(self):
        if self.pos + 4 > len(self.data):
            raise ProtocolError("short packet")
        r, g, b, _pad = struct.unpack_from("<BBBB", self.data, self.pos)
        self.pos += 4
        return "#%02x%02x%02x" % (r, g, b)


class Writer:
    def __init__(self):
        self.parts = []

    def u16(self, v):
        self.parts.append(struct.pack("<H", v & 0xFFFF))

    def u32(self, v):
        self.parts.append(struct.pack("<I", v & 0xFFFFFFFF))

    def i32(self, v):
        self.parts.append(struct.pack("<i", int(v)))

    def string(self, s):
        raw = str(s).encode("utf-8") + b"\0"
        if len(raw) > 4096:
            raise ProtocolError("string too long")
        self.u16(len(raw))
        self.parts.append(raw)

    def color(self, hexstr):
        h = parse_hex(hexstr)[1:]
        self.parts.append(struct.pack("<BBBB", int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 0))

    def bytes(self):
        return b"".join(self.parts)


def parse_controller(data, version, index):
    r = Reader(data)
    r.u32()
    dev_type = r.i32()
    name = r.string()
    vendor = r.string() if version >= 1 else ""
    r.string()  # description
    r.string()  # version
    r.string()  # serial
    r.string()  # location
    num_modes = r.u16()
    if num_modes > 64:
        raise ProtocolError("too many modes")
    active_mode = r.i32()
    modes = []
    for i in range(num_modes):
        mode = {
            "index": i,
            "name": r.string(),
            "value": r.i32(),
            "flags": r.u32(),
            "speedMin": r.u32(),
            "speedMax": r.u32(),
        }
        if version >= 3:
            mode["brightnessMin"] = r.u32()
            mode["brightnessMax"] = r.u32()
        else:
            mode["brightnessMin"] = 0
            mode["brightnessMax"] = 0
        mode["colorsMin"] = r.u32()
        mode["colorsMax"] = r.u32()
        mode["speed"] = r.u32()
        mode["brightness"] = r.u32() if version >= 3 else 0
        mode["direction"] = r.u32()
        mode["colorMode"] = r.u32()
        n = r.u16()
        if n > 64:
            raise ProtocolError("too many mode colors")
        mode["colors"] = [r.color() for _ in range(n)]
        mode["acceptsColor"] = mode["colorMode"] in (MODE_COLORS_PER_LED, MODE_COLORS_MODE_SPECIFIC)
        modes.append(mode)
    num_zones = r.u16()
    if num_zones > 64:
        raise ProtocolError("too many zones")
    zones = []
    for _i in range(num_zones):
        zone = {"name": r.string(), "type": r.i32(), "ledsMin": r.u32(), "ledsMax": r.u32(), "ledsCount": r.u32()}
        matrix_len = r.u16()
        if matrix_len:
            if matrix_len > 65535:
                raise ProtocolError("matrix too large")
            r.skip(matrix_len)
        if version >= 4:
            num_segments = r.u16()
            if num_segments > 64:
                raise ProtocolError("too many segments")
            for _s in range(num_segments):
                r.string()
                r.i32()
                r.u32()
                r.u32()
        if version >= 5:
            r.u32()
        zones.append(zone)
    num_leds = r.u16()
    if num_leds > 2048:
        raise ProtocolError("too many leds")
    for _n in range(num_leds):
        r.string()
        r.u32()
    num_colors = r.u16()
    if num_colors > 4096:
        raise ProtocolError("too many colors")
    colors = [r.color() for _ in range(num_colors)]
    type_name = DEVICE_TYPES[dev_type] if 0 <= dev_type < len(DEVICE_TYPES) else "unknown"
    active = modes[active_mode] if 0 <= active_mode < len(modes) else None
    color = ""
    if active and active["colorMode"] == MODE_COLORS_PER_LED and colors:
        color = max(set(colors), key=colors.count)
    elif active and active["colors"]:
        color = active["colors"][0]
    return {
        "index": index,
        "name": name,
        "vendor": vendor,
        "typeName": type_name,
        "activeMode": active_mode if active else -1,
        "modes": modes,
        "zones": zones,
        "ledCount": num_leds,
        "color": color,
        "modeName": active["name"] if active else "",
    }


def between(lo, hi, percent):
    """A point percent of the way from lo to hi, whichever is larger."""
    lo, hi = int(lo), int(hi)
    return int(round(lo + (hi - lo) * max(0, min(100, percent)) / 100.0))


def tune(mode, color, speed=None, brightness=None):
    """The mode as it should be sent: color mode, speed and, for effects that
    ignore color, brightness. None leaves a value as the controller has it."""
    mode = dict(mode)
    flags = int(mode.get("flags") or 0)
    if color is not None and mode["colorMode"] not in (MODE_COLORS_PER_LED, MODE_COLORS_MODE_SPECIFIC):
        if flags & MODE_FLAG_HAS_MODE_SPECIFIC_COLOR:
            mode["colorMode"] = MODE_COLORS_MODE_SPECIFIC
        elif flags & MODE_FLAG_HAS_PER_LED_COLOR:
            mode["colorMode"] = MODE_COLORS_PER_LED
    if speed is not None and flags & MODE_FLAG_HAS_SPEED:
        mode["speed"] = between(mode["speedMin"], mode["speedMax"], speed)
    if brightness is not None and color is None and flags & MODE_FLAG_HAS_BRIGHTNESS:
        mode["brightness"] = between(mode["brightnessMin"], mode["brightnessMax"], brightness)
    return mode


def mode_payload(mode, version, color):
    mode = dict(mode)
    colors = list(mode["colors"])
    if mode["colorMode"] == MODE_COLORS_MODE_SPECIFIC and color is not None:
        want = max(int(mode["colorsMin"]), 1)
        cap = int(mode["colorsMax"]) or want
        want = max(want, min(max(len(colors), 1), cap))
        want = min(want, 64)
        colors = [color] * want
    w = Writer()
    w.i32(mode["index"])
    w.string(mode["name"])
    w.i32(mode["value"])
    w.u32(mode["flags"])
    w.u32(mode["speedMin"])
    w.u32(mode["speedMax"])
    if version >= 3:
        w.u32(mode["brightnessMin"])
        w.u32(mode["brightnessMax"])
    w.u32(mode["colorsMin"])
    w.u32(mode["colorsMax"])
    w.u32(mode["speed"])
    if version >= 3:
        w.u32(mode["brightness"])
    w.u32(mode["direction"])
    w.u32(mode["colorMode"])
    w.u16(len(colors))
    for item in colors:
        w.color(item)
    body = w.bytes()
    return struct.pack("<I", len(body) + 4) + body


def leds_payload(color, count):
    if count < 1 or count > 2048:
        raise CommandError("led count out of range")
    w = Writer()
    w.u16(count)
    for _ in range(count):
        w.color(color)
    body = w.bytes()
    return struct.pack("<I", len(body) + 4) + body


def scale(color, brightness):
    """Dim a color for the LEDs. 100 sends it unchanged, 0 is black."""
    h = parse_hex(color)
    if brightness >= 100:
        return h
    f = max(0, brightness) / 100.0
    return "#%02x%02x%02x" % tuple(int(round(int(h[i:i + 2], 16) * f)) for i in (1, 3, 5))


def flash_frame(request, color):
    """A paint request in one solid color: the same groups lit at the same
    brightness, with no own colors and no effects."""
    frame = dict(request)
    frame.update({"color": color, "look": "solid", "colors": {}, "effects": {}})
    return frame


def suspend_clock():
    """Seconds the machine has spent asleep since boot, as far as we can tell.

    CLOCK_BOOTTIME keeps counting through suspend and CLOCK_MONOTONIC does not,
    so their difference grows by the length of every sleep.
    """
    try:
        return time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()
    except (AttributeError, OSError):
        return 0.0


class Bridge:
    def __init__(self):
        self.sock = None
        self.version = 0
        self.devices = []
        self.buf = b""
        self.error = ""
        self.last_paint = None
        self.list_dirty = False
        # {"color", "left": pulses to go, "lit": showing the color, "due"}
        self.flashing = None

    def connect(self):
        self.close()
        sock = socket.create_connection((HOST, PORT), timeout=3.0)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(5.0)
        self.sock = sock
        try:
            self.handshake()
            self.refresh_all()
            self.error = ""
        except Exception:
            self.close()
            raise

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None
        self.buf = b""
        self.devices = []
        self.flashing = None

    def send(self, dev_idx, pkt_id, payload=b""):
        if self.sock is None:
            raise ConnectionError("not connected")
        if len(payload) > MAX_PACKET:
            raise ProtocolError("payload too large")
        self.sock.sendall(HEADER.pack(MAGIC, dev_idx, pkt_id, len(payload)) + payload)

    def recv_exact(self, n):
        while len(self.buf) < n:
            try:
                chunk = self.sock.recv(min(65536, n - len(self.buf)))
            except socket.timeout:
                raise TimeoutError("OpenRGB did not answer")
            if not chunk:
                raise ConnectionError("OpenRGB closed the connection")
            self.buf += chunk
            if len(self.buf) > MAX_PACKET + HEADER.size:
                raise ProtocolError("response too large")
        out = self.buf[:n]
        self.buf = self.buf[n:]
        return out

    def recv_packet(self):
        magic, dev_idx, pkt_id, size = HEADER.unpack(self.recv_exact(HEADER.size))
        if magic != MAGIC:
            raise ProtocolError("bad packet")
        if size > MAX_PACKET:
            raise ProtocolError("packet too large")
        payload = self.recv_exact(size) if size else b""
        return dev_idx, pkt_id, payload

    def request(self, dev_idx, pkt_id, payload=b"", expect=None):
        self.send(dev_idx, pkt_id, payload)
        if expect is None:
            return b""
        deadline = time.monotonic() + 5.0
        try:
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError("OpenRGB did not answer")
                self.sock.settimeout(max(0.1, left))
                d, p, data = self.recv_packet()
                if p == expect and (expect != PKT_REQUEST_CONTROLLER_DATA or d == dev_idx):
                    return data
                if p == PKT_DEVICE_LIST_UPDATED:
                    self.list_dirty = True
        finally:
            if self.sock is not None:
                self.sock.settimeout(5.0)

    def drain(self):
        """Read what the server sent on its own. Returns True when the device
        list changed. Raises ConnectionError once the server is gone."""
        while True:
            if not self.buf:
                readable, _, _ = select.select([self.sock], [], [], 0)
                if not readable:
                    break
            _d, p, _data = self.recv_packet()
            if p == PKT_DEVICE_LIST_UPDATED:
                self.list_dirty = True
        changed, self.list_dirty = self.list_dirty, False
        return changed

    def handshake(self):
        data = self.request(0, PKT_REQUEST_PROTOCOL_VERSION, struct.pack("<I", CLIENT_PROTOCOL),
                            expect=PKT_REQUEST_PROTOCOL_VERSION)
        if len(data) < 4:
            raise ProtocolError("short version")
        server = struct.unpack("<I", data[:4])[0]
        self.version = min(CLIENT_PROTOCOL, server)
        self.send(0, PKT_SET_CLIENT_NAME, CLIENT_NAME.encode("ascii") + b"\0")

    def device_count(self):
        data = self.request(0, PKT_REQUEST_CONTROLLER_COUNT, expect=PKT_REQUEST_CONTROLLER_COUNT)
        if len(data) < 4:
            raise ProtocolError("short count")
        count = struct.unpack("<I", data[:4])[0]
        if count > MAX_DEVICES:
            raise ProtocolError("too many devices")
        return count

    def fetch_device(self, index):
        payload = struct.pack("<I", self.version) if self.version >= 1 else b""
        data = self.request(index, PKT_REQUEST_CONTROLLER_DATA, payload, expect=PKT_REQUEST_CONTROLLER_DATA)
        return parse_controller(data, self.version, index)

    def refresh_all(self):
        count = self.device_count()
        self.devices = [self.fetch_device(i) for i in range(count)]

    def state(self):
        return {
            "event": "state",
            "connected": self.sock is not None,
            "error": self.error,
            "groups": fold_groups(self.devices) if self.sock is not None else [],
        }

    def ensure_zones(self, zone_map):
        changed = False
        for dev in list(self.devices):
            wanted = zone_map.get(dev["name"])
            if not isinstance(wanted, dict):
                continue
            for zone_index, zone in enumerate(dev["zones"]):
                if int(zone["ledsCount"]) != 0:
                    continue
                if int(zone["ledsMin"]) == int(zone["ledsMax"]):
                    continue
                size = wanted.get(zone["name"])
                if not isinstance(size, int):
                    continue
                if size < int(zone["ledsMin"]) or size > int(zone["ledsMax"]) or size > 512:
                    continue
                self.send(dev["index"], PKT_RGBCONTROLLER_RESIZEZONE, struct.pack("<II", zone_index, size))
                changed = True
        if changed:
            self.refresh_all()

    def paint_device(self, dev, color, look, speed=None, brightness=None):
        mode = choose_mode(dev, "solid" if color == "#000000" else look)
        if mode is None:
            raise CommandError("no color mode")
        wears = takes_color(mode)
        tuned = tune(mode, color if wears else None, speed, brightness)
        per_led = tuned["colorMode"] == MODE_COLORS_PER_LED
        # Only write the mode when it would change something. Rewriting it on
        # every step of a slider makes the RAM flicker and restarts effects.
        # Until something is sent, the controller has the mode as reported.
        payload = mode_payload(tuned, self.version, color if wears else None)
        sent = dev.get("sentMode")
        if sent is None and dev.get("activeMode") == mode["index"]:
            sent = mode_payload(mode, self.version, None)
        if payload != sent:
            self.send(dev["index"], PKT_RGBCONTROLLER_UPDATEMODE, payload)
            dev["sentMode"] = payload
        if per_led and dev["ledCount"]:
            self.send(dev["index"], PKT_RGBCONTROLLER_UPDATELEDS, leds_payload(color, dev["ledCount"]))
        dev["activeMode"] = mode["index"]
        dev["modeName"] = mode["name"]
        dev["color"] = color if wears else ""

    def paint(self, request):
        if self.sock is None:
            raise CommandError(self.error or "not connected")
        self.last_paint = request
        # Any paint ends a flash: a change to the lights wins.
        self.flashing = None
        return self.show(request)

    def show(self, request):
        """Put a request on the devices without remembering it. A flash
        frame goes only through here, so it never becomes the look."""
        self.ensure_zones(request["zones"])
        own = request.get("colors") or {}
        own_effects = request.get("effects") or {}
        errors = []
        for dev in self.devices:
            gid = group_id(dev)
            if not gid:
                continue
            enabled = request["groups"].get(gid, True)
            color = scale(own.get(gid, request["color"]), request["brightness"])
            try:
                self.paint_device(dev, color if enabled else "#000000",
                                  own_effects.get(gid, request["look"]),
                                  request.get("speed", 50), request["brightness"])
            except CommandError as exc:
                errors.append(clean_error(exc))
        self.error = errors[0] if errors else ""
        return self.state()

    def repaint(self):
        """Put the last color back, after OpenRGB restarted, a device came
        back, or the machine woke up and the controllers forgot it."""
        if self.last_paint is not None and self.sock is not None:
            return self.paint(self.last_paint)
        return self.state()

    def flash(self, color, times, now):
        """Pulse the lit groups in one color, over the last paint. A flash
        that is already running starts over in the new color; it still ends
        on the last paint, never on the color it was showing."""
        if self.sock is None:
            raise CommandError(self.error or "not connected")
        if self.last_paint is None:
            return
        self.flashing = {"color": color, "left": times, "lit": False, "due": now}
        self.step_flash(now)

    def step_flash(self, now):
        """Show the next frame of a flash once it is due. Returns the state
        when the flash has ended, else None."""
        f = self.flashing
        if f is None or now < f["due"]:
            return None
        if self.sock is None or self.last_paint is None:
            self.flashing = None
            return None
        if not f["lit"]:
            self.show(flash_frame(self.last_paint, f["color"]))
            f["lit"] = True
            f["due"] = now + FLASH_ON
            return None
        f["left"] -= 1
        f["lit"] = False
        f["due"] = now + FLASH_BACK
        done = f["left"] <= 0
        if done:
            self.flashing = None
        state = self.show(self.last_paint)
        return state if done else None

    def end_flash(self):
        """Stop a flash early, putting the last paint back if the color is
        showing (the shell quitting mid-flash)."""
        f, self.flashing = self.flashing, None
        if f is None or not f["lit"] or self.sock is None or self.last_paint is None:
            return None
        return self.show(self.last_paint)


def parse_groups(value):
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 16:
        raise CommandError("invalid groups")
    out = {}
    for key, enabled in value.items():
        if not isinstance(key, str) or key not in GROUP_ORDER:
            raise CommandError("invalid groups")
        if not isinstance(enabled, bool):
            raise CommandError("invalid groups")
        out[key] = enabled
    return out


def parse_colors(value):
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 16:
        raise CommandError("invalid colors")
    out = {}
    for key, color in value.items():
        if not isinstance(key, str) or key not in GROUP_ORDER:
            raise CommandError("invalid colors")
        out[key] = parse_hex(color)
    return out


def parse_effects(value):
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 16:
        raise CommandError("invalid effects")
    out = {}
    for key, effect in value.items():
        if not isinstance(key, str) or key not in GROUP_ORDER or effect not in EFFECTS:
            raise CommandError("invalid effects")
        out[key] = effect
    return out


def parse_speed(value):
    if value is None:
        return 50
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CommandError("invalid speed")
    if value != value or value < 0 or value > 100:
        raise CommandError("invalid speed")
    return int(round(value))


def parse_zones(value):
    merged = {}
    for name, zones in DEFAULT_ZONES.items():
        merged[name] = dict(zones)
    if value is None:
        return merged
    if not isinstance(value, dict) or len(value) > 8:
        raise CommandError("invalid zones")
    for name, zones in value.items():
        if not isinstance(name, str) or len(name) > 80 or not isinstance(zones, dict) or len(zones) > 16:
            raise CommandError("invalid zones")
        clean = {}
        for zone, size in zones.items():
            if not isinstance(zone, str) or len(zone) > 40:
                raise CommandError("invalid zones")
            if isinstance(size, bool) or not isinstance(size, int):
                raise CommandError("invalid zones")
            if size < 1 or size > 512:
                raise CommandError("invalid zones")
            clean[zone] = size
        merged.setdefault(name, {}).update(clean)
    return merged


def parse_brightness(value):
    if value is None:
        return 100
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CommandError("invalid brightness")
    if value != value or value < 0 or value > 100:
        raise CommandError("invalid brightness")
    return int(round(value))


def parse_paint(cmd):
    look = cmd.get("look", "solid")
    if look not in EFFECTS:
        raise CommandError("invalid look")
    return {
        "color": parse_hex(cmd.get("color")),
        "look": look,
        "brightness": parse_brightness(cmd.get("brightness")),
        "groups": parse_groups(cmd.get("groups")),
        "colors": parse_colors(cmd.get("colors")),
        "effects": parse_effects(cmd.get("effects")),
        "speed": parse_speed(cmd.get("speed")),
        "zones": parse_zones(cmd.get("zones")),
    }


def parse_flash(cmd):
    """The color and how many pulses, 1 to MAX_FLASHES."""
    times = cmd.get("times", 1)
    if isinstance(times, bool) or not isinstance(times, (int, float)) or times != times:
        raise CommandError("invalid times")
    return parse_hex(cmd.get("color")), int(round(max(1, min(MAX_FLASHES, times))))


def handle(bridge, cmd):
    if not isinstance(cmd, dict):
        raise CommandError("invalid command")
    op = cmd.get("op")
    if op == "quit":
        raise SystemExit(0)
    if op == "refresh":
        if bridge.sock is None:
            # The panel asks while it waits for OpenRGB to start: connect now
            # instead of at the next retry, and put the look on.
            bridge.connect()
            emit(bridge.repaint())
        else:
            bridge.refresh_all()
            emit(bridge.state())
        return
    if op == "paint":
        request = parse_paint(cmd)
        if bridge.sock is None:
            # Remember it so the first successful connect puts it on.
            bridge.last_paint = request
            bridge.connect()
        emit(bridge.paint(request))
        return
    if op == "flash":
        color, times = parse_flash(cmd)
        bridge.flash(color, times, time.monotonic())
        return
    raise CommandError("unknown command")


SERVER_TROUBLE = (ConnectionError, TimeoutError, ProtocolError, OSError)


def down_reason(exc):
    """A lost or unreachable server in words the panel can show. The panel
    prints this as its status line, so never a bare errno or packet detail."""
    if isinstance(exc, ProtocolError):
        return "OpenRGB sent something this plugin cannot read"
    if isinstance(exc, (ConnectionRefusedError, ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        return "OpenRGB is not running"
    if isinstance(exc, TimeoutError):
        return "OpenRGB did not answer"
    text = clean_error(getattr(exc, "strerror", None) or exc)
    low = text.lower()
    if not text or "refused" in low or "closed the connection" in low or low == "not connected":
        return "OpenRGB is not running"
    return text


def lost(bridge, exc):
    if isinstance(exc, ProtocolError):
        # The detail is for the shell log, not the panel.
        sys.stderr.write("protocol error: %s\n" % clean_error(exc))
        sys.stderr.flush()
    bridge.error = down_reason(exc)
    bridge.close()
    emit(bridge.state())


def leave(bridge):
    """Let go of the server. A flash cut short puts the look back first, so
    a shell that quits mid-flash doesn't leave the room in its color."""
    try:
        bridge.end_flash()
    except Exception:
        pass
    bridge.close()


RESUME_JUMP = 5.0       # seconds of sleep that count as a suspend
RESUME_SETTLE = 3.0     # USB and SMBus devices need a moment after waking


def serve():
    bridge = Bridge()
    pending = b""
    next_connect = 0.0
    # While OpenRGB is down, retry after 3 s, then a little longer each time
    # up to 15 s; a fresh connection resets it.
    retry = 3.0
    slept = suspend_clock()
    repaint_at = None
    while True:
        now = time.monotonic()
        if bridge.sock is not None:
            retry = 3.0
        elif now >= next_connect:
            try:
                bridge.connect()
                emit(bridge.repaint())
            except SystemExit:
                raise
            except Exception as exc:
                lost(bridge, exc)
                next_connect = time.monotonic() + retry
                retry = min(retry * 1.5, 15.0)

        asleep = suspend_clock()
        if asleep - slept > RESUME_JUMP:
            repaint_at = time.monotonic() + RESUME_SETTLE
        slept = asleep

        if repaint_at is not None and time.monotonic() >= repaint_at:
            repaint_at = None
            if bridge.sock is not None:
                try:
                    # Controllers can come back with different indexes.
                    bridge.refresh_all()
                    emit(bridge.repaint())
                except Exception as exc:
                    lost(bridge, exc)
                    next_connect = time.monotonic() + 2.0

        if bridge.flashing is not None:
            try:
                ended = bridge.step_flash(time.monotonic())
                if ended is not None:
                    emit(ended)
            except Exception as exc:
                lost(bridge, exc)
                next_connect = time.monotonic() + 2.0

        watch = [sys.stdin]
        if bridge.sock is not None:
            watch.append(bridge.sock)
        timeout = 1.0 if bridge.sock is not None else max(0.2, next_connect - time.monotonic())
        if repaint_at is not None:
            timeout = max(0.05, min(timeout, repaint_at - time.monotonic()))
        if bridge.flashing is not None:
            timeout = max(0.0, min(timeout, bridge.flashing["due"] - time.monotonic()))
        readable, _, _ = select.select(watch, [], [], timeout)

        if bridge.sock is not None and bridge.sock in readable:
            try:
                if bridge.drain():
                    # A device was plugged in or OpenRGB rescanned.
                    bridge.refresh_all()
                    emit(bridge.repaint())
            except Exception as exc:
                lost(bridge, exc)
                next_connect = time.monotonic() + 2.0

        if sys.stdin not in readable:
            continue
        chunk = os.read(sys.stdin.fileno(), 4096)
        if not chunk:
            leave(bridge)
            return 0
        pending += chunk
        if len(pending) > MAX_STDIN:
            pending = b""
            emit({"event": "result", "ok": False, "error": "command too large"})
            continue
        # Only the newest paint matters; skip any that a later one replaces.
        lines = []
        while b"\n" in pending:
            line, pending = pending.split(b"\n", 1)
            if len(line) > MAX_LINE:
                emit({"event": "result", "ok": False, "error": "command too large"})
                continue
            text = line.decode("utf-8", "replace").strip()
            if text:
                lines.append(text)
        cmds = []
        for text in lines:
            try:
                cmds.append(json.loads(text))
            except ValueError:
                emit({"event": "result", "ok": False, "error": "invalid command"})
        last_paint = max((i for i, c in enumerate(cmds) if isinstance(c, dict) and c.get("op") == "paint"),
                         default=-1)
        for i, cmd in enumerate(cmds):
            if i < last_paint and isinstance(cmd, dict) and cmd.get("op") == "paint":
                continue
            try:
                handle(bridge, cmd)
            except SystemExit:
                leave(bridge)
                return 0
            except Exception as exc:
                trouble = isinstance(exc, SERVER_TROUBLE)
                emit({"event": "result", "ok": False,
                      "error": (down_reason(exc) if trouble else clean_error(exc)) or "command failed"})
                if trouble and bridge.sock is not None:
                    lost(bridge, exc)
                    next_connect = time.monotonic() + 2.0


def once():
    bridge = Bridge()
    try:
        bridge.connect()
    except Exception as exc:
        emit({"event": "state", "connected": False, "error": clean_error(exc) or "OpenRGB is not running", "groups": []})
        return 1
    emit(bridge.state())
    bridge.close()
    return 0


def main(argv):
    if "--once" in argv[1:]:
        return once()
    return serve()


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:
        sys.exit(0)
