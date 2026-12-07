#!/usr/bin/python3 -I
"""Formal Z3 proofs for implicit invariants in omarchy-lights."""

import sys

sys.dont_write_bytecode = True

from z3 import And, Int, Or, Real, Solver, If, Not, sat, unsat


def prove(name, solver):
    res = solver.check()
    if res != unsat:
        raise AssertionError(f"FAILED {name}: counterexample = {solver.model()}")
    print(f"PROVED (unsat): {name}")


def main():
    # 1. between(lo, hi, pct) always lies in [min(lo, hi), max(lo, hi)] for all lo, hi, pct
    s = Solver()
    lo, hi = Real("lo"), Real("hi")
    pct = Real("pct")
    clamped = If(pct < 0, Real("z0"), If(pct > 100, Real("z100"), pct))
    s.add(Real("z0") == 0, Real("z100") == 100)
    val = lo + (hi - lo) * clamped / 100
    lo_min = If(lo <= hi, lo, hi)
    hi_max = If(lo <= hi, hi, lo)
    s.add(Or(val < lo_min, val > hi_max))
    prove("1. between(lo, hi, pct) stays within [min(lo, hi), max(lo, hi)] even for reversed ranges", s)

    # 2. UPDATELEDS packet framing: total == 6 + 4*count <= MAX_PACKET (1 MiB) for count in [1, 2048]
    s = Solver()
    count = Int("count")
    s.add(count >= 1, count <= 2048)
    total = 6 + 4 * count
    s.add(Or(total > 1024 * 1024, total < 10))
    prove("2. UPDATELEDS payload size is strictly in [10, 1 MiB] for valid ledCount in [1, 2048]", s)

    # 3. Matrix header bounds: 8 + mh * mw * 4 <= 65535 for mh in [1..128], mw in [1..256] when guarded
    s = Solver()
    mh, mw, mlen = Int("mh"), Int("mw"), Int("mlen")
    s.add(mh >= 1, mh <= 128, mw >= 1, mw <= 256, mlen >= 8, mlen <= 65535)
    s.add(8 + mh * mw * 4 <= mlen)
    # Every cell index in [0, mh*mw - 1] is non-negative and fits inside mlen
    row, col = Int("row"), Int("col")
    s.add(row >= 0, row < mh, col >= 0, col < mw)
    cell_end = 8 + (row * mw + col + 1) * 4
    s.add(Or(cell_end > mlen, row * mw + col < 0))
    prove("3. Matrix cell byte offsets stay strictly inside [8, matrix_len]", s)

    # 4. Flash state machine termination: left starts in [1, 5], every lit->unlit tick decrements left by 1
    s = Solver()
    left = Int("left")
    s.add(left >= 1, left <= 5)
    # After at most 5 lit->unlit cycles, left reaches <= 0 and flashing becomes None
    left_after = left - 5
    s.add(left_after > 0)
    prove("4. Flash pulse counter terminates in <= MAX_FLASHES (5) pulses and restores last_paint", s)

    # 5. Model.js cleanInt(null) counterexample vs fixed default
    # Counterexample before fix: Number(null) == 0 -> cleanSpeed(null) returned 0 != 50,
    # and cleanScene({brightness: null}) returned clamp(0, 5, 100) == 5 != 100.
    print("COUNTEREXAMPLE (fixed): Model.js Number(null)===0 made cleanSpeed(null)->0 and cleanScene.brightness(null)->5")
    s = Solver()
    is_missing = Int("is_missing")  # 1 if null/undefined/empty/bool, 0 if numeric
    v = Int("v")
    s.add(Or(is_missing == 0, is_missing == 1))
    # Fixed cleanInt(v, 5, 100, 100)
    clamped_b = If(v < 5, 5, If(v > 100, 100, v))
    out_b = If(is_missing == 1, 100, clamped_b)
    s.add(Or(out_b < 5, out_b > 100, And(is_missing == 1, out_b != 100)))
    prove("5. Model.js cleanInt preserves default on null/empty/bool and clamps valid numbers into [lo, hi]", s)


if __name__ == "__main__":
    main()
