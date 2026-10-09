#!/usr/bin/python3 -I
"""Talk to the local OpenRGB server and paint whole devices one color.

The shell has no TCP sockets, so this process is the socket. It accepts one
JSON command per line on stdin and writes one JSON event per line on stdout.

It does not animate. Devices that only expose Direct (the Apex 7) get one
solid frame. Breathing is sent only when the controller itself has that mode.
Four RAM sticks that share a name stay four devices and one group.

Commands:
    {"op":"refresh"}
    {"op":"paint","color":"#rrggbb","look":"solid"|"breathe",
     "groups":{"keyboard":true,"board":false,...},
     "zones":{"Device Name":{"Zone":32}}}
    {"op":"quit"}

paint turns a group off by painting it black through a color mode. The
controller's own Off mode can drop the ARGB data line, and fans with a
fallback controller then run their built-in rainbow.
"""

import json
import os
import select
import socket
import struct
import sys
import time

HOST = "127.0.0.1"
PORT = 6742
CLIENT_PROTOCOL = 4
CLIENT_NAME = "lights"
MAX_PACKET = 1024 * 1024
MAX_DEVICES = 64
MAX_LINE = 8192
MAX_STDIN = 32768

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

MODE_COLORS_PER_LED = 1
MODE_COLORS_MODE_SPECIFIC = 2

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


def _by_name(dev):
    found = {}
    for mode in dev.get("modes") or []:
        if not mode.get("acceptsColor"):
            continue
        found.setdefault(str(mode.get("name") or "").strip().lower(), mode)
    return found


def choose_mode(dev, look):
    """Pick a firmware mode. Never a software frame loop.

    Motherboard and memory prefer Static. On several Gigabyte boards Direct
    ignores the red/green swap OpenRGB recorded for the zone, and Static
    honors it. The keyboard and GPU have Direct as their solid color mode.
    """
    names = _by_name(dev)
    if look == "breathe":
        for key in ("breathing", "breath"):
            if key in names:
                return names[key]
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
    names = _by_name(dev)
    return "breathing" in names or "breath" in names


def fold_groups(devices):
    buckets = {}
    for dev in devices:
        gid = group_id(dev)
        if not gid:
            continue
        bucket = buckets.get(gid)
        if bucket is None:
            bucket = {"id": gid, "count": 0, "colors": [], "modes": [], "canBreathe": False}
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


class Bridge:
    def __init__(self):
        self.sock = None
        self.version = 0
        self.devices = []
        self.buf = b""
        self.error = ""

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
        while True:
            self.sock.settimeout(max(0.1, deadline - time.monotonic()))
            if time.monotonic() > deadline:
                raise TimeoutError("OpenRGB did not answer")
            d, p, data = self.recv_packet()
            if p == expect and (expect != PKT_REQUEST_CONTROLLER_DATA or d == dev_idx):
                return data
            if p == PKT_DEVICE_LIST_UPDATED:
                continue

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
            "error": "" if self.sock is not None else self.error,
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

    def paint_device(self, dev, color, look):
        mode = choose_mode(dev, "solid" if color == "#000000" else look)
        if mode is None:
            raise CommandError("no color mode")
        self.send(dev["index"], PKT_RGBCONTROLLER_UPDATEMODE, mode_payload(mode, self.version, color))
        if mode["colorMode"] == MODE_COLORS_PER_LED and dev["ledCount"]:
            self.send(dev["index"], PKT_RGBCONTROLLER_UPDATELEDS, leds_payload(color, dev["ledCount"]))

    def paint(self, color, look, groups, zones):
        if self.sock is None:
            raise CommandError(self.error or "not connected")
        self.ensure_zones(zones)
        errors = []
        for dev in self.devices:
            gid = group_id(dev)
            if not gid:
                continue
            enabled = groups.get(gid, True)
            if not isinstance(enabled, bool):
                enabled = True
            try:
                self.paint_device(dev, color if enabled else "#000000", look)
            except CommandError as exc:
                errors.append(clean_error(exc))
        self.refresh_all()
        if errors:
            self.error = errors[0]
        else:
            self.error = ""
        return self.state()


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


def handle(bridge, cmd):
    if not isinstance(cmd, dict):
        raise CommandError("invalid command")
    op = cmd.get("op")
    if op == "quit":
        raise SystemExit(0)
    if op == "refresh":
        if bridge.sock is None:
            bridge.connect()
        else:
            bridge.refresh_all()
        emit(bridge.state())
        return
    if op == "paint":
        color = parse_hex(cmd.get("color"))
        look = cmd.get("look", "solid")
        if look not in ("solid", "breathe"):
            raise CommandError("invalid look")
        if bridge.sock is None:
            bridge.connect()
        state = bridge.paint(color, look, parse_groups(cmd.get("groups")), parse_zones(cmd.get("zones")))
        emit(state)
        return
    raise CommandError("unknown command")


def serve():
    bridge = Bridge()
    pending = b""
    next_connect = 0.0
    while True:
        if bridge.sock is None and time.monotonic() >= next_connect:
            try:
                bridge.connect()
                emit(bridge.state())
            except SystemExit:
                raise
            except Exception as exc:
                bridge.error = clean_error(exc) or "OpenRGB is not running"
                if "refused" in bridge.error.lower() or "errno 111" in bridge.error.lower():
                    bridge.error = "OpenRGB is not running"
                bridge.close()
                emit(bridge.state())
                next_connect = time.monotonic() + 3.0
        timeout = 1.0 if bridge.sock is not None else max(0.2, next_connect - time.monotonic())
        readable, _, _ = select.select([sys.stdin], [], [], timeout)
        if sys.stdin not in readable:
            continue
        chunk = os.read(sys.stdin.fileno(), 4096)
        if not chunk:
            return 0
        pending += chunk
        if len(pending) > MAX_STDIN:
            pending = b""
            emit({"event": "result", "ok": False, "error": "command too large"})
            continue
        while b"\n" in pending:
            line, pending = pending.split(b"\n", 1)
            if len(line) > MAX_LINE:
                emit({"event": "result", "ok": False, "error": "command too large"})
                continue
            text = line.decode("utf-8", "replace").strip()
            if not text:
                continue
            try:
                handle(bridge, json.loads(text))
            except SystemExit:
                bridge.close()
                return 0
            except Exception as exc:
                emit({"event": "result", "ok": False, "error": clean_error(exc) or "command failed"})
                if bridge.sock is not None and isinstance(exc, (ConnectionError, TimeoutError, ProtocolError, OSError)):
                    bridge.error = clean_error(exc) or "OpenRGB is not running"
                    bridge.close()
                    emit(bridge.state())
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
