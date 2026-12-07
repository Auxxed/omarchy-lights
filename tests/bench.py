#!/usr/bin/python3 -I
import importlib.util
import pathlib
import random
import struct
import sys
import time

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("auxxed_lights", ROOT / "bridge" / "lights.py")
lights = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lights)


def build_controller_packet(num_leds=1024, rows=16, cols=64):
    w = lights.Writer()
    w.u32(0)  # placeholder size
    w.i32(5)  # keyboard
    w.string("Apex 7")
    w.string("SteelSeries")
    w.string("Keyboard")
    w.string("1.0")
    w.string("SER")
    w.string("HID")
    w.u16(1)  # num_modes
    w.i32(0)  # active_mode
    # Mode 0: Direct per-LED
    w.string("Direct")
    w.i32(0)
    w.u32(lights.MODE_FLAG_HAS_PER_LED_COLOR)
    w.u32(0); w.u32(0)  # speed min/max
    w.u32(0); w.u32(100)  # bright min/max
    w.u32(0); w.u32(0)  # colors min/max
    w.u32(0); w.u32(100); w.u32(0)  # speed, bright, dir
    w.u32(lights.MODE_COLORS_PER_LED)
    w.u16(0)  # mode colors
    # Zones
    w.u16(1)
    w.string("Keyboard")
    w.i32(2)
    w.u32(num_leds); w.u32(num_leds); w.u32(num_leds)
    # Matrix: 8 + rows * cols * 4
    mlen = 8 + rows * cols * 4
    w.u16(mlen)
    w.u32(rows)
    w.u32(cols)
    for i in range(rows * cols):
        w.u32(i if i < num_leds else 0xFFFFFFFF)
    w.u16(0)  # segments (v4)
    # LEDs
    w.u16(num_leds)
    for i in range(num_leds):
        w.string(f"K{i}")
        w.u32(0)
    # Colors (all distinct rainbow-like hues -> worst case for mode finding)
    w.u16(num_leds)
    for i in range(num_leds):
        r = (i * 3) & 255
        g = (i * 5 + 70) & 255
        b = (i * 7 + 140) & 255
        w.parts.append(struct.pack("<BBBB", r, g, b, 0))
    return w.bytes()


def bench(name, fn, iters):
    for _ in range(min(5, iters)):
        fn()
    t0 = time.perf_counter()
    for _ in range(iters):
        fn()
    dt = (time.perf_counter() - t0) / iters
    print(f"{name:32s}: {dt*1e3:8.3f} ms/op ({dt*1e6:9.1f} us/op)")


def main():
    pkt = build_controller_packet(1024, 16, 64)
    dev = lights.parse_controller(pkt, 4, 0)
    bench("parse_controller(1024 LEDs)", lambda: lights.parse_controller(pkt, 4, 0), 30)

    anim_rainbow = {"look": "rainbow", "rgb": (255, 128, 64), "brightness": 85, "phase": 0.37, "rng": random.Random(1)}
    bench("render_frame(rainbow, 1024)", lambda: lights.render_software_frame(anim_rainbow, dev), 400)

    anim_chase = {"look": "chase", "rgb": (255, 128, 64), "brightness": 85, "phase": 0.37, "rng": random.Random(1)}
    bench("render_frame(chase, 1024)", lambda: lights.render_software_frame(anim_chase, dev), 400)

    anim_random = {"look": "random", "rgb": (255, 128, 64), "brightness": 85, "phase": 0.0, "rng": random.Random(1)}
    def step_random():
        anim_random["phase"] += 1.0
        return lights.render_software_frame(anim_random, dev)
    bench("render_frame(random, 1024)", step_random, 400)

    devices = [dev] * 24
    bench("fold_groups(24 devs)", lambda: lights.fold_groups(devices), 500)


if __name__ == "__main__":
    main()
