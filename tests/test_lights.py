#!/usr/bin/python3 -I
"""Unit tests for the lights bridge. They do not touch the OpenRGB server."""

import importlib.util
import os
import pathlib
import queue
import select
import socket
import struct
import threading
import time
import unittest
from unittest import mock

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
        self.packets = []

    def sendall(self, data):
        _magic, dev, pkt, size = struct.unpack_from("<4sIII", data)
        self.sent.append(pkt)
        self.packets.append((dev, pkt, data[16:16 + size]))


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
        self.assertEqual(lights.effects_of(device("keyboard", [mode("Direct", 1, 0)])), lights.EFFECT_ORDER)
        self.assertEqual(lights.effects_of(device("keyboard", [mode("Static", 2, 0)])), ["solid"])

    def test_close_stand_in_then_solid(self):
        # No Rainbow on the card: Spectrum Cycle stands in. On a Direct-only
        # keyboard, software animation runs through Direct.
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


def keyboard():
    return device("keyboard", [mode("Direct", 1, 0)])


class Flash(unittest.TestCase):
    bridge_with = Paint.bridge_with

    def look(self, b):
        return {g["id"]: (g["color"], g["mode"]) for g in b.state()["groups"]}

    def run_flash(self, b, color, times, now=0.0):
        """Every frame of a flash on a fake clock, and how long it took."""
        start = now
        b.flash(color, times, now)
        frames = [self.look(b)]
        while b.flashing is not None:
            now = b.flashing["due"]
            b.step_flash(now)
            frames.append(self.look(b))
        return frames, now - start

    def test_pulses_then_puts_the_look_back(self):
        kb, card = keyboard(), gpu()
        b = self.bridge_with(kb, card)
        b.paint(dict(paint_request("#00ff00"), effects={"gpu": "cycle"}))
        before = self.look(b)
        frames, took = self.run_flash(b, "#ff6a1a", 3)
        lit = {"keyboard": ("#ff6a1a", "Direct"), "gpu": ("#ff6a1a", "Direct")}
        self.assertEqual(frames, [lit, before] * 3)
        self.assertEqual(before["gpu"], ("", "Spectrum Cycle"))
        self.assertAlmostEqual(took, 3 * lights.FLASH_ON + 2 * lights.FLASH_BACK)

    def test_an_effect_comes_back_as_it_was(self):
        stick = ram()
        b = self.bridge_with(stick)
        b.paint(dict(paint_request("#ffffff"), look="rainbow", speed=100))
        rainbow = stick["sentMode"]
        b.sock.sent.clear()
        self.run_flash(b, "#ff0000", 1)
        # Static with the color, then the same Rainbow at the same speed.
        self.assertEqual(b.sock.sent, [lights.PKT_RGBCONTROLLER_UPDATEMODE,
                                       lights.PKT_RGBCONTROLLER_UPDATELEDS,
                                       lights.PKT_RGBCONTROLLER_UPDATEMODE])
        self.assertEqual(stick["modeName"], "Rainbow")
        self.assertEqual(stick["sentMode"], rainbow)

    def test_a_second_flash_starts_over_and_ends_on_the_look(self):
        kb = keyboard()
        b = self.bridge_with(kb)
        b.paint(paint_request("#00ff00"))
        b.flash("#ff0000", 3, 0.0)
        self.assertEqual(kb["color"], "#ff0000")
        # Arrives while red is showing: red must not become what comes back.
        frames, _ = self.run_flash(b, "#0000ff", 2, 0.1)
        self.assertEqual([f["keyboard"][0] for f in frames], ["#0000ff", "#00ff00"] * 2)
        self.assertIsNone(b.flashing)
        self.assertEqual(b.last_paint["color"], "#00ff00")

    def test_a_flash_is_never_the_look(self):
        kb = keyboard()
        b = self.bridge_with(kb)
        b.paint(paint_request("#00ff00"))
        remembered = b.last_paint
        b.flash("#ff0000", 5, 0.0)
        self.assertIs(b.last_paint, remembered)
        # A reconnect or resume puts the look back, and that ends the flash.
        b.repaint()
        self.assertEqual((kb["color"], b.flashing), ("#00ff00", None))
        # So does a change to the lights, which becomes the look.
        b.flash("#ff0000", 5, 1.0)
        b.paint(paint_request("#0000ff"))
        self.assertIsNone(b.step_flash(99.0))
        self.assertEqual((kb["color"], b.flashing), ("#0000ff", None))

    def test_dark_devices_stay_dark_and_brightness_holds(self):
        kb, card = keyboard(), gpu()
        b = self.bridge_with(kb, card)
        b.paint(paint_request("#00ff00", 50, {"gpu": False}))
        frames, _ = self.run_flash(b, "#ff0000", 2)
        self.assertEqual([f["keyboard"][0] for f in frames], ["#800000", "#008000"] * 2)
        self.assertEqual({f["gpu"][0] for f in frames}, {"#000000"})
        # Lights off: every group dark, and a flash lights none of them.
        b.paint(paint_request("#00ff00", groups={"keyboard": False, "gpu": False}))
        frames, _ = self.run_flash(b, "#ff0000", 2)
        self.assertEqual({color for f in frames for color, _m in f.values()}, {"#000000"})

    def test_quitting_mid_flash_puts_the_look_back(self):
        kb = keyboard()
        b = self.bridge_with(kb)
        b.paint(paint_request("#00ff00"))
        b.flash("#ff0000", 3, 0.0)
        b.end_flash()
        self.assertEqual((kb["color"], b.flashing), ("#00ff00", None))
        b.sock.sent.clear()
        b.end_flash()       # nothing running: nothing sent
        self.assertEqual(b.sock.sent, [])

    def test_needs_a_connection_and_a_look(self):
        b = self.bridge_with(keyboard())
        b.flash("#ff0000", 3, 0.0)    # nothing painted yet: nothing to come back to
        self.assertIsNone(b.flashing)
        self.assertEqual(b.sock.sent, [])
        b.sock = None
        with self.assertRaises(lights.CommandError):
            b.flash("#ff0000", 3, 0.0)

    def test_parse(self):
        self.assertEqual(lights.parse_flash({"color": "#FF6A1A", "times": 3}), ("#ff6a1a", 3))
        self.assertEqual(lights.parse_flash({"color": "ff6a1a", "times": 9})[1], 5)
        self.assertEqual(lights.parse_flash({"color": "ff6a1a", "times": 0})[1], 1)
        self.assertEqual(lights.parse_flash({"color": "ff6a1a", "times": float("inf")})[1], 5)
        self.assertEqual(lights.parse_flash({"color": "ff6a1a"})[1], 1)
        for bad in ({"color": "orange", "times": 3}, {"color": None}, {"color": "#ff6a1a", "times": True},
                    {"color": "#ff6a1a", "times": "3"}, {"color": "#ff6a1a", "times": float("nan")}):
            with self.assertRaises(lights.CommandError):
                lights.parse_flash(bad)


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
        self.leds = []       # the first color of every UPDATELEDS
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
                body = buf[16:16 + size]
                buf = buf[16 + size:]
                self.received.append(pkt)
                if pkt == lights.PKT_RGBCONTROLLER_UPDATELEDS and len(body) >= 9:
                    self.leds.append("#%02x%02x%02x" % tuple(body[6:9]))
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


class ServerDown(unittest.TestCase):
    """What the panel is told, and what a refresh does, while OpenRGB is away."""

    def test_the_reason_is_in_words_never_an_errno(self):
        cases = [
            (ConnectionRefusedError(111, "Connection refused"), "OpenRGB is not running"),
            (BrokenPipeError(32, "Broken pipe"), "OpenRGB is not running"),
            (ConnectionError("server closed the connection"), "OpenRGB is not running"),
            (TimeoutError("timed out"), "OpenRGB did not answer"),
            (lights.ProtocolError("bad magic 0x41424344 in packet 7"), "OpenRGB sent something this plugin cannot read"),
            (OSError(113, "No route to host"), "No route to host"),
        ]
        for exc, want in cases:
            reason = lights.down_reason(exc)
            self.assertEqual(reason, want, repr(exc))
            self.assertNotIn("Errno", reason)

    def test_a_refresh_while_down_connects_and_puts_the_look_back(self):
        server = FakeServer([controller_blob(5, "Keyboard", 3)])
        server.start()
        bridge = lights.Bridge()
        bridge.last_paint = paint_request("#00ff00")
        events = []
        try:
            with mock.patch.object(lights, "PORT", server.port), \
                    mock.patch.object(lights, "emit", events.append):
                self.assertIsNone(bridge.sock)
                lights.handle(bridge, {"op": "refresh"})
            self.assertIsNotNone(bridge.sock)
            self.assertEqual(len(events), 1)
            self.assertTrue(events[0]["connected"])
            self.assertEqual([(g["id"], g["color"]) for g in events[0]["groups"]], [("keyboard", "#00ff00")])
        finally:
            bridge.close()
            server.join(5)
            if server.conn is not None:
                server.conn.close()
            server.listener.close()
        # Not left on whatever OpenRGB started with until the next change.
        self.assertEqual(server.leds, ["#00ff00"])


def decode_leds(payload):
    """Extract [(r, g, b), ...] from an UPDATELEDS payload."""
    _total, count = struct.unpack_from("<IH", payload, 0)
    return [struct.unpack_from("<BBB", payload, 6 + 4 * i) for i in range(count)]


def matrix_controller_blob(type_index, name, height, width, cells):
    """A protocol 4 controller packet with a matrix zone."""
    leds = sum(1 for c in cells if c != 0xFFFFFFFF)
    w = lights.Writer()
    w.i32(type_index)
    for text in (name, "Vendor", "", "", "", ""):
        w.string(text)
    w.u16(1)
    w.i32(0)
    w.string("Direct")
    for value in (0, lights.MODE_FLAG_HAS_PER_LED_COLOR, 0, 0, 0, 0, 0, 0, 0, 0, 0):
        w.u32(value)
    w.u32(1)
    w.u16(0)
    w.u16(1)
    w.string("Keyboard")
    w.i32(2)
    w.u32(leds)
    w.u32(leds)
    w.u32(leds)
    mat = lights.Writer()
    mat.u32(height)
    mat.u32(width)
    for cell in cells:
        mat.u32(cell)
    mat_bytes = mat.bytes()
    w.u16(len(mat_bytes))
    w.parts.append(mat_bytes)
    w.u16(0)
    w.u16(leds)
    for i in range(leds):
        w.string("Key %d" % i)
        w.u32(i)
    w.u16(leds)
    for _ in range(leds):
        w.color("#123456")
    body = w.bytes()
    return struct.pack("<I", len(body) + 4) + body


class SoftwareEffects(Paint):
    def kb(self, leds=6, led_x=None):
        dev = device("keyboard", [mode("Direct", 1, 0)], name="SteelSeries Apex 7")
        dev["ledCount"] = leds
        if led_x is not None:
            dev["ledX"] = led_x
        return dev

    def test_matrix_layout_maps_columns_to_led_x(self):
        # 2 rows x 3 cols: LEDs 0 & 3 in col 0, LED 1 in col 1, LEDs 2 & 4 in col 2.
        cells = [0, 1, 2, 3, 0xFFFFFFFF, 4]
        dev = lights.parse_controller(matrix_controller_blob(5, "Apex 7", 2, 3, cells), 4, 0)
        self.assertEqual(dev["ledCount"], 5)
        self.assertEqual(dev["ledX"], [0.0, 0.5, 1.0, 0.0, 1.0])

    def test_every_dynamic_effect_animates_over_time(self):
        for effect in lights.EFFECT_ORDER[1:]:
            with self.subTest(effect=effect):
                kb = self.kb(leds=8)
                b = self.bridge_with(kb)
                req = dict(paint_request("#ff4020", brightness=80), look=effect, speed=75)
                b.paint(req, now=0.0)
                self.assertIn(0, b.animated)
                self.assertIsNotNone(b.anim_due)
                seen = {b.sock.packets[-1][2]}
                t = 0.0
                for _ in range(40):
                    t += lights.ANIM_INTERVAL
                    b.step_animation(t)
                    seen.add(b.sock.packets[-1][2])
                self.assertGreater(len(seen), 1, f"{effect} never changed frames")

    def test_rainbow_and_chase_align_by_matrix_column(self):
        # Two rows sharing columns 0.0, 0.5, 1.0.
        kb = self.kb(leds=6, led_x=[0.0, 0.5, 1.0, 0.0, 0.5, 1.0])
        b = self.bridge_with(kb)
        b.paint(dict(paint_request("#ff0000"), look="rainbow", speed=50), now=0.0)
        leds = decode_leds(b.sock.packets[-1][2])
        self.assertEqual(leds[0], leds[3])
        self.assertEqual(leds[1], leds[4])
        self.assertEqual(leds[2], leds[5])
        self.assertNotEqual(leds[0], leds[1])

        b.paint(dict(paint_request("#ff0000"), look="chase", speed=50), now=0.0)
        leds = decode_leds(b.sock.packets[-1][2])
        self.assertEqual(leds[0], leds[3])
        self.assertEqual(leds[1], leds[4])
        self.assertEqual(leds[2], leds[5])
        self.assertGreater(leds[0][0], leds[1][0])

    def test_solid_or_dark_stops_animation_and_stays_idle(self):
        kb = self.kb(leds=4)
        b = self.bridge_with(kb)
        b.paint(dict(paint_request("#ff0000"), look="breathe"), now=0.0)
        self.assertIn(0, b.animated)
        b.paint(paint_request("#ff0000"), now=0.5)
        self.assertEqual(b.animated, {})
        self.assertIsNone(b.anim_due)
        b.paint(dict(paint_request("#ff0000"), look="cycle"), now=1.0)
        self.assertIn(0, b.animated)
        b.paint(dict(paint_request("#ff0000", groups={"keyboard": False}), look="cycle"), now=1.5)
        self.assertEqual(b.animated, {})
        self.assertIsNone(b.anim_due)
        self.assertEqual(decode_leds(b.sock.packets[-1][2]), [(0, 0, 0)] * 4)

    def test_live_drag_preserves_phase_and_duplicate_flash_frames_are_skipped(self):
        kb = self.kb(leds=4)
        b = self.bridge_with(kb)
        b.paint(dict(paint_request("#ff0000"), look="breathe", speed=50), now=0.0)
        b.step_animation(0.2)
        phase_before = b.animated[0]["phase"]
        self.assertGreater(phase_before, 0.0)
        # Dragging color/speed on the same effect continues from the current phase.
        b.paint(dict(paint_request("#00ff00"), look="breathe", speed=80), now=0.25)
        self.assertGreater(b.animated[0]["phase"], phase_before)

        # Flash holds steady between edges, so intermediate ticks send nothing.
        b.paint(dict(paint_request("#ff0000"), look="flash", speed=50), now=1.0)
        b.sock.sent.clear()
        self.assertFalse(b.step_animation(1.0 + lights.ANIM_INTERVAL))
        self.assertEqual(b.sock.sent, [])

    def test_firmware_effect_beats_software_even_when_direct_exists(self):
        kb = device("keyboard", [
            fx("Direct", 1, 0, PER_LED),
            fx("Breathing", 1, 1, PER_LED | SPEED, (0, 10)),
        ])
        kb["ledCount"] = 4
        b = self.bridge_with(kb)
        b.paint(dict(paint_request("#ff0000"), look="breathe"), now=0.0)
        self.assertEqual(b.animated, {})
        self.assertEqual(kb["modeName"], "Breathing")
        # An effect the firmware lacks still animates in software over Direct.
        b.paint(dict(paint_request("#ff0000"), look="rainbow"), now=0.5)
        self.assertIn(0, b.animated)
        self.assertEqual(kb["modeName"], "Direct")

    def test_flash_command_pauses_and_resumes_software_effect(self):
        kb = self.kb(leds=4)
        b = self.bridge_with(kb)
        b.paint(dict(paint_request("#00ff00"), look="cycle"), now=0.0)
        self.assertIn(0, b.animated)
        b.flash("#ff6a1a", 1, 0.5)
        # Solid flash pulse pauses software animation.
        self.assertEqual(b.animated, {})
        self.assertEqual(decode_leds(b.sock.packets[-1][2]), [(0xff, 0x6a, 0x1a)] * 4)
        # Ending the flash restores the software cycle.
        b.step_flash(0.5 + lights.FLASH_ON)
        self.assertIsNone(b.flashing)
        self.assertIn(0, b.animated)
        self.assertEqual(b.animated[0]["look"], "cycle")

    def test_color_free_software_effect_respects_brightness_and_reports_empty_color(self):
        kb = self.kb(leds=4)
        b = self.bridge_with(kb)
        state = b.paint(dict(paint_request("#ffffff", brightness=50), look="cycle"), now=0.0)
        self.assertEqual(state["groups"][0]["color"], "")
        leds = decode_leds(b.sock.packets[-1][2])
        self.assertEqual(max(max(rgb) for rgb in leds), 128)


class Serve(unittest.TestCase):
    """The bridge's own loop, with stdin a pipe and the fake server's port."""

    def test_a_flash_runs_on_its_own_clock_and_ends_on_the_look(self):
        server = FakeServer([controller_blob(5, "Keyboard", 3)])
        server.start()
        events = queue.Queue()
        read_end, write_end = os.pipe()
        stdin = os.fdopen(read_end, "rb", buffering=0)

        def send(cmd):
            os.write(write_end, cmd.encode() + b"\n")

        def next_state():
            while True:
                event = events.get(timeout=5)
                if event.get("event") == "state":
                    return event

        try:
            with mock.patch.object(lights, "PORT", server.port), \
                    mock.patch.object(lights, "emit", events.put), \
                    mock.patch.object(lights.sys, "stdin", stdin):
                loop = threading.Thread(target=lights.serve, daemon=True)
                loop.start()
                try:
                    self.assertTrue(next_state()["connected"])
                    send('{"op":"paint","color":"#00ff00"}')
                    next_state()
                    started = time.monotonic()
                    send('{"op":"flash","color":"#ff0000","times":2}')
                    ended = next_state()
                    took = time.monotonic() - started
                finally:
                    # End of input stops the loop. It has to stop before the
                    # real port comes back, failed test or not, so it can
                    # never reconnect to the OpenRGB on this machine.
                    os.close(write_end)
                    loop.join(10)
                self.assertFalse(loop.is_alive())
            server.join(5)      # every packet read once the bridge hangs up
        finally:
            stdin.close()
            if server.conn is not None:
                server.conn.close()
            server.listener.close()

        self.assertEqual(server.leds, ["#00ff00", "#ff0000", "#00ff00", "#ff0000", "#00ff00"])
        self.assertEqual([(g["id"], g["color"]) for g in ended["groups"]], [("keyboard", "#00ff00")])
        self.assertGreaterEqual(took, 2 * lights.FLASH_ON + lights.FLASH_BACK)

    def test_software_effect_streams_frames_on_the_loop_clock(self):
        server = FakeServer([controller_blob(5, "Keyboard", 3)])
        server.start()
        events = queue.Queue()
        read_end, write_end = os.pipe()
        stdin = os.fdopen(read_end, "rb", buffering=0)

        def send(cmd):
            os.write(write_end, cmd.encode() + b"\n")

        def next_state():
            while True:
                event = events.get(timeout=5)
                if event.get("event") == "state":
                    return event

        try:
            with mock.patch.object(lights, "PORT", server.port), \
                    mock.patch.object(lights, "emit", events.put), \
                    mock.patch.object(lights.sys, "stdin", stdin):
                loop = threading.Thread(target=lights.serve, daemon=True)
                loop.start()
                try:
                    self.assertTrue(next_state()["connected"])
                    send('{"op":"paint","color":"#ff0000","look":"breathe","speed":100}')
                    next_state()
                    time.sleep(0.25)
                finally:
                    os.close(write_end)
                    loop.join(10)
                self.assertFalse(loop.is_alive())
            server.join(5)
        finally:
            stdin.close()
            if server.conn is not None:
                server.conn.close()
            server.listener.close()

        self.assertGreaterEqual(len(set(server.leds)), 3)


if __name__ == "__main__":
    unittest.main()
