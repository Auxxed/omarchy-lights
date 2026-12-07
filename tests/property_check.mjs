// Property-based tests for Model.js (node:test).
import test from "node:test"
import assert from "node:assert/strict"
import fs from "node:fs"
import path from "node:path"
import { fileURLToPath } from "node:url"

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const src = fs.readFileSync(path.join(__dirname, "..", "Model.js"), "utf8").replace(/^\.pragma library\s*/, "")
const exported = "return {" + [...src.matchAll(/^(?:function|var) (\w+)/gm)].map(m => m[1]).join(",") + "}"
const Model = new Function(src + "\n" + exported)()

function mulberry32(seed) {
  let a = seed >>> 0
  return () => {
    a |= 0; a = (a + 0x6D2B79F5) | 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

test("cleanSpeed and cleanScene brightness never coerce null/empty/bool to 0 or 5", () => {
  for (const bad of [null, undefined, "", "   ", false, true, NaN, Infinity, -Infinity, "abc"]) {
    assert.equal(Model.cleanSpeed(bad), 50)
    const s = Model.cleanScene({ name: "Test", brightness: bad, speed: bad })
    assert.equal(s.brightness, 100)
    assert.equal(s.speed, 50)
  }
  const rng = mulberry32(42)
  for (let i = 0; i < 200; i++) {
    const v = Math.floor(rng() * 300) - 100
    const sp = Model.cleanSpeed(v)
    assert.ok(sp >= 0 && sp <= 100)
    const sc = Model.cleanScene({ name: "S" + i, brightness: v })
    assert.ok(sc.brightness >= 5 && sc.brightness <= 100)
  }
})

test("cleanScenes allows Object.prototype keys like constructor/toString and caps at MAX_SCENES", () => {
  const names = ["constructor", "toString", "valueOf", "hasOwnProperty", "__proto__"]
  const list = Model.cleanScenes(names.map(name => ({ name })))
  assert.equal(list.length, 5)
  assert.deepEqual(list.map(s => s.name), names)
  // Duplicate case-insensitively still deduped
  const dup = Model.cleanScenes([{ name: "Constructor" }, { name: "constructor" }])
  assert.equal(dup.length, 1)
})

test("hexOf, hex2, dimmed, hsvToHex never emit #NaN and always emit valid #rrggbb", () => {
  const hexRe = /^#[0-9a-f]{6}$/
  assert.equal(Model.hexOf({ r: NaN, g: 0, b: 0 }), "")
  assert.equal(Model.hexOf({ r: Infinity, g: 0, b: 0 }), "")
  assert.match(Model.dimmed("#ff8040", NaN), hexRe)
  assert.match(Model.hsvToHex(NaN, NaN, NaN), hexRe)
  const rng = mulberry32(99)
  for (let i = 0; i < 250; i++) {
    const h = (rng() - 0.5) * 1000
    const s = (rng() - 0.5) * 200
    const v = (rng() - 0.5) * 200
    const hex = Model.hsvToHex(h, s, v)
    assert.match(hex, hexRe)
    const hsv = Model.rgbToHsv(hex)
    assert.ok(hsv.h >= 0 && hsv.h < 360)
    assert.ok(hsv.s >= 0 && hsv.s <= 100)
    assert.ok(hsv.v >= 0 && hsv.v <= 100)
    assert.match(Model.dimmed(hex, rng() * 150 - 25), hexRe)
  }
})

test("zonesPayload merges per-zone defaults without wiping sibling headers and rejects booleans", () => {
  const merged = Model.zonesPayload({
    "Z590 AORUS PRO AX": { "D_LED1": 15, "BAD": true, "EMPTY": "" }
  })
  assert.deepEqual(merged["Z590 AORUS PRO AX"], { "D_LED1": 15, "D_LED2": 32 })
})

test("sceneMatches safely handles missing optional maps on state", () => {
  const scene = Model.cleanScene({ name: "FX", look: "solid", effects: { gpu: "rainbow" } })
  const state = { themeSync: true, color: "", brightness: 100, look: "solid", speed: 50, groups: Model.cleanGroups({}), colors: {} }
  assert.equal(Model.sceneMatches(scene, state), false)
})
