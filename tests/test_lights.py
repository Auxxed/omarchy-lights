#!/usr/bin/python3 -I
"""Unit tests for the lights bridge. They do not touch the OpenRGB server."""

import importlib.util
import pathlib
import select
import socket
import struct
import threading
import unittest

PATH = pathlib.Path(__file__).resolve().parents[1] / "bridge" / "lights.py"
SPEC = importlib.util.spec_from_file_location("auxxed_lights", PATH)
lights = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lights)


def mode(name, color_mode, index=0):
    return {
        "index": index,
        "name": name,
        "acceptsColor": color_mode in (1, 2),
        "colorMode": color_mode,
        "colors": [],
        "colorsMin": 0,
        "colorsMax": 1,
        "flags": 0,
        "value": 0,
        "speedMin": 0,
        "speedMax": 0,
        "speed": 0,
        "brightnessMin": 0,
        "brightnessMax": 0,
        "brightness": 0,
        "direction": 0,
    }


def device(type_name, modes, color="#ffffff", name="Device"):
    return {
        "name": name,
        "typeName": type_name,
        "modes": modes,
        "color": color,
        "modeName": modes[0]["name"] if modes else "",
        "zones": [],
        "ledCount": 1,
        "activeMode": 0,
    }


class ChooseMode(unittest.TestCase):
    def test_board_solid_prefers_static(self):
        dev = device("motherboard", [mode("Direct", 1, 0), mode("Static", 2, 1), mode("Breathing", 2, 2)])
        picked = lights.choose_mode(dev, "solid")
        self.assertEqual(picked["name"], "Static")

    def test_keyboard_breathe_falls_back_to_direct(self):
        dev = device("keyboard", [mode("Direct", 1, 0)])
        picked = lights.choose_mode(dev, "breathe")
        self.assertEqual(picked["name"], "Direct")

    def test_memory_breathe_uses_firmware_mode(self):
        dev = device("dram", [mode("Static", 2, 0), mode("Breathing", 2, 1), mode("Off", 0, 2)])
        picked = lights.choose_mode(dev, "breathe")
        self.assertEqual(picked["name"], "Breathing")

    def test_off_mode_is_not_a_color_mode(self):
        dev = device("dram", [mode("Off", 0, 0), mode("Static", 2, 1)])
        picked = lights.choose_mode(dev, "solid")
        self.assertEqual(picked["name"], "Static")


class Groups(unittest.TestCase):
    def test_four_identical_sticks_are_one_group(self):
        sticks = [device("dram", [mode("Static", 2)], "#112233", "ENE DRAM") for _ in range(4)]
        folded = lights.fold_groups(sticks)
        self.assertEqual(len(folded), 1)
        self.assertEqual(folded[0]["id"], "memory")
        self.assertEqual(folded[0]["count"], 4)
        self.assertEqual(folded[0]["color"], "#112233")

    def test_order_and_no_device_names(self):
        devices = [
            device("dram", [mode("Static", 2)], name="ENE DRAM"),
            device("keyboard", [mode("Direct", 1)], name="SteelSeries Apex 7"),
            device("gpu", [mode("Direct", 1)], name="RTX"),
        ]
        folded = lights.fold_groups(devices)
        self.assertEqual([item["id"] for item in folded], ["keyboard", "gpu", "memory"])
        blob = str(folded)
        self.assertNotIn("SteelSeries", blob)
        self.assertNotIn("ENE", blob)


class Commands(unittest.TestCase):
    def test_hex(self):
        self.assertEqual(lights.parse_hex("#F3B77B"), "#f3b77b")
        self.assertEqual(lights.parse_hex("ff00aa"), "#ff00aa")
        with self.assertRaises(lights.CommandError):
            lights.parse_hex("red")

    def test_groups_reject_names(self):
        with self.assertRaises(lights.CommandError):
            lights.parse_groups({"ENE DRAM": True})
        self.assertEqual(lights.parse_groups({"memory": False, "keyboard": True}),
                         {"memory": False, "keyboard": True})

    def test_zones_keep_the_board_defaults(self):
        zones = lights.parse_zones(None)
        self.assertEqual(zones["Z590 AORUS PRO AX"]["D_LED1"], 29)
        self.assertEqual(zones["Z590 AORUS PRO AX"]["D_LED2"], 32)

    def test_mode_names_are_capped(self):
        self.assertEqual(lights._public_mode("Static"), "Static")
        self.assertEqual(lights._public_mode("<img>"), "img")
        self.assertEqual(lights._public_mode("x" * 80), "x" * 24)


class Brightness(unittest.TestCase):
    def test_scale(self):
        self.assertEqual(lights.scale("#ff8040", 100), "#ff8040")
        self.assertEqual(lights.scale("#ff8040", 50), "#804020")
        self.assertEqual(lights.scale("#ff8040", 0), "#000000")

    def test_parse(self):
        self.assertEqual(lights.parse_brightness(None), 100)
        self.assertEqual(lights.parse_brightness(42.4), 42)
        for bad in (True, -1, 101, "50", float("nan")):
            with self.assertRaises(lights.CommandError):
                lights.parse_brightness(bad)


class FakeSock:
    """Records what the bridge sends; never answers."""

    def __init__(self):
        self.sent = []

    def sendall(self, data):
        self.sent.append(struct.unpack_from("<4sIII", data)[2])


def paint_request(color="#ff0000", brightness=100, groups=None):
    return {"color": color, "look": "solid", "brightness": brightness,
            "groups": groups or {}, "zones": {}}


class Paint(unittest.TestCase):
    def bridge_with(self, *devices):
        b = lights.Bridge()
        b.sock = FakeSock()
        b.version = 4
        b.devices = list(devices)
        for i, dev in enumerate(b.devices):
            dev["index"] = i
        return b

    def test_active_per_led_mode_only_sends_leds(self):
        kb = device("keyboard", [mode("Direct", 1, 0)])
        kb["activeMode"] = 0
        b = self.bridge_with(kb)
        b.paint(paint_request())
        self.assertEqual(b.sock.sent, [lights.PKT_RGBCONTROLLER_UPDATELEDS])

    def test_mode_switch_and_mode_specific_send_the_mode(self):
        board = device("motherboard", [mode("Direct", 1, 0), mode("Static", 2, 1)])
        board["activeMode"] = 1
        ram = device("dram", [mode("Static", 1, 0)])
        ram["activeMode"] = -1
        b = self.bridge_with(board, ram)
        b.paint(paint_request())
        self.assertEqual(b.sock.sent, [lights.PKT_RGBCONTROLLER_UPDATEMODE,
                                       lights.PKT_RGBCONTROLLER_UPDATEMODE,
                                       lights.PKT_RGBCONTROLLER_UPDATELEDS])

    def test_state_reports_the_dimmed_color_and_dark_groups(self):
        kb = device("keyboard", [mode("Direct", 1, 0)])
        gpu = device("gpu", [mode("Direct", 1, 0)])
        b = self.bridge_with(kb, gpu)
        state = b.paint(paint_request("#ff0000", 50, {"gpu": False}))
        colors = {g["id"]: g["color"] for g in state["groups"]}
        self.assertEqual(colors, {"keyboard": "#800000", "gpu": "#000000"})
        self.assertEqual(b.last_paint["brightness"], 50)

    def test_a_group_can_have_its_own_color(self):
        kb = device("keyboard", [mode("Direct", 1, 0)])
        gpu = device("gpu", [mode("Direct", 1, 0)])
        ram = device("dram", [mode("Static", 2, 0)])
        b = self.bridge_with(kb, gpu, ram)
        request = paint_request("#ff0000", 50, {"memory": False})
        request["colors"] = {"gpu": "#00ff00", "memory": "#0000ff"}
        state = b.paint(request)
        colors = {g["id"]: g["color"] for g in state["groups"]}
        # Brightness dims the own color too; a dark group stays dark.
        self.assertEqual(colors, {"keyboard": "#800000", "gpu": "#008000", "memory": "#000000"})


def fx(name, color_mode, index, flags=0, speed=(0, 0), bright=(0, 0)):
    m = mode(name, color_mode, index)
    m["flags"] = flags
    m["speedMin"], m["speedMax"] = speed
    m["speed"] = speed[0]
    m["brightnessMin"], m["brightnessMax"] = bright
    m["brightness"] = bright[1]
    return m


SPEED = lights.MODE_FLAG_HAS_SPEED
BRIGHT = lights.MODE_FLAG_HAS_BRIGHTNESS
PER_LED = lights.MODE_FLAG_HAS_PER_LED_COLOR


def ram():
    # Like the ENE sticks here: speed runs backwards, from 4 (slow) to 0.
    return device("dram", [fx("Direct", 1, 0, PER_LED), fx("Static", 1, 1, PER_LED),
                           fx("Breathing", 1, 2, PER_LED | SPEED, (4, 0)),
                           fx("Spectrum Cycle", 0, 3, SPEED, (4, 0)),
                           fx("Rainbow", 0, 4, SPEED, (4, 0))])


def gpu():
    return device("gpu", [fx("Direct", 1, 0, PER_LED | BRIGHT, bright=(0, 99)),
                          fx("Color Cycle", 0, 1, SPEED, (0, 9)),
                          fx("Spectrum Cycle", 0, 2, SPEED | BRIGHT, (0, 9), (0, 99))])


class Effects(unittest.TestCase):
    def test_effects_of_each_device(self):
        self.assertEqual(lights.effects_of(ram()), ["solid", "breathe", "cycle", "rainbow"])
        self.assertEqual(lights.effects_of(gpu()), ["solid", "cycle", "rainbow"])
        self.assertEqual(lights.effects_of(device("keyboard", [mode("Direct", 1, 0)])), ["solid"])

    def test_close_stand_in_then_solid(self):
        # No Rainbow on the card: Spectrum Cycle stands in. No effect at all
        # on the keyboard: it stays on its solid mode.
        self.assertEqual(lights.choose_mode(gpu(), "rainbow")["name"], "Spectrum Cycle")
        self.assertEqual(lights.choose_mode(device("keyboard", [mode("Direct", 1, 0)]), "rainbow")["name"], "Direct")

    def test_speed_maps_slow_to_fast_either_way(self):
        rainbow = lights.choose_mode(ram(), "rainbow")
        self.assertEqual(lights.tune(rainbow, None, 0)["speed"], 4)
        self.assertEqual(lights.tune(rainbow, None, 100)["speed"], 0)
        cycle = lights.choose_mode(gpu(), "cycle")
        self.assertEqual(lights.tune(cycle, None, 100)["speed"], 9)

    def test_brightness_goes_to_the_mode_only_when_color_cannot_carry_it(self):
        spectrum = lights.choose_mode(gpu(), "rainbow")
        self.assertEqual(lights.tune(spectrum, None, 50, 50)["brightness"], 50)
        direct = gpu()["modes"][0]
        self.assertEqual(lights.tune(direct, "#ff0000", 50, 50)["brightness"], 99)

    def test_fold_groups_reports_effects(self):
        state = lights.fold_groups([ram(), ram(), gpu()])
        self.assertEqual({g["id"]: g["effects"] for g in state},
                         {"gpu": ["solid", "cycle", "rainbow"], "memory": ["solid", "breathe", "cycle", "rainbow"]})

    def test_parse(self):
        req = lights.parse_paint({"op": "paint", "color": "#ffffff", "look": "rainbow", "speed": 80,
                                  "effects": {"keyboard": "solid", "gpu": "cycle"}})
        self.assertEqual((req["look"], req["speed"], req["effects"]), ("rainbow", 80, {"keyboard": "solid", "gpu": "cycle"}))
        self.assertEqual(lights.parse_paint({"op": "paint", "color": "#ffffff"})["speed"], 50)
        for bad in ({"look": "disco"}, {"effects": {"gpu": "disco"}}, {"effects": {"Graphics": "cycle"}},
                    {"speed": 101}, {"speed": True}):
            cmd = {"op": "paint", "color": "#ffffff"}
            cmd.update(bad)
            with self.assertRaises(lights.CommandError):
                lights.parse_paint(cmd)


class EffectPaint(Paint):
    def test_mode_is_written_once_then_only_on_change(self):
        stick = ram()
        stick["activeMode"] = 1
        b = self.bridge_with(stick)
        request = paint_request("#ff0000")
        request.update({"look": "rainbow", "speed": 50})
        b.paint(request)
        self.assertEqual(b.sock.sent, [lights.PKT_RGBCONTROLLER_UPDATEMODE])
        b.sock.sent.clear()
        request = dict(request, color="#00ff00")   # a color drag does not restart it
        b.paint(request)
        self.assertEqual(b.sock.sent, [])
        b.paint(dict(request, speed=90))
        self.assertEqual(b.sock.sent, [lights.PKT_RGBCONTROLLER_UPDATEMODE])

    def test_own_effect_beats_the_shared_one(self):
        card, stick = gpu(), ram()
        b = self.bridge_with(card, stick)
        request = paint_request("#ff0000")
        request.update({"look": "breathe", "effects": {"gpu": "cycle"}})
        b.paint(request)
        self.assertEqual((card["modeName"], stick["modeName"]), ("Spectrum Cycle", "Breathing"))

    def test_off_is_solid_black_even_with_an_effect(self):
        stick = ram()
        b = self.bridge_with(stick)
        request = paint_request("#ff0000", groups={"memory": False})
        request["look"] = "rainbow"
        b.paint(request)
        self.assertEqual((stick["modeName"], stick["color"]), ("Static", "#000000"))

    def test_active_direct_is_not_rewritten(self):
        kb = device("keyboard", [mode("Direct", 1, 0)])
        b = self.bridge_with(kb)
        b.paint(paint_request())
        self.assertEqual(b.sock.sent, [lights.PKT_RGBCONTROLLER_UPDATELEDS])


class Colors(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(lights.parse_colors(None), {})
        self.assertEqual(lights.parse_colors({"gpu": "#ABCDEF"}), {"gpu": "#abcdef"})
        for bad in ([], {"Graphics": "#ffffff"}, {"gpu": "red"}, {"gpu": None}):
            with self.assertRaises(lights.CommandError):
                lights.parse_colors(bad)

    def test_paint_command_carries_colors(self):
        req = lights.parse_paint({"op": "paint", "color": "#ffffff", "colors": {"keyboard": "#ff0000"}})
        self.assertEqual(req["colors"], {"keyboard": "#ff0000"})


def controller_blob(type_index, name, leds):
    """A minimal protocol 4 controller data packet with one per-LED mode."""
    w = lights.Writer()
    w.i32(type_index)
    for text in (name, "Vendor", "", "", "", ""):
        w.string(text)
    w.u16(1)             # modes
    w.i32(0)             # active mode
    w.string("Direct")
    for value in (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0):
        w.u32(value)     # value, flags, speeds, brightness range, colors range, speed, brightness, direction
    w.u32(1)             # per-LED colors
    w.u16(0)
    w.u16(1)             # zones
    w.string("Zone")
    w.i32(0)
    w.u32(leds)
    w.u32(leds)
    w.u32(leds)
    w.u16(0)             # matrix
    w.u16(0)             # segments
    w.u16(leds)
    for i in range(leds):
        w.string("LED %d" % i)
        w.u32(i)
    w.u16(leds)
    for _ in range(leds):
        w.color("#123456")
    body = w.bytes()
    return struct.pack("<I", len(body) + 4) + body


class FakeServer(threading.Thread):
    """Just enough of the OpenRGB SDK server for one client."""

    def __init__(self, devices):
        super().__init__(daemon=True)
        self.devices = devices
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        self.received = []
        self.conn = None
        self.ready = threading.Event()

    def reply(self, dev, pkt, payload):
        self.conn.sendall(struct.pack("<4sIII", b"ORGB", dev, pkt, len(payload)) + payload)

    def run(self):
        self.conn, _ = self.listener.accept()
        self.ready.set()
        buf = b""
        while True:
            try:
                chunk = self.conn.recv(65536)
            except OSError:
                return
            if not chunk:
                return
            buf += chunk
            while len(buf) >= 16:
                _m, dev, pkt, size = struct.unpack_from("<4sIII", buf)
                if len(buf) < 16 + size:
                    break
                buf = buf[16 + size:]
                self.received.append(pkt)
                if pkt == lights.PKT_REQUEST_PROTOCOL_VERSION:
                    self.reply(0, pkt, struct.pack("<I", 4))
                elif pkt == lights.PKT_REQUEST_CONTROLLER_COUNT:
                    self.reply(0, pkt, struct.pack("<I", len(self.devices)))
                elif pkt == lights.PKT_REQUEST_CONTROLLER_DATA:
                    self.reply(dev, pkt, self.devices[dev])


class LiveServer(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer([controller_blob(5, "Keyboard", 3)])
        self.server.start()
        self.old_port = lights.PORT
        lights.PORT = self.server.port
        self.bridge = lights.Bridge()
        self.bridge.connect()
        self.server.ready.wait(2)

    def tearDown(self):
        lights.PORT = self.old_port
        self.bridge.close()
        if self.server.conn is not None:
            self.server.conn.close()
        self.server.listener.close()

    def wait_readable(self):
        r, _, _ = select.select([self.bridge.sock], [], [], 2)
        self.assertTrue(r, "server sent nothing")

    def test_parses_the_controller(self):
        groups = self.bridge.state()["groups"]
        self.assertEqual([(g["id"], g["color"]) for g in groups], [("keyboard", "#123456")])

    def test_device_list_update_is_noticed(self):
        self.bridge.paint(paint_request("#00ff00"))
        self.server.devices.append(controller_blob(2, "GPU", 1))
        self.server.reply(0, lights.PKT_DEVICE_LIST_UPDATED, b"")
        self.wait_readable()
        self.assertTrue(self.bridge.drain())
        self.bridge.refresh_all()
        state = self.bridge.repaint()
        self.assertEqual({g["id"]: g["color"] for g in state["groups"]},
                         {"keyboard": "#00ff00", "gpu": "#00ff00"})

    def test_server_going_away_raises(self):
        self.server.conn.shutdown(socket.SHUT_RDWR)
        self.wait_readable()
        with self.assertRaises(ConnectionError):
            self.bridge.drain()


if __name__ == "__main__":
    unittest.main()
