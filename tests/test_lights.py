#!/usr/bin/python3 -I
"""Unit tests for the lights bridge. They do not touch the OpenRGB server."""

import importlib.util
import pathlib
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


if __name__ == "__main__":
    unittest.main()
