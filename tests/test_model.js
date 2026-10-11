// Tests for Model.js (scenes and per-device colors). Run: node tests/test_model.js
const fs = require("fs")
const path = require("path")
const assert = require("assert")

const src = fs.readFileSync(path.join(__dirname, "..", "Model.js"), "utf8").replace(/^\.pragma library\s*/, "")
const exported = "return {" + [...src.matchAll(/^(?:function|var) (\w+)/gm)].map(m => m[1]).join(",") + "}"
const Model = new Function(src + "\n" + exported)()

let passed = 0
function test(name, fn) { fn(); passed++ }

test("cleanColors keeps known groups with valid colors", () => {
  assert.deepStrictEqual(Model.cleanColors({ gpu: "#ABCDEF", toaster: "#ffffff", board: "red", keyboard: "0f0" }),
    { keyboard: "#00ff00", gpu: "#abcdef" })
  assert.deepStrictEqual(Model.cleanColors(null), {})
})

test("missing scenes fall back to the seeds, an empty list stays empty", () => {
  assert.deepStrictEqual(Model.cleanScenes(undefined).map(s => s.name), ["Night", "Everything"])
  assert.deepStrictEqual(Model.cleanScenes([]), [])
})

test("scenes are cleaned, deduplicated case-insensitively and capped", () => {
  const raw = [{ name: "  a  b " , brightness: 500 }, { name: "A B" }, { name: "" }, null, { name: "<x>" }]
  for (let i = 0; i < 20; i++) raw.push({ name: "s" + i })
  const list = Model.cleanScenes(raw)
  assert.strictEqual(list[0].name, "a b")
  assert.strictEqual(list[0].brightness, 100)
  assert.strictEqual(list[1].name, "x")
  assert.strictEqual(list.length, Model.MAX_SCENES)
})

test("findScene ignores case and spacing", () => {
  const list = Model.cleanScenes([{ name: "Night" }, { name: "Movie time" }])
  assert.strictEqual(Model.findScene(list, " movie   TIME "), 1)
  assert.strictEqual(Model.findScene(list, "nope"), -1)
  assert.strictEqual(Model.findScene(list, ""), -1)
})

test("a theme scene matches any accent, a fixed one needs its color", () => {
  const theme = Model.cleanScene({ name: "T", themeSync: true, brightness: 100 })
  const fixed = Model.cleanScene({ name: "F", themeSync: false, color: "#ff0000", brightness: 50, colors: { gpu: "#00ff00" } })
  const state = { themeSync: true, color: "#123456", brightness: 100, look: "solid", groups: Model.cleanGroups({}), colors: {} }
  assert.ok(Model.sceneMatches(theme, state))
  assert.ok(!Model.sceneMatches(fixed, state))
  const fixedState = { themeSync: false, color: "#ff0000", brightness: 50, look: "solid", groups: Model.cleanGroups({}), colors: { gpu: "#00ff00" } }
  assert.ok(Model.sceneMatches(fixed, fixedState))
  assert.ok(!Model.sceneMatches(fixed, Object.assign({}, fixedState, { colors: {} })))
  assert.ok(!Model.sceneMatches(fixed, Object.assign({}, fixedState, { groups: Model.cleanGroups({ gpu: false }) })))
})

test("effects and speed are cleaned", () => {
  assert.strictEqual(Model.cleanEffect("rainbow"), "rainbow")
  assert.strictEqual(Model.cleanEffect("disco"), "solid")
  assert.deepStrictEqual(Model.cleanEffects({ gpu: "cycle", memory: "disco", toaster: "rainbow" }), { gpu: "cycle" })
  assert.strictEqual(Model.cleanSpeed(150), 100)
  assert.strictEqual(Model.cleanSpeed("x"), 50)
  const scene = Model.cleanScene({ name: "Old", look: "breathe" })
  assert.strictEqual(scene.speed, 50)
  assert.deepStrictEqual(scene.effects, {})
})

test("speed only matters to a scene that moves", () => {
  const base = { themeSync: true, color: "", brightness: 100, groups: Model.cleanGroups({}), colors: {}, effects: {} }
  const solid = Model.cleanScene({ name: "S", look: "solid", speed: 10 })
  const moving = Model.cleanScene({ name: "M", look: "solid", speed: 10, effects: { memory: "rainbow" } })
  assert.ok(Model.sceneMatches(solid, Object.assign({}, base, { look: "solid", speed: 90 })))
  assert.ok(!Model.sceneMatches(moving, Object.assign({}, base, { look: "solid", speed: 90, effects: { memory: "rainbow" } })))
  assert.ok(Model.sceneMatches(moving, Object.assign({}, base, { look: "solid", speed: 10, effects: { memory: "rainbow" } })))
})

console.log("Ran " + passed + " tests\n\nOK")
