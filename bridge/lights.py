#!/usr/bin/python3 -I
"""Talk to the local OpenRGB server and paint whole devices one color.

The shell has no TCP sockets, so this process is the socket. It accepts one
JSON command per line on stdin and writes one JSON event per line on stdout.

Effects (breathe, cycle, rainbow, ...) use the controllers' own firmware modes
when available. USB peripherals whose OpenRGB controller only exposes a per-LED
Direct mode (such as the SteelSeries Apex 7) animate unsupported effects in
software over Direct frames, using the device's LED matrix layout when present.
Other devices without the effect, or a close stand-in, stay solid.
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

from collections import Counter
import colorsys
import json
import math
import os
import random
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

# Software animation for USB peripherals that lack a firmware effect and expose
# a per-LED Direct mode. Idle (0 fps) when solid or dark.
ANIM_INTERVAL = 1.0 / 25.0
ANIM_MAX_DT = 0.25
SOFTWARE_ANIMATION_TYPES = {"keyboard", "mouse", "headset"}

# Base cycles (or random key steps) per second at speed=50.
EFFECT_RATES = {
    "breathe": 0.25,
    "flash": 0.85,
    "doubleflash": 0.625,
    "chase": 0.5,
    "cycle": 0.1,
    "rainbow": 0.25,
    "random": 4.0,
}

MAGIC = b"ORGB"
HEADER = struct.Struct("<4sIII")
_U16 = struct.Struct("<H")
_U32 = struct.Struct("<I")
_I32 = struct.Struct("<i")
_RGB0 = struct.Struct("<BBBB")
_HDR_LEDS = struct.Struct("<IH")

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


def direct_mode(dev):
    """A per-LED Direct mode safe for software animation, or None.

    Restricted to USB peripherals so SMBus/I2C controllers (motherboard, DRAM,
    GPU) keep using their own firmware modes.
    """
    if dev.get("typeName") not in SOFTWARE_ANIMATION_TYPES:
        return None
    if not dev.get("ledCount"):
        return None
    for mode in dev.get("modes") or []:
        name = str(mode.get("name") or "").strip().lower()
        flags = int(mode.get("flags") or 0)
        per_led = mode.get("colorMode") == MODE_COLORS_PER_LED or bool(flags & MODE_FLAG_HAS_PER_LED_COLOR)
        if name == "direct" and per_led:
            return mode
    return None


def needs_software_effect(dev, effect):
    """True when an effect should run in software over the device's Direct mode."""
    return effect != "solid" and effect in EFFECTS and effect_mode(dev, effect) is None and direct_mode(dev) is not None


def effects_of(dev):
    if direct_mode(dev) is not None:
        return list(EFFECT_ORDER)
    out = ["solid"]
    for effect in EFFECT_ORDER[1:]:
        if effect_mode(dev, effect) is not None:
            out.append(effect)
    return out


def choose_mode(dev, look):
    """Pick the hardware mode for look.

    Motherboard and memory prefer Static. On several Gigabyte boards Direct
    ignores the red/green swap OpenRGB recorded for the zone, and Static
    honors it. The keyboard and GPU have Direct as their solid color mode, and
    Direct-capable USB peripherals also run software effects through it when
    they lack a firmware mode.
    """
    if look != "solid":
        found = effect_mode(dev, look)
        if found is not None:
            return found
        direct = direct_mode(dev)
        if direct is not None:
            return direct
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
    return "breathe" in effects_of(dev)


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
        effs = effects_of(dev)
        if "breathe" in effs:
            bucket["canBreathe"] = True
        bucket["effects"].update(effs)
    ordered = []
    for gid in GROUP_ORDER:
        bucket = buckets.get(gid)
        if bucket is None:
            continue
        colors = bucket["colors"]
        modes = bucket["modes"]
        color = ""
        if colors:
            counts = Counter(colors)
            color = counts.most_common(1)[0][0]
            if color == "#000000" and len(counts) > 1:
                del counts["#000000"]
                color = counts.most_common(1)[0][0]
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

    def _take(self, s):
        end = self.pos + s.size
        if end > len(self.data):
            raise ProtocolError("short packet")
        value = s.unpack_from(self.data, self.pos)[0]
        self.pos = end
        return value

    def u16(self):
        return self._take(_U16)

    def u32(self):
        return self._take(_U32)

    def i32(self):
        return self._take(_I32)

    def skip(self, n):
        if n < 0 or self.pos + n > len(self.data):
            raise ProtocolError("short packet")
        self.pos += n

    def string(self):
        n = self._take(_U16)
        if n > 4096:
            raise ProtocolError("string too long")
        end = self.pos + n
        if end > len(self.data):
            raise ProtocolError("short packet")
        raw = self.data[self.pos:end]
        self.pos = end
        return raw.split(b"\0", 1)[0].decode("utf-8", "replace")

    def skip_string(self):
        n = self._take(_U16)
        if n > 4096:
            raise ProtocolError("string too long")
        end = self.pos + n
        if end > len(self.data):
            raise ProtocolError("short packet")
        self.pos = end

    def u32_array(self, count):
        size = count * 4
        end = self.pos + size
        if end > len(self.data):
            raise ProtocolError("short packet")
        vals = struct.unpack_from(f"<{count}I", self.data, self.pos)
        self.pos = end
        return vals

    def color(self):
        end = self.pos + 4
        if end > len(self.data):
            raise ProtocolError("short packet")
        r, g, b, _pad = _RGB0.unpack_from(self.data, self.pos)
        self.pos = end
        return "#%02x%02x%02x" % (r, g, b)


class Writer:
    def __init__(self):
        self.parts = []

    def u16(self, v):
        self.parts.append(_U16.pack(v & 0xFFFF))

    def u32(self, v):
        self.parts.append(_U32.pack(v & 0xFFFFFFFF))

    def i32(self, v):
        self.parts.append(_I32.pack(int(v)))

    def string(self, s):
        raw = str(s).encode("utf-8") + b"\0"
        if len(raw) > 4096:
            raise ProtocolError("string too long")
        self.u16(len(raw))
        self.parts.append(raw)

    def color(self, hexstr):
        h = parse_hex(hexstr)[1:]
        self.parts.append(_RGB0.pack(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 0))

    def bytes(self):
        return b"".join(self.parts)


def _linear_positions(count):
    if count <= 0:
        return []
    denom = max(1, count - 1)
    return [i / denom for i in range(count)]


def _led_positions(zones, zone_matrices, num_leds):
    """Normalized horizontal position [0.0, 1.0] for each LED, using a zone's
    matrix layout when present and linear index order otherwise."""
    if num_leds <= 0:
        return []
    pos = [None] * num_leds
    offset = 0
    for zone, matrix in zip(zones, zone_matrices):
        count = int(zone.get("ledsCount") or 0)
        if matrix is not None:
            mh, mw, cells = matrix
            denom = max(1, mw - 1)
            col_x = [col / denom for col in range(mw)]
            idx_cell = 0
            for _row in range(mh):
                for x in col_x:
                    cell = cells[idx_cell]
                    idx_cell += 1
                    if cell != 0xFFFFFFFF:
                        idx = offset + cell
                        if 0 <= idx < num_leds and pos[idx] is None:
                            pos[idx] = x
        offset += count
    denom = max(1, num_leds - 1)
    return [i / denom if v is None else v for i, v in enumerate(pos)]


def parse_controller(data, version, index):
    r = Reader(data)
    r.u32()
    dev_type = r.i32()
    name = r.string()
    vendor = r.string() if version >= 1 else ""
    r.skip_string()  # description
    r.skip_string()  # version
    r.skip_string()  # serial
    r.skip_string()  # location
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
    zone_matrices = []
    for _i in range(num_zones):
        zone = {"name": r.string(), "type": r.i32(), "ledsMin": r.u32(), "ledsMax": r.u32(), "ledsCount": r.u32()}
        matrix_len = r.u16()
        matrix = None
        if matrix_len:
            if matrix_len > 65535:
                raise ProtocolError("matrix too large")
            end = r.pos + matrix_len
            if end > len(r.data):
                raise ProtocolError("short packet")
            if matrix_len >= 8:
                mh = r.u32()
                mw = r.u32()
                if mh > 0 and mw > 0 and mh <= 128 and mw <= 256 and 8 + mh * mw * 4 <= matrix_len:
                    matrix = (mh, mw, r.u32_array(mh * mw))
            r.pos = end
        if version >= 4:
            num_segments = r.u16()
            if num_segments > 64:
                raise ProtocolError("too many segments")
            for _s in range(num_segments):
                r.skip_string()
                r.skip(12)
        if version >= 5:
            r.skip(4)
        zones.append(zone)
        zone_matrices.append(matrix)
    num_leds = r.u16()
    if num_leds > 2048:
        raise ProtocolError("too many leds")
    pos = r.pos
    data_len = len(data)
    u16_unpack = _U16.unpack_from
    for _n in range(num_leds):
        if pos + 2 > data_len:
            raise ProtocolError("short packet")
        slen = u16_unpack(data, pos)[0]
        if slen > 4096:
            raise ProtocolError("string too long")
        pos += 2 + slen + 4
        if pos > data_len:
            raise ProtocolError("short packet")
    r.pos = pos
    num_colors = r.u16()
    if num_colors > 4096:
        raise ProtocolError("too many colors")
    type_name = DEVICE_TYPES[dev_type] if 0 <= dev_type < len(DEVICE_TYPES) else "unknown"
    active = modes[active_mode] if 0 <= active_mode < len(modes) else None
    color = ""
    if active and active["colorMode"] == MODE_COLORS_PER_LED and num_colors:
        raw_colors = r.u32_array(num_colors)
        counts = Counter(raw_colors) if max(raw_colors) <= 0xFFFFFF else Counter(c & 0xFFFFFF for c in raw_colors)
        top = counts.most_common(1)[0][0]
        color = "#%02x%02x%02x" % (top & 0xFF, (top >> 8) & 0xFF, (top >> 16) & 0xFF)
    else:
        r.skip(num_colors * 4)
        if active and active["colors"]:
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
        "ledX": _led_positions(zones, zone_matrices, num_leds),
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
    r, g, b = hex_to_rgb(color)
    return leds_solid_rgb_payload(r, g, b, count)


def hex_to_rgb(color):
    h = parse_hex(color)[1:]
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def leds_solid_rgb_payload(r, g, b, count):
    if count < 1 or count > 2048:
        raise CommandError("led count out of range")
    return _HDR_LEDS.pack(6 + 4 * count, count) + _RGB0.pack(r, g, b, 0) * count


def leds_rgb_payload(rgbs):
    count = len(rgbs)
    if count < 1 or count > 2048:
        raise CommandError("led count out of range")
    buf = bytearray(6 + 4 * count)
    _HDR_LEDS.pack_into(buf, 0, 6 + 4 * count, count)
    off = 6
    for r, g, b in rgbs:
        buf[off] = r
        buf[off + 1] = g
        buf[off + 2] = b
        off += 4
    return bytes(buf)


def speed_scale(speed):
    """0 -> 0.25x, 50 -> 1.0x, 100 -> 4.0x."""
    s = max(0.0, min(100.0, float(speed)))
    return 2.0 ** ((s - 50.0) / 25.0)


def _hsv_to_rgb255(h, s, v):
    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return int(round(r * 255)), int(round(g * 255)), int(round(b * 255))


def _write_hsv1_rgb(buf, off, h, val, vi):
    h6 = (h % 1.0) * 6.0
    i = int(h6)
    f = h6 - i
    i %= 6
    if i == 0:
        buf[off] = vi
        buf[off + 1] = int(round((val * f) * 255.0))
        buf[off + 2] = 0
    elif i == 1:
        buf[off] = int(round((val * (1.0 - f)) * 255.0))
        buf[off + 1] = vi
        buf[off + 2] = 0
    elif i == 2:
        buf[off] = 0
        buf[off + 1] = vi
        buf[off + 2] = int(round((val * f) * 255.0))
    elif i == 3:
        buf[off] = 0
        buf[off + 1] = int(round((val * (1.0 - f)) * 255.0))
        buf[off + 2] = vi
    elif i == 4:
        buf[off] = int(round((val * f) * 255.0))
        buf[off + 1] = 0
        buf[off + 2] = vi
    else:
        buf[off] = vi
        buf[off + 1] = 0
        buf[off + 2] = int(round((val * (1.0 - f)) * 255.0))


def render_software_frame(anim, dev):
    """Build an UPDATELEDS payload for one frame of a software effect."""
    count = int(dev.get("ledCount") or 0)
    if count < 1 or count > 2048:
        raise CommandError("led count out of range")
    look = anim["look"]
    phase = anim["phase"]
    if look == "breathe":
        level = ((1.0 + math.cos(2.0 * math.pi * phase)) * 0.5) ** 1.5
        r, g, b = anim["rgb"]
        return leds_solid_rgb_payload(
            int(round(r * level)), int(round(g * level)), int(round(b * level)), count
        )
    if look == "flash":
        r, g, b = anim["rgb"] if (phase % 1.0) < 0.5 else (0, 0, 0)
        return leds_solid_rgb_payload(r, g, b, count)
    if look == "doubleflash":
        p = phase % 1.0
        r, g, b = anim["rgb"] if (p < 0.14 or 0.28 <= p < 0.42) else (0, 0, 0)
        return leds_solid_rgb_payload(r, g, b, count)
    if look == "chase":
        r, g, b = anim["rgb"]
        head = phase % 1.0
        positions = dev.get("ledX")
        if not positions or len(positions) != count:
            positions = _linear_positions(count)
        buf = bytearray(6 + 4 * count)
        _HDR_LEDS.pack_into(buf, 0, 6 + 4 * count, count)
        off = 6
        for x in positions:
            d = (head - x) % 1.0
            if d < 0.08:
                buf[off] = r
                buf[off + 1] = g
                buf[off + 2] = b
            elif d < 0.38:
                t = (0.38 - d) / 0.30
                level = t * t
                buf[off] = int(round(r * level))
                buf[off + 1] = int(round(g * level))
                buf[off + 2] = int(round(b * level))
            off += 4
        return bytes(buf)
    val = max(0.0, min(100.0, float(anim["brightness"]))) / 100.0
    if look == "cycle":
        r, g, b = _hsv_to_rgb255(phase % 1.0, 1.0, val)
        return leds_solid_rgb_payload(r, g, b, count)
    vi = int(round(val * 255.0))
    if look == "rainbow":
        positions = dev.get("ledX")
        if not positions or len(positions) != count:
            positions = _linear_positions(count)
        buf = bytearray(6 + 4 * count)
        _HDR_LEDS.pack_into(buf, 0, 6 + 4 * count, count)
        off = 6
        v255 = val * 255.0
        for x in positions:
            h6 = ((x - phase) % 1.0) * 6.0
            i = int(h6)
            f = h6 - i
            i %= 6
            if i == 0:
                buf[off] = vi
                buf[off + 1] = int(v255 * f + 0.5)
            elif i == 1:
                buf[off] = int(v255 * (1.0 - f) + 0.5)
                buf[off + 1] = vi
            elif i == 2:
                buf[off + 1] = vi
                buf[off + 2] = int(v255 * f + 0.5)
            elif i == 3:
                buf[off + 1] = int(v255 * (1.0 - f) + 0.5)
                buf[off + 2] = vi
            elif i == 4:
                buf[off] = int(v255 * f + 0.5)
                buf[off + 2] = vi
            else:
                buf[off] = vi
                buf[off + 2] = int(v255 * (1.0 - f) + 0.5)
            off += 4
        return bytes(buf)
    if look == "random":
        hues = anim.get("hues")
        buf = anim.get("_rand_buf")
        rebuild = not hues or len(hues) != count
        if rebuild:
            hues = [anim["rng"].random() for _ in range(count)]
            anim["hues"] = hues
            buf = None
        if buf is None or len(buf) != 6 + 4 * count or anim.get("_rand_val") != val:
            buf = bytearray(6 + 4 * count)
            _HDR_LEDS.pack_into(buf, 0, 6 + 4 * count, count)
            off = 6
            for h in hues:
                _write_hsv1_rgb(buf, off, h, val, vi)
                off += 4
            anim["_rand_buf"] = buf
            anim["_rand_val"] = val
            anim["_rand_bytes"] = None
        step = int(phase)
        last_step = anim.get("last_step", 0)
        if step > last_step:
            ticks = min(step - last_step, 4)
            picks = max(1, count // 6)
            rng = anim["rng"]
            for _ in range(ticks):
                for _p in range(picks):
                    idx = rng.randrange(count)
                    h = rng.random()
                    hues[idx] = h
                    _write_hsv1_rgb(buf, 6 + 4 * idx, h, val, vi)
            anim["last_step"] = step
            anim["_rand_bytes"] = None
        cached = anim.get("_rand_bytes")
        if cached is None:
            cached = bytes(buf)
            anim["_rand_bytes"] = cached
        return cached
    r, g, b = anim["rgb"]
    return leds_solid_rgb_payload(r, g, b, count)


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
        # dev_index -> software animation state; idle when empty.
        self.animated = {}
        self.anim_due = None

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
        self.animated = {}
        self.anim_due = None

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
        self._sync_animated_devices()

    def _sync_animated_devices(self):
        by_idx = {dev["index"]: dev for dev in self.devices}
        for idx, anim in list(self.animated.items()):
            dev = by_idx.get(idx)
            if dev is None or direct_mode(dev) is None:
                self.animated.pop(idx, None)
                continue
            wears = EFFECTS[anim["look"]]["color"]
            dev["color"] = anim["color"] if wears else ""
        if not self.animated:
            self.anim_due = None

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
                if isinstance(size, bool) or not isinstance(size, int):
                    continue
                if size < int(zone["ledsMin"]) or size > int(zone["ledsMax"]) or size > 512:
                    continue
                self.send(dev["index"], PKT_RGBCONTROLLER_RESIZEZONE, struct.pack("<II", zone_index, size))
                changed = True
        if changed:
            self.refresh_all()

    def paint_device(self, dev, color, look, speed=None, brightness=None, now=None):
        effective_look = "solid" if color == "#000000" else look
        software = needs_software_effect(dev, effective_look)
        mode = direct_mode(dev) if software else choose_mode(dev, effective_look)
        if mode is None:
            raise CommandError("no color mode")
        wears = EFFECTS[effective_look]["color"] if software else takes_color(mode)
        tuned = tune(mode, color if (not software and wears) else (color if software else None),
                     None if software else speed, None if software else brightness)
        per_led = tuned["colorMode"] == MODE_COLORS_PER_LED
        # Only write the mode when it would change something. Rewriting it on
        # every step of a slider makes the RAM flicker and restarts effects.
        # Until something is sent, the controller has the mode as reported.
        payload = mode_payload(tuned, self.version, color if (not software and wears) else None)
        sent = dev.get("sentMode")
        if sent is None and dev.get("activeMode") == mode["index"]:
            sent = mode_payload(mode, self.version, None)
        mode_changed = payload != sent
        if mode_changed:
            self.send(dev["index"], PKT_RGBCONTROLLER_UPDATEMODE, payload)
            dev["sentMode"] = payload
        if software:
            now = time.monotonic() if now is None else now
            idx = dev["index"]
            anim = self.animated.get(idx)
            eff_speed = 50 if speed is None else speed
            eff_brightness = 100 if brightness is None else brightness
            if anim is not None and anim["look"] == effective_look:
                dt = max(0.0, min(ANIM_MAX_DT, now - anim["last_time"]))
                anim["phase"] += dt * EFFECT_RATES.get(effective_look, 0.25) * speed_scale(anim["speed"])
                anim["last_time"] = now
                anim["color"] = color
                anim["rgb"] = hex_to_rgb(color)
                anim["brightness"] = eff_brightness
                anim["speed"] = eff_speed
            else:
                anim = {
                    "look": effective_look,
                    "color": color,
                    "rgb": hex_to_rgb(color),
                    "brightness": eff_brightness,
                    "speed": eff_speed,
                    "phase": 0.0,
                    "last_time": now,
                    "rng": random.Random(),
                    "last_step": 0,
                    "last_payload": None,
                }
                self.animated[idx] = anim
            frame = render_software_frame(anim, dev)
            if mode_changed or frame != anim["last_payload"]:
                self.send(idx, PKT_RGBCONTROLLER_UPDATELEDS, frame)
                anim["last_payload"] = frame
        else:
            self.animated.pop(dev["index"], None)
            if per_led and dev["ledCount"]:
                self.send(dev["index"], PKT_RGBCONTROLLER_UPDATELEDS, leds_payload(color, dev["ledCount"]))
        dev["activeMode"] = mode["index"]
        dev["modeName"] = mode["name"]
        dev["color"] = color if wears else ""

    def paint(self, request, now=None):
        if self.sock is None:
            raise CommandError(self.error or "not connected")
        self.last_paint = request
        # Any paint ends a flash: a change to the lights wins.
        self.flashing = None
        return self.show(request, now=now)

    def show(self, request, now=None):
        """Put a request on the devices without remembering it. A flash
        frame goes only through here, so it never becomes the look."""
        self.ensure_zones(request["zones"])
        own = request.get("colors") or {}
        own_effects = request.get("effects") or {}
        now = time.monotonic() if now is None else now
        errors = []
        valid_indices = set()
        for dev in self.devices:
            gid = group_id(dev)
            if not gid:
                continue
            valid_indices.add(dev["index"])
            enabled = request["groups"].get(gid, True)
            color = scale(own.get(gid, request["color"]), request["brightness"])
            try:
                self.paint_device(dev, color if enabled else "#000000",
                                  own_effects.get(gid, request["look"]),
                                  request.get("speed", 50), request["brightness"], now=now)
            except CommandError as exc:
                errors.append(clean_error(exc))
        for idx in list(self.animated):
            if idx not in valid_indices:
                self.animated.pop(idx, None)
        self.anim_due = (now + ANIM_INTERVAL) if self.animated else None
        self.error = errors[0] if errors else ""
        return self.state()

    def step_animation(self, now):
        """Advance any software-animated Direct devices by one frame if due."""
        if not self.animated or self.sock is None:
            self.anim_due = None
            return False
        if self.anim_due is not None and now < self.anim_due:
            return False
        by_idx = {dev["index"]: dev for dev in self.devices}
        sent_any = False
        for idx, anim in list(self.animated.items()):
            dev = by_idx.get(idx)
            if dev is None or not dev.get("ledCount"):
                self.animated.pop(idx, None)
                continue
            dt = max(0.0, min(ANIM_MAX_DT, now - anim["last_time"]))
            anim["last_time"] = now
            anim["phase"] += dt * EFFECT_RATES.get(anim["look"], 0.25) * speed_scale(anim["speed"])
            frame = render_software_frame(anim, dev)
            if frame != anim["last_payload"]:
                self.send(idx, PKT_RGBCONTROLLER_UPDATELEDS, frame)
                anim["last_payload"] = frame
                sent_any = True
        if self.animated:
            next_due = (self.anim_due + ANIM_INTERVAL) if self.anim_due is not None else (now + ANIM_INTERVAL)
            if next_due <= now:
                next_due = now + ANIM_INTERVAL
            self.anim_due = next_due
        else:
            self.anim_due = None
        return sent_any

    def repaint(self):
        """Put the last color back, after OpenRGB restarted, a device came
        back, or the machine woke up and the controllers forgot it."""
        if self.last_paint is not None and self.sock is not None:
            for anim in self.animated.values():
                anim["last_payload"] = None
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
            self.show(flash_frame(self.last_paint, f["color"]), now=now)
            f["lit"] = True
            f["due"] = now + FLASH_ON
            return None
        f["left"] -= 1
        f["lit"] = False
        f["due"] = now + FLASH_BACK
        done = f["left"] <= 0
        if done:
            self.flashing = None
        state = self.show(self.last_paint, now=now)
        return state if done else None

    def end_flash(self):
        """Stop a flash early, putting the last paint back if the color is
        showing (the shell quitting mid-flash)."""
        f, self.flashing = self.flashing, None
        if f is None or not f["lit"] or self.sock is None or self.last_paint is None:
            return None
        return self.show(self.last_paint)


def _parse_group_map(value, label, convert):
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 16:
        raise CommandError(label)
    out = {}
    for key, item in value.items():
        if not isinstance(key, str) or key not in GROUP_ORDER:
            raise CommandError(label)
        out[key] = convert(item)
    return out


def parse_groups(value):
    def _bool(v):
        if not isinstance(v, bool):
            raise CommandError("invalid groups")
        return v
    return _parse_group_map(value, "invalid groups", _bool)


def parse_colors(value):
    return _parse_group_map(value, "invalid colors", parse_hex)


def parse_effects(value):
    def _effect(v):
        if v not in EFFECTS:
            raise CommandError("invalid effects")
        return v
    return _parse_group_map(value, "invalid effects", _effect)


def _parse_percent(value, default, label):
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CommandError(label)
    if value != value or value < 0 or value > 100:
        raise CommandError(label)
    return int(round(value))


def parse_speed(value):
    return _parse_percent(value, 50, "invalid speed")


def parse_zones(value):
    merged = {name: dict(zones) for name, zones in DEFAULT_ZONES.items()}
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
            if isinstance(size, bool) or not isinstance(size, int) or size < 1 or size > 512:
                raise CommandError("invalid zones")
            clean[zone] = size
        merged.setdefault(name, {}).update(clean)
    return merged


def parse_brightness(value):
    return _parse_percent(value, 100, "invalid brightness")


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

        if bridge.animated:
            try:
                bridge.step_animation(time.monotonic())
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
        if bridge.anim_due is not None:
            timeout = max(0.0, min(timeout, bridge.anim_due - time.monotonic()))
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
