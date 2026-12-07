.pragma library

// Color math and the closed set of device groups. Labels live here so a
// device name from OpenRGB never becomes bar text.

var GROUP_LABELS = {
  keyboard: "Keyboard",
  board: "Motherboard",
  gpu: "Graphics card",
  memory: "Memory",
  cooler: "Cooler",
  strips: "Strips",
  mouse: "Mouse",
  headset: "Headset"
}

var GROUP_IDS = [
  "keyboard", "board", "gpu", "memory", "cooler", "strips", "mouse", "headset"
]

// Headers OpenRGB cannot measure. Applied only while a header still reports
// zero LEDs, so a later edit in the panel is never overwritten.
var DEFAULT_ZONES = {
  "Z590 AORUS PRO AX": { "D_LED1": 29, "D_LED2": 32 }
}

var PRESETS = [
  { id: "white", name: "White", hex: "#ffffff" },
  { id: "amber", name: "Amber", hex: "#ffb020" },
  { id: "red", name: "Red", hex: "#ff3b30" },
  { id: "green", name: "Green", hex: "#30d158" },
  { id: "blue", name: "Blue", hex: "#4a81f7" },
  { id: "violet", name: "Violet", hex: "#bf5af2" }
]

// Effects, in the order the panel shows them. "color" effects wear
// the chosen color; the others bring their own.
var EFFECTS = [
  { id: "solid", label: "Solid", color: true },
  { id: "breathe", label: "Breathe", color: true },
  { id: "flash", label: "Flash", color: true },
  { id: "doubleflash", label: "Double flash", color: true },
  { id: "chase", label: "Chase", color: true },
  { id: "cycle", label: "Cycle", color: false },
  { id: "rainbow", label: "Rainbow", color: false },
  { id: "random", label: "Random", color: false }
]

function effectInfo(id) {
  for (var i = 0; i < EFFECTS.length; i++) if (EFFECTS[i].id === id) return EFFECTS[i]
  return null
}

function cleanEffect(id) {
  return effectInfo(id) ? id : "solid"
}

function effectLabel(id) {
  var info = effectInfo(id)
  return info ? info.label : "Solid"
}

function effectWearsColor(id) {
  var info = effectInfo(id)
  return info ? info.color : true
}

function cleanEffects(raw) {
  var out = {}
  if (!raw || typeof raw !== "object") return out
  for (var i = 0; i < GROUP_IDS.length; i++) {
    var id = GROUP_IDS[i]
    if (effectInfo(raw[id])) out[id] = raw[id]
  }
  return out
}

function cleanInt(value, lo, hi, fallback) {
  if (value === null || value === undefined || typeof value === "boolean") return fallback
  if (typeof value === "string" && value.trim() === "") return fallback
  var n = Math.round(Number(value))
  return isFinite(n) ? clamp(n, lo, hi) : fallback
}

function cleanSpeed(value) {
  return cleanInt(value, 0, 100, 50)
}

function groupLabel(id) {
  return GROUP_LABELS[id] || "Device"
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v))
}

function hex2(n) {
  var s = clamp(isFinite(n) ? Math.round(n) : 0, 0, 255).toString(16)
  return s.length < 2 ? "0" + s : s
}

function hexOf(color) {
  if (color === undefined || color === null) return ""
  if (typeof color === "string") {
    var s = color.trim()
    if (s.charAt(0) === "#") s = s.slice(1)
    if (s.length === 8) s = s.slice(2)
    if (s.length === 3) s = s.charAt(0) + s.charAt(0) + s.charAt(1) + s.charAt(1) + s.charAt(2) + s.charAt(2)
    if (!/^[0-9a-fA-F]{6}$/.test(s)) return ""
    return "#" + s.toLowerCase()
  }
  if (typeof color.r === "number" && typeof color.g === "number" && typeof color.b === "number"
      && isFinite(color.r) && isFinite(color.g) && isFinite(color.b)) {
    var scale = (color.r <= 1 && color.g <= 1 && color.b <= 1) ? 255 : 1
    return "#" + hex2(color.r * scale) + hex2(color.g * scale) + hex2(color.b * scale)
  }
  return ""
}

function hexToRgb(hex) {
  var h = hexOf(hex)
  if (h === "") return { r: 0, g: 0, b: 0 }
  return {
    r: parseInt(h.slice(1, 3), 16),
    g: parseInt(h.slice(3, 5), 16),
    b: parseInt(h.slice(5, 7), 16)
  }
}

function rgbToHsv(hex) {
  var c = hexToRgb(hex)
  var r = c.r / 255, g = c.g / 255, b = c.b / 255
  var max = Math.max(r, g, b), min = Math.min(r, g, b)
  var d = max - min
  var h = 0
  if (d > 0) {
    if (max === r) h = 60 * (((g - b) / d) % 6)
    else if (max === g) h = 60 * ((b - r) / d + 2)
    else h = 60 * ((r - g) / d + 4)
    if (h < 0) h += 360
  }
  var s = max === 0 ? 0 : d / max
  return { h: Math.round(h) % 360, s: Math.round(s * 100), v: Math.round(max * 100) }
}

function hsvToHex(h, s, v) {
  h = isFinite(h) ? ((h % 360) + 360) % 360 : 0
  s = clamp(isFinite(s) ? s : 0, 0, 100) / 100
  v = clamp(isFinite(v) ? v : 0, 0, 100) / 100
  var c = v * s
  var x = c * (1 - Math.abs((h / 60) % 2 - 1))
  var m = v - c
  var r = 0, g = 0, b = 0
  if (h < 60) { r = c; g = x }
  else if (h < 120) { r = x; g = c }
  else if (h < 180) { g = c; b = x }
  else if (h < 240) { g = x; b = c }
  else if (h < 300) { r = x; b = c }
  else { r = c; b = x }
  return "#" + hex2((r + m) * 255) + hex2((g + m) * 255) + hex2((b + m) * 255)
}

// LEDs turn a grayish accent into white. Keep the hue and lift it only when
// asked. A neutral accent has no hue, so it passes through.
function ledAccent(hex) {
  var h = hexOf(hex)
  if (h === "") return ""
  var hsv = rgbToHsv(h)
  if (hsv.s < 5) return h
  return hsvToHex(hsv.h, Math.max(hsv.s, 70), Math.max(hsv.v, 90))
}

function plain(value, maxLen) {
  var text = String(value == null ? "" : value)
  text = text.replace(/[<>&\u0000-\u001F\u007F-\u009F\u200E\u200F\u202A-\u202E\u2066-\u2069]/g, "")
  if (text.length > maxLen) text = text.slice(0, maxLen)
  return text
}

function modeLabel(value) {
  var text = plain(value, 24)
  if (!/^[A-Za-z0-9][A-Za-z0-9 .'+-]{0,23}$/.test(text)) return ""
  return text
}

function zonesPayload(settingZones) {
  var out = {}
  function take(src) {
    if (!src) return
    for (var name in src) {
      if (!Object.prototype.hasOwnProperty.call(src, name)) continue
      var inner = src[name]
      if (!inner || typeof inner !== "object") continue
      var key = String(name)
      var copy = Object.prototype.hasOwnProperty.call(out, key) ? out[key] : {}
      var any = Object.keys(copy).length > 0
      for (var zone in inner) {
        if (!Object.prototype.hasOwnProperty.call(inner, zone)) continue
        var raw = inner[zone]
        if (raw === null || raw === undefined || typeof raw === "boolean") continue
        if (typeof raw === "string" && raw.trim() === "") continue
        var n = Math.round(Number(raw))
        if (!isFinite(n) || n < 1 || n > 512) continue
        copy[String(zone)] = n
        any = true
      }
      if (any) out[key] = copy
    }
  }
  take(DEFAULT_ZONES)
  take(settingZones)
  return out
}

// Seven evenly spaced colors for a ColorStrip track.
function hueStops() {
  var out = []
  for (var i = 0; i < 7; i++) out.push(hsvToHex(i * 60, 100, 100))
  return out
}

function saturationStops(hue) {
  var out = []
  for (var i = 0; i < 7; i++) out.push(hsvToHex(hue, i * 100 / 6, 100))
  return out
}

// What the LEDs show for a color at a brightness, for swatches in the panel.
function dimmed(hex, brightness) {
  var c = hexToRgb(hex)
  var f = clamp(isFinite(brightness) ? brightness : 0, 0, 100) / 100
  return "#" + hex2(c.r * f) + hex2(c.g * f) + hex2(c.b * f)
}

// Per-device colors: a map of group id to "#rrggbb". Anything else is
// dropped, so a hand-edited shell.json can never send junk to the bridge.
function cleanColors(raw) {
  var out = {}
  if (!raw || typeof raw !== "object") return out
  for (var i = 0; i < GROUP_IDS.length; i++) {
    var id = GROUP_IDS[i]
    var hex = hexOf(raw[id])
    if (hex !== "") out[id] = hex
  }
  return out
}

function cleanGroups(raw) {
  var out = {}
  for (var i = 0; i < GROUP_IDS.length; i++) {
    var id = GROUP_IDS[i]
    out[id] = !(raw && raw[id] === false)
  }
  return out
}

var MAX_SCENES = 9

// Seeds shown until the first scene is saved or deleted.
var DEFAULT_SCENES = [
  {
    name: "Night", themeSync: false, color: "#ffb020", brightness: 25, look: "solid",
    groups: { keyboard: true, board: false, gpu: false, memory: false, cooler: false, strips: false, mouse: true, headset: true },
    colors: {}
  },
  {
    name: "Everything", themeSync: true, color: "", brightness: 100, look: "solid",
    groups: {}, colors: {}
  }
]

function sceneName(value) {
  var text = plain(value, 24).replace(/^\s+|\s+$/g, "").replace(/\s+/g, " ")
  return text
}

// A scene is everything the panel sets except power: the shared color (or
// the theme), brightness, effect and speed, which devices are lit, and their
// own colors and effects.
function cleanScene(raw) {
  if (!raw || typeof raw !== "object") return null
  var name = sceneName(raw.name)
  if (name === "") return null
  return {
    name: name,
    themeSync: raw.themeSync !== false,
    color: hexOf(raw.color),
    brightness: cleanInt(raw.brightness, 5, 100, 100),
    look: cleanEffect(raw.look),
    speed: cleanSpeed(raw.speed),
    groups: cleanGroups(raw.groups),
    colors: cleanColors(raw.colors),
    effects: cleanEffects(raw.effects)
  }
}

function cleanScenes(raw) {
  if (raw === undefined || raw === null) raw = DEFAULT_SCENES
  var out = []
  if (!raw || typeof raw.length !== "number") return out
  var seen = Object.create(null)
  for (var i = 0; i < raw.length && out.length < MAX_SCENES; i++) {
    var scene = cleanScene(raw[i])
    if (!scene) continue
    var key = scene.name.toLowerCase()
    if (seen[key]) continue
    seen[key] = true
    out.push(scene)
  }
  return out
}

function findScene(list, name) {
  var key = sceneName(name).toLowerCase()
  if (key === "") return -1
  for (var i = 0; i < list.length; i++) if (list[i].name.toLowerCase() === key) return i
  return -1
}

// Whether any effect in a scene moves, so its speed means something.
function animated(scene) {
  if (scene.look !== "solid") return true
  for (var k in scene.effects) if (scene.effects[k] !== "solid") return true
  return false
}

function sameMap(a, b) {
  a = a || {}
  b = b || {}
  var k
  for (k in a) if (a[k] !== b[k]) return false
  for (k in b) if (a[k] !== b[k]) return false
  return true
}

// Whether the lights are showing this scene. A scene that follows the theme
// matches whatever the accent is; a fixed one has to match its color too.
function sceneMatches(scene, state) {
  if (!scene || !state) return false
  if (scene.themeSync !== state.themeSync) return false
  if (!scene.themeSync && scene.color !== state.color) return false
  return scene.brightness === state.brightness
    && scene.look === state.look
    && (scene.speed === state.speed || !animated(scene))
    && sameMap(scene.groups, state.groups)
    && sameMap(scene.colors, state.colors)
    && sameMap(scene.effects, state.effects)
}

var MAX_FLASHES = 5

// The bridge command for a flash from another program: a few pulses in one
// color, then the lights as they were. It carries nothing to save. Returns
// { error } instead when there is nothing to flash.
function flashCommand(hex, times, lightsOn, connected) {
  var color = hexOf(String(hex == null ? "" : hex))
  if (color === "") return { error: "invalid color" }
  if (lightsOn !== true) return { error: "lights are off" }
  if (connected !== true) return { error: "not connected" }
  return { op: "flash", color: color, times: cleanInt(times, 1, MAX_FLASHES, 1) }
}
