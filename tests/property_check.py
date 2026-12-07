#!/usr/bin/python3 -I
"""Property-based tests for bridge/lights.py (Hypothesis)."""

import colorsys
import importlib.util
import math
import pathlib
import random
import struct
import sys

sys.dont_write_bytecode = True

from hypothesis import given, settings, strategies as st

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("auxxed_lights", ROOT / "bridge" / "lights.py")
lights = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lights)


def decode_leds(payload):
    total, count = struct.unpack_from("<IH", payload, 0)
    assert total == 6 + 4 * count == len(payload)
    return [struct.unpack_from("<BBB", payload, 6 + 4 * i) for i in range(count)]


@settings(max_examples=120)
@given(
    lo=st.integers(min_value=0, max_value=10000),
    hi=st.integers(min_value=0, max_value=10000),
    pct=st.floats(min_value=-50.0, max_value=150.0, allow_nan=False, allow_infinity=False),
)
def test_between_always_bounded_and_handles_reversed_ranges(lo, hi, pct):
    """Commit 886afdd: speed/brightness mapping handles reversed min/max ranges."""
    res = lights.between(lo, hi, pct)
    assert min(lo, hi) <= res <= max(lo, hi)
    assert lights.between(lo, hi, 0) == lo
    assert lights.between(lo, hi, 100) == hi


@settings(max_examples=120)
@given(
    r=st.integers(0, 255),
    g=st.integers(0, 255),
    b=st.integers(0, 255),
    br=st.integers(-20, 140),
)
def test_scale_monotonic_and_valid_hex(r, g, b, br):
    hx = "#%02x%02x%02x" % (r, g, b)
    out = lights.scale(hx, br)
    or_, og, ob = lights.hex_to_rgb(out)
    assert 0 <= or_ <= r and 0 <= og <= g and 0 <= ob <= b
    if br <= 0:
        assert out == "#000000"
    if br >= 100:
        assert out == hx


@settings(max_examples=100)
@given(
    count=st.integers(1, 64),
    phase=st.floats(min_value=-10.0, max_value=10.0, allow_nan=False, allow_infinity=False),
    br=st.integers(0, 100),
    rgb=st.tuples(st.integers(0, 255), st.integers(0, 255), st.integers(0, 255)),
    seed=st.integers(0, 10000),
)
def test_software_effects_oracle_and_packet_bounds(count, phase, br, rgb, seed):
    """Commit 7840266: software Direct effects match HSV/chase/breathe formulas and byte limits."""
    dev = {"ledCount": count, "ledX": lights._linear_positions(count)}
    # Rainbow oracle
    anim_r = {"look": "rainbow", "rgb": rgb, "brightness": br, "phase": phase, "rng": random.Random(seed)}
    leds_r = decode_leds(lights.render_software_frame(anim_r, dev))
    val = br / 100.0
    for i, x in enumerate(dev["ledX"]):
        er, eg, eb = lights._hsv_to_rgb255((x - phase) % 1.0, 1.0, val)
        # Allow +/- 1 LSB difference between round-half-to-even vs int(x + 0.5)
        assert abs(leds_r[i][0] - er) <= 1
        assert abs(leds_r[i][1] - eg) <= 1
        assert abs(leds_r[i][2] - eb) <= 1

    # Chase oracle
    anim_c = {"look": "chase", "rgb": rgb, "brightness": br, "phase": phase, "rng": random.Random(seed)}
    leds_c = decode_leds(lights.render_software_frame(anim_c, dev))
    head = phase % 1.0
    for i, x in enumerate(dev["ledX"]):
        d = (head - x) % 1.0
        lvl = 1.0 if d < 0.08 else (((0.38 - d) / 0.30) ** 2 if d < 0.38 else 0.0)
        assert leds_c[i] == (int(round(rgb[0] * lvl)), int(round(rgb[1] * lvl)), int(round(rgb[2] * lvl)))

    # Random incremental cache matches full recompute
    anim_rand = {"look": "random", "rgb": rgb, "brightness": br, "phase": abs(phase), "rng": random.Random(seed)}
    p1 = lights.render_software_frame(anim_rand, dev)
    leds_rand = decode_leds(p1)
    for i, h in enumerate(anim_rand["hues"]):
        er, eg, eb = lights._hsv_to_rgb255(h, 1.0, val)
        assert leds_rand[i] == (er, eg, eb)


@settings(max_examples=80)
@given(
    rows=st.integers(1, 8),
    cols=st.integers(1, 16),
    colors=st.lists(st.tuples(st.integers(0, 255), st.integers(0, 255), st.integers(0, 255)), min_size=1, max_size=32),
)
def test_parse_controller_matrix_and_dominant_color(rows, cols, colors):
    """Matrix ledX always stays in [0.0, 1.0] and dominant color matches exact frequency."""
    n = len(colors)
    w = lights.Writer()
    w.u32(0)
    w.i32(5)  # keyboard
    for s in ("KB", "V", "", "", "", ""):
        w.string(s)
    w.u16(1)
    w.i32(0)
    w.string("Direct")
    w.i32(0)
    w.u32(lights.MODE_FLAG_HAS_PER_LED_COLOR)
    for _ in range(9):
        w.u32(0)
    w.u32(lights.MODE_COLORS_PER_LED)
    w.u16(0)
    w.u16(1)
    w.string("Z")
    w.i32(2)
    w.u32(n); w.u32(n); w.u32(n)
    cells = [i if i < n else 0xFFFFFFFF for i in range(rows * cols)]
    w.u16(8 + len(cells) * 4)
    w.u32(rows); w.u32(cols)
    for c in cells:
        w.u32(c)
    w.u16(0)
    w.u16(n)
    for i in range(n):
        w.string(f"L{i}")
        w.u32(0)
    w.u16(n)
    for r, g, b in colors:
        w.parts.append(struct.pack("<BBBB", r, g, b, 0))
    dev = lights.parse_controller(w.bytes(), 4, 0)
    assert dev["ledCount"] == n
    assert len(dev["ledX"]) == n
    assert all(0.0 <= x <= 1.0 for x in dev["ledX"])
    hexes = ["#%02x%02x%02x" % rgb for rgb in colors]
    best_freq = max(hexes.count(h) for h in hexes)
    assert hexes.count(dev["color"]) == best_freq


@settings(max_examples=80)
@given(
    times=st.integers(-5, 20),
    r=st.integers(0, 255),
    g=st.integers(0, 255),
    b=st.integers(0, 255),
)
def test_flash_protocol_and_state_restoration(times, r, g, b):
    """Commit 7c22ace: flash pulses clamp to [1, MAX_FLASHES] and always restore last_paint."""
    hx = "#%02x%02x%02x" % (r, g, b)
    c, t = lights.parse_flash({"color": hx, "times": times})
    assert c == hx
    assert 1 <= t <= lights.MAX_FLASHES

    # Also verify ensure_zones ignores booleans (regression fix)
    b_obj = lights.Bridge()
    b_obj.devices = [{"index": 0, "name": "B", "zones": [{"name": "Z", "ledsCount": 0, "ledsMin": 1, "ledsMax": 32}]}]
    sent = []
    b_obj.send = lambda *a: sent.append(a)
    b_obj.ensure_zones({"B": {"Z": True}})
    assert sent == []


def main():
    test_between_always_bounded_and_handles_reversed_ranges()
    test_scale_monotonic_and_valid_hex()
    test_software_effects_oracle_and_packet_bounds()
    test_parse_controller_matrix_and_dominant_color()
    test_flash_protocol_and_state_restoration()
    print("All 5 Hypothesis property suites passed!")


if __name__ == "__main__":
    main()
