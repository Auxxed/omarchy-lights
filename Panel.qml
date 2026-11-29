import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

// Lights for this machine: keyboard, motherboard, graphics card and the four
// RAM sticks as one row. The bar icon is the color the hardware is wearing.
// Left click opens the panel, right click turns every included device off,
// the scroll wheel sets the brightness.
Panel {
  id: root
  moduleName: "auxxed.lights"
  // The base Panel would register a handler for "lights" on every bar. The
  // leader registers the only one, below.
  ipcTarget: ""
  manageIpc: false

  readonly property var service: (bar && bar.shell && typeof bar.shell.serviceFor === "function")
    ? bar.shell.serviceFor(moduleName) : null
  // One widget per monitor shares one service. The first to claim it pushes
  // the color and registers the IPC handler.
  readonly property bool leader: service ? service.owner === root : false

  function claim() {
    if (service && !service.owner) service.owner = root
  }

  readonly property bool connected: service ? service.connected === true : false
  readonly property string lastError: service ? String(service.lastError || "") : ""
  readonly property color fg: bar ? bar.foreground : Commons.Color.foreground
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property color dim: Qt.darker(fg, 1.45)

  readonly property string accentHex: Model.hexOf(Commons.Color.accent)
  readonly property bool vivid: setting("vivid", false) === true
  readonly property string deviceAccent: {
    var hex = accentHex
    if (hex === "") return ""
    return vivid ? Model.ledAccent(hex) : hex
  }
  readonly property bool themeSync: setting("themeSync", true) !== false
  readonly property bool lightsOn: setting("lightsOn", true) !== false
  // The shared effect. The setting keeps its old name; "solid" and
  // "breathe" from 1.x still mean what they did.
  readonly property string look: Model.cleanEffect(setting("look", "solid"))
  readonly property int storedSpeed: Model.cleanSpeed(setting("speed", 50))
  readonly property int speed: preview && preview.speed !== undefined ? preview.speed : storedSpeed
  readonly property var deviceEffects: Model.cleanEffects(setting("deviceEffects", ({})))
  function effectOf(id) { return deviceEffects[id] !== undefined ? deviceEffects[id] : look }
  readonly property string storedColor: {
    var hex = Model.hexOf(setting("color", ""))
    return hex !== "" ? hex : deviceAccent
  }
  readonly property int storedBrightness: {
    var n = Math.round(Number(setting("brightness", 100)))
    return isFinite(n) ? Math.max(5, Math.min(100, n)) : 100
  }

  // While a strip or slider is held the hardware follows it live; the
  // setting is written once, on release, so shell.json is not rewritten
  // on every step of a drag.
  property var preview: null

  readonly property string paintColor: {
    if (preview && preview.color) return preview.color
    return themeSync ? deviceAccent : storedColor
  }
  readonly property int brightness: preview && preview.brightness !== undefined ? preview.brightness : storedBrightness
  readonly property color lampColor: (lightsOn && connected && paintColor !== "") ? paintColor : fg

  // A device can wear its own color instead of the shared one. A drag in
  // progress sits on top; "" in the preview means "back to the shared color".
  readonly property var storedColors: Model.cleanColors(setting("deviceColors", ({})))
  readonly property var deviceColors: {
    var out = {}
    var k
    for (k in storedColors) out[k] = storedColors[k]
    if (preview && preview.colors) {
      for (k in preview.colors) {
        if (preview.colors[k] === "") delete out[k]
        else out[k] = preview.colors[k]
      }
    }
    return out
  }
  readonly property int ownColorCount: Object.keys(deviceColors).length
  // Devices with a color or an effect of their own.
  readonly property int customCount: {
    var seen = {}
    var k
    for (k in deviceColors) seen[k] = true
    for (k in deviceEffects) seen[k] = true
    return Object.keys(seen).length
  }

  // What the chips and strips edit: "" for the shared color, or a group id.
  property string editTarget: ""
  readonly property string editLabel: editTarget !== "" ? Model.groupLabel(editTarget) : ""
  readonly property bool editingOwn: editTarget !== "" && deviceColors[editTarget] !== undefined
  readonly property string shownColor: editingOwn ? deviceColors[editTarget] : paintColor
  function colorOf(id) { return deviceColors[id] !== undefined ? deviceColors[id] : paintColor }

  // Hue and saturation of the color on the strips. Gray has no hue, so the
  // hue strip keeps the last one it had.
  property int lastHue: 0
  readonly property var hsv: Model.rgbToHsv(shownColor !== "" ? shownColor : "#ffffff")
  readonly property int hue: hsv.s > 0 ? hsv.h : lastHue
  onHueChanged: lastHue = hue

  readonly property var groups: {
    var raw = service && service.groups ? service.groups : []
    var out = []
    if (!raw || typeof raw.length !== "number") return out
    for (var i = 0; i < raw.length && out.length < 8; i++) {
      var item = raw[i]
      if (!item) continue
      var id = String(item.id || "")
      if (Model.GROUP_IDS.indexOf(id) < 0) continue
      var count = Math.round(Number(item.count))
      if (!isFinite(count) || count < 1 || count > 32) continue
      var effects = ["solid"]
      if (item.effects && typeof item.effects.length === "number") {
        for (var e = 0; e < item.effects.length; e++) {
          var fx = String(item.effects[e])
          if (fx !== "solid" && Model.effectInfo(fx) && effects.indexOf(fx) < 0) effects.push(fx)
        }
      } else if (item.canBreathe === true) {
        effects.push("breathe")
      }
      out.push({
        id: id,
        count: count,
        color: Model.hexOf(item.color),
        effects: effects
      })
    }
    return out
  }

  function groupInfo(id) {
    for (var i = 0; i < groups.length; i++) if (groups[i].id === id) return groups[i]
    return null
  }

  function supports(id, effect) {
    var g = groupInfo(id)
    return effect === "solid" || (g !== null && g.effects.indexOf(effect) >= 0)
  }

  // The effects on offer: the edited device's own, or any lit device's.
  readonly property var effectChoices: {
    var have = {}
    for (var i = 0; i < groups.length; i++) {
      var g = groups[i]
      if (editTarget !== "" ? g.id !== editTarget : !groupEnabled(g.id)) continue
      for (var e = 0; e < g.effects.length; e++) have[g.effects[e]] = true
    }
    var out = []
    for (var j = 0; j < Model.EFFECTS.length; j++) {
      var fx = Model.EFFECTS[j]
      if (fx.id === "solid" || have[fx.id]) out.push(fx)
    }
    return out
  }

  // The effect the controls are editing, and whether it moves at all.
  readonly property string shownEffect: editTarget !== "" ? effectOf(editTarget) : look
  readonly property bool editingOwnEffect: editTarget !== "" && deviceEffects[editTarget] !== undefined
  readonly property bool anyMoving: {
    if (!lightsOn) return false
    for (var i = 0; i < groups.length; i++) {
      var g = groups[i]
      if (!groupEnabled(g.id)) continue
      var fx = effectOf(g.id)
      if (fx !== "solid" && supports(g.id, fx)) return true
    }
    return false
  }

  // Lit devices that cannot do the effect they were given, by name.
  readonly property string unsupportedNote: {
    var names = []
    for (var i = 0; i < groups.length; i++) {
      var g = groups[i]
      if (!groupEnabled(g.id)) continue
      if (editTarget !== "" && g.id !== editTarget) continue
      var fx = effectOf(g.id)
      if (!supports(g.id, fx)) names.push(Model.groupLabel(g.id))
    }
    if (names.length === 0) return ""
    return names.join(", ") + (names.length === 1 ? " has" : " have") + " no " + Model.effectLabel(shownEffect).toLowerCase() + " and " + (names.length === 1 ? "stays" : "stay") + " solid."
  }

  // The first chip is automatic: the theme accent for the shared color, or
  // "same as the rest" while a device is being edited.
  readonly property var presets: {
    var list = editTarget !== ""
      ? [{ id: "shared", name: "Same as the rest", hex: paintColor !== "" ? paintColor : "#ffffff", theme: true, mark: "\u{F0339}" }]
      : [{ id: "theme", name: "Theme accent", hex: deviceAccent !== "" ? deviceAccent : "#ffffff", theme: true, mark: "\u{F03D8}" }]
    for (var i = 0; i < Model.PRESETS.length; i++) list.push(Model.PRESETS[i])
    return list
  }

  readonly property string tooltip: {
    if (!connected) return "Lights, OpenRGB is not running"
    if (!lightsOn) return "Lights off"
    if (activeScene >= 0) return "Lights, " + scenes[activeScene].name + ", " + brightness + "%"
    return "Lights " + brightness + "%" + (themeSync ? ", following the theme" : "")
  }

  readonly property string heroStatus: {
    if (!service) return "Starting"
    if (!connected) return Model.plain(lastError !== "" ? lastError : "OpenRGB is not running", 80)
    if (lastError !== "") return Model.plain(lastError, 80)
    if (!lightsOn) return "Off"
    if (groups.length === 0) return "No devices"
    var bits = [activeScene >= 0 ? scenes[activeScene].name
      : (themeSync && !(preview && preview.color) ? "Theme accent" : colorName(paintColor))]
    if (look !== "solid") bits.push(Model.effectLabel(look))
    if (customCount > 0) bits.push(customCount + " custom")
    return bits.join(" · ")
  }

  property int selectedIndex: 0
  // The row cursor only shows once the arrow keys are in use; a mouse user
  // opening the panel shouldn't see the first device look selected.
  property bool keyboardNav: false

  // "Green", or "Custom color": a hex code in a header reads as a bug.
  function colorName(hex) {
    var h = Model.hexOf(hex)
    for (var i = 0; i < Model.PRESETS.length; i++)
      if (Model.hexOf(Model.PRESETS[i].hex) === h) return Model.PRESETS[i].name
    return "Custom color"
  }

  // Whether the hardware's own report disagrees with what was set: a
  // different hue or saturation, not just the dimming brightness applies.
  function hardwareDiffers(id, reported) {
    if (!reported || reported === "#000000") return false
    if (!Model.effectWearsColor(effectOf(id))) return false
    var want = Model.rgbToHsv(colorOf(id))
    var got = Model.rgbToHsv(reported)
    if (want.s < 15 && got.s < 15) return false
    var dh = Math.abs(want.h - got.h)
    if (dh > 180) dh = 360 - dh
    return dh > 20 || Math.abs(want.s - got.s) > 35
  }

  // Scenes: saved setups of everything but power. Seeded with two until the
  // first one is saved or deleted.
  readonly property var scenes: Model.cleanScenes(settings ? settings.scenes : undefined)
  readonly property var currentScene: ({
    themeSync: themeSync,
    color: Model.hexOf(storedColor),
    brightness: storedBrightness,
    look: look,
    speed: storedSpeed,
    groups: Model.cleanGroups(setting("groups", ({}))),
    colors: storedColors,
    effects: deviceEffects
  })
  readonly property int activeScene: {
    if (!lightsOn || preview) return -1
    for (var i = 0; i < scenes.length; i++) if (Model.sceneMatches(scenes[i], currentScene)) return i
    return -1
  }
  property bool naming: false

  function sceneList() {
    var out = []
    for (var i = 0; i < scenes.length; i++) out.push(scenes[i])
    return out
  }

  function applyScene(index) {
    if (index < 0 || index >= scenes.length) return false
    var scene = scenes[index]
    var values = {
      themeSync: scene.themeSync,
      brightness: scene.brightness,
      look: scene.look,
      speed: scene.speed,
      groups: scene.groups,
      deviceColors: scene.colors,
      deviceEffects: scene.effects,
      lightsOn: true
    }
    if (scene.color !== "") values.color = scene.color
    editTarget = ""
    persist(values)
    return true
  }

  function applySceneNamed(name) { return applyScene(Model.findScene(scenes, name)) }

  // Saving under an existing name replaces that scene.
  function saveScene(name) {
    var clean = Model.sceneName(name)
    if (clean === "") return "invalid name"
    var scene = Model.cleanScene({
      name: clean,
      themeSync: themeSync,
      color: storedColor,
      brightness: storedBrightness,
      look: look,
      speed: storedSpeed,
      groups: setting("groups", ({})),
      colors: storedColors,
      effects: deviceEffects
    })
    var list = sceneList()
    var at = Model.findScene(list, clean)
    if (at >= 0) list[at] = scene
    else if (list.length >= Model.MAX_SCENES) return "too many scenes"
    else list.push(scene)
    persist({ scenes: list })
    return "ok"
  }

  function deleteScene(name) {
    var list = sceneList()
    var at = Model.findScene(list, name)
    if (at < 0) return false
    list.splice(at, 1)
    persist({ scenes: list })
    return true
  }

  function startNaming() {
    if (scenes.length >= Model.MAX_SCENES) return
    naming = true
    sceneNameField.text = ""
    sceneNameField.forceActiveFocus()
  }

  function stopNaming() {
    naming = false
    keyCatcher.forceActiveFocus()
  }

  function groupEnabled(id) {
    var saved = setting("groups", ({})) || ({})
    return saved[id] !== false
  }

  function groupMap() {
    var saved = setting("groups", ({})) || ({})
    var out = {}
    for (var i = 0; i < Model.GROUP_IDS.length; i++) {
      var id = Model.GROUP_IDS[i]
      out[id] = saved[id] === false ? false : true
    }
    return out
  }

  function payload() {
    var groups = groupMap()
    if (!lightsOn) {
      var off = {}
      for (var i = 0; i < Model.GROUP_IDS.length; i++) off[Model.GROUP_IDS[i]] = false
      groups = off
    }
    var color = Model.hexOf(paintColor)
    if (color === "") color = "#ffffff"
    return {
      op: "paint",
      color: color,
      look: look,
      brightness: brightness,
      groups: groups,
      colors: deviceColors,
      effects: deviceEffects,
      speed: speed,
      zones: Model.zonesPayload(setting("zoneSizes", ({})))
    }
  }

  function pushLive() {
    if (!service) return
    service.apply(payload())
  }

  function persist(values) {
    var entry = { id: moduleName }
    var src = settings || {}
    for (var key in src) if (key !== "id") entry[key] = src[key]
    for (var name in values) entry[name] = values[name]
    settings = entry
    if (bar && bar.shell && typeof bar.shell.updateEntryInline === "function")
      bar.shell.updateEntryInline(moduleName, entry)
    pushLive()
  }

  // Live changes from a strip, the brightness slider or the bar wheel.
  function previewChange(values) {
    var next = {}
    if (preview) for (var k in preview) next[k] = preview[k]
    for (var name in values) next[name] = values[name]
    preview = next
    pushLive()
  }

  // Strips, chips and hue keys go to whatever is being edited.
  function previewColor(hex) {
    if (editTarget === "") {
      previewChange({ color: hex })
      return
    }
    var colors = {}
    if (preview && preview.colors) for (var k in preview.colors) colors[k] = preview.colors[k]
    colors[editTarget] = hex
    previewChange({ colors: colors })
  }

  function commitPreview() {
    commitTimer.stop()
    if (!preview) return
    var values = { lightsOn: true }
    if (preview.color) {
      values.color = preview.color
      values.themeSync = false
    }
    if (preview.colors) values.deviceColors = deviceColors
    if (preview.brightness !== undefined) values.brightness = preview.brightness
    if (preview.speed !== undefined) values.speed = preview.speed
    preview = null
    persist(values)
  }

  // Bringing OpenRGB up from the panel: the user's own unit if there is one,
  // else a localhost-only server (bin/start-openrgb). Installing it opens a
  // terminal, so any password prompt stays in the user's hands.
  property bool openrgbMissing: false
  property bool startPending: false
  readonly property string startHelper: {
    var url = String(Qt.resolvedUrl("bin/start-openrgb"))
    return url.indexOf("file://") === 0 ? url.slice(7) : url
  }
  function startOpenRGB() {
    if (startProc.running) return
    startProc.command = ["/usr/bin/bash", root.startHelper]
    startProc.running = true
  }
  function installOpenRGB() {
    Quickshell.execDetached(["/usr/bin/omarchy-launch-floating-terminal-with-presentation", "/usr/bin/omarchy-pkg-add openrgb"])
    openrgbMissing = false
  }
  onConnectedChanged: if (connected) {
    openrgbMissing = false
    startPending = false
  }

  Process {
    id: startProc
    onExited: function(exitCode) {
      if (!root) return
      root.openrgbMissing = exitCode === 3
      // The server takes a few seconds to list its devices; the bridge
      // reconnects by itself, this only keeps the button honest meanwhile.
      root.startPending = exitCode === 0
      if (root.startPending) startSettle.restart()
    }
  }

  Timer {
    id: startSettle
    interval: 15000
    onTriggered: if (root) root.startPending = false
  }

  function toggleLights() { persist({ lightsOn: !lightsOn }) }
  function setLights(on) { if (lightsOn !== on) persist({ lightsOn: on }) }
  function toggleTheme() { persist({ themeSync: !themeSync, lightsOn: true }) }
  function followTheme() { persist({ themeSync: true, lightsOn: true }) }

  function setLook(value) {
    if (!Model.effectInfo(value)) return false
    persist({ look: value, lightsOn: true })
    return true
  }

  // "" puts a device back on the shared effect.
  function setDeviceEffect(id, value) {
    if (Model.GROUP_IDS.indexOf(id) < 0) return false
    if (value !== "" && !Model.effectInfo(value)) return false
    var next = {}
    for (var k in deviceEffects) next[k] = deviceEffects[k]
    if (value === "") delete next[id]
    else next[id] = value
    persist({ deviceEffects: next, lightsOn: true })
    return true
  }

  // The effect pills and the e key go to whatever is being edited.
  function chooseEffect(value) {
    if (editTarget !== "") setDeviceEffect(editTarget, value)
    else setLook(value)
  }

  function cycleEffect(steps) {
    var list = effectChoices
    if (list.length === 0) return
    var at = 0
    for (var i = 0; i < list.length; i++) if (list[i].id === shownEffect) at = i
    chooseEffect(list[(at + steps + list.length) % list.length].id)
  }

  function setSpeed(value) {
    var n = Math.round(Number(value))
    if (!isFinite(n)) return
    persist({ speed: Math.max(0, Math.min(100, n)) })
  }

  function nudgeSpeed(steps) {
    previewChange({ speed: Math.max(0, Math.min(100, speed + steps * 10)) })
    commitTimer.restart()
  }

  function setDeviceColor(id, value) {
    if (Model.GROUP_IDS.indexOf(id) < 0) return false
    var next = {}
    for (var k in storedColors) next[k] = storedColors[k]
    if (value === "" || value === null || value === undefined) {
      delete next[id]
    } else {
      var hex = Model.hexOf(String(value))
      if (hex === "") return false
      next[id] = hex
    }
    persist({ deviceColors: next, lightsOn: true })
    return true
  }

  function clearDeviceColors() { persist({ deviceColors: ({}) }) }

  function editDevice(id) {
    editTarget = (id === editTarget || Model.GROUP_IDS.indexOf(id) < 0) ? "" : id
  }

  function choosePreset(preset) {
    if (!preset) return
    if (editTarget !== "") setDeviceColor(editTarget, preset.theme === true ? "" : preset.hex)
    else if (preset.theme === true) followTheme()
    else persist({ themeSync: false, lightsOn: true, color: Model.hexOf(preset.hex) })
  }

  function setColor(value) {
    var hex = Model.hexOf(String(value || ""))
    if (hex === "") return false
    persist({ themeSync: false, lightsOn: true, color: hex })
    return true
  }

  // A few pulses in one color for another program (QuickPuff when the Peak
  // is ready), then the lights exactly as they were. The bridge runs it over
  // its last paint and never keeps it, so no setting changes and a restart
  // mid-flash comes back on the real look.
  function flashColor(hex, times) {
    var command = Model.flashCommand(hex, times, lightsOn, connected)
    if (command.error) return command.error
    return service && service.flash(command) ? "ok" : "not connected"
  }

  function setBrightness(value) {
    var n = Math.round(Number(value))
    if (!isFinite(n)) return
    persist({ brightness: Math.max(5, Math.min(100, n)), lightsOn: true })
  }

  function nudgeBrightness(steps) {
    previewChange({ brightness: Math.max(5, Math.min(100, brightness + steps * 5)) })
    commitTimer.restart()
  }

  function nudgeHue(steps) {
    var s = hsv.s > 0 ? hsv.s : 100
    previewColor(Model.hsvToHex(hue + steps * 10, s, 100))
    commitTimer.restart()
  }

  function toggleGroup(id) {
    if (Model.GROUP_IDS.indexOf(id) < 0) return
    var next = groupMap()
    next[id] = !groupEnabled(id)
    var any = false
    for (var i = 0; i < Model.GROUP_IDS.length; i++) if (next[Model.GROUP_IDS[i]]) any = true
    persist({ groups: next, lightsOn: any })
  }

  function moveDevice(delta) {
    if (groups.length === 0) return
    var last = groups.length - 1
    var index = selectedIndex + delta
    if (index < 0) index = last
    if (index > last) index = 0
    selectedIndex = index
  }

  function toggleSelected() {
    if (selectedIndex < 0 || selectedIndex >= groups.length) return
    toggleGroup(groups[selectedIndex].id)
  }

  // Wheel and key nudges come in bursts; write the setting once they stop.
  Timer {
    id: commitTimer
    interval: 600
    repeat: false
    onTriggered: if (root) root.commitPreview()
  }

  // Deferred: these handlers can run before paintColor's own binding has
  // caught up, so pushing straight away sent the previous theme's color.
  function pushSoon() { if (leader) Qt.callLater(function() { if (root && root.leader) root.pushLive() }) }

  function viaShell(action) {
    var sh = bar ? bar.shell : null
    if (!sh || typeof sh[action] !== "function") return false
    if (action === "hide") sh.hide(moduleName)
    else sh[action](moduleName, "{}")
    return true
  }
  onDeviceAccentChanged: pushSoon()
  onSettingsChanged: pushSoon()
  onLeaderChanged: pushSoon()
  onServiceChanged: claim()
  onOpenedChanged: {
    if (opened && service && typeof service.refresh === "function") service.refresh()
    if (!opened) {
      editTarget = ""
      naming = false
      keyboardNav = false
    }
  }
  Component.onCompleted: {
    claim()
    if (leader) pushLive()
  }
  Component.onDestruction: {
    startSettle.stop()
    commitTimer.stop()
    if (service && service.owner === root) service.owner = null
  }

  Connections {
    target: root.service
    ignoreUnknownSignals: true
    function onConnectedChanged() { if (root && root.connected) root.pushSoon() }
    // Deferred: on shell exit the old leader clears owner from its
    // onDestruction, and claiming synchronously would build the IpcHandler
    // mid-teardown and segfault quickshell. A queued call never runs then.
    function onOwnerChanged() { Qt.callLater(function() { if (root) root.claim() }) }
  }

  Loader {
    active: root.leader
    sourceComponent: IpcHandler {
      target: "lights"

      // The leader answers IPC, but the panel belongs on the monitor you're
      // looking at; the shell's own summon/hide/toggle pick that copy.
      function open(): void { if (!root.viaShell("summon")) root.open() }
      function close(): void { if (!root.viaShell("hide")) root.close() }
      function show(): void { open() }
      function hide(): void { close() }
      function toggle(): void { if (!root.viaShell("toggle")) root.toggle() }
      function lights(): void { root.toggleLights() }
      // Starts the OpenRGB server when it is not running (see bin/start-openrgb).
      function start(): string {
        if (root.connected) return "already running"
        root.startOpenRGB()
        return "starting"
      }
      function on(): void { root.setLights(true) }
      function off(): void { root.setLights(false) }
      function theme(): void { root.followTheme() }
      function color(hex: string): string { return root.setColor(hex) ? "ok" : "invalid color" }
      function brightness(percent: int): void { root.setBrightness(percent) }
      // Pulses every lit device in hex 1-5 times, then puts back what was
      // showing, effects included. Saves nothing.
      function flash(hex: string, times: int): string { return root.flashColor(hex, times) }
      // device is a group id (keyboard, board, gpu, memory, ...); an empty
      // color or "reset" puts it back on the shared color.
      function deviceColor(device: string, hex: string): string {
        var value = hex === "reset" ? "" : hex
        return root.setDeviceColor(device, value) ? "ok" : "invalid device or color"
      }
      function resetColors(): void { root.clearDeviceColors() }
      // Effects: solid, breathe, flash, doubleflash, chase, cycle, rainbow, random.
      function effect(name: string): string { return root.setLook(name) ? "ok" : "unknown effect" }
      function deviceEffect(device: string, name: string): string {
        return root.setDeviceEffect(device, name === "reset" ? "" : name) ? "ok" : "invalid device or effect"
      }
      function resetEffects(): void { root.persist({ deviceEffects: ({}) }) }
      function speed(percent: int): void { root.setSpeed(percent) }
      // What each connected device can do.
      function effects(): string {
        var out = {}
        for (var i = 0; i < root.groups.length; i++) out[root.groups[i].id] = root.groups[i].effects
        return JSON.stringify(out)
      }
      function scene(name: string): string { return root.applySceneNamed(name) ? "ok" : "no such scene" }
      function saveScene(name: string): string { return root.saveScene(name) }
      function deleteScene(name: string): string { return root.deleteScene(name) ? "ok" : "no such scene" }
      function scenes(): string {
        var names = []
        for (var i = 0; i < root.scenes.length; i++) names.push(root.scenes[i].name)
        return JSON.stringify(names)
      }
      function status(): string {
        return JSON.stringify({
          on: root.lightsOn, connected: root.connected, theme: root.themeSync,
          color: root.paintColor, brightness: root.brightness, look: root.look,
          deviceColors: root.deviceColors,
          deviceEffects: root.deviceEffects, speed: root.speed,
          scene: root.activeScene >= 0 ? root.scenes[root.activeScene].name : ""
        })
      }
    }
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "\u{F0335}"
    tooltipText: root.tooltip
    useActiveColor: false
    foreground: root.lampColor
    dimmed: !root.lightsOn || !root.connected
    onPressed: function(b) {
      if (b === Qt.RightButton) root.toggleLights()
      else root.toggle()
    }
    onWheelMoved: function(delta) {
      if (!root.lightsOn) return
      root.nudgeBrightness(delta > 0 ? 1 : -1)
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    contentWidth: panel.fittedContentWidth(Style.space(360))
    contentHeight: panel.fittedContentHeight(column.implicitHeight)

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      blocked: sceneNameField.activeFocus
      onMoveRequested: function(dx, dy) {
        if (dy !== 0) {
          root.keyboardNav = true
          root.moveDevice(dy)
        }
        else if (dx !== 0) root.nudgeBrightness(dx)
      }
      onActivateRequested: root.toggleSelected()
      // Esc steps back out of device editing before it closes the panel.
      onCloseRequested: {
        if (root.editTarget !== "") root.editTarget = ""
        else root.close()
      }
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(t) {
        var k = t.toLowerCase()
        if (k === "o") root.toggleLights()
        else if (k === "t") root.toggleTheme()
        else if (k === "b" || k === "e") root.cycleEffect(t === "E" ? -1 : 1)
        else if (k === ",") root.nudgeSpeed(-1)
        else if (k === ".") root.nudgeSpeed(1)
        else if (k === "[") root.nudgeHue(-1)
        else if (k === "]") root.nudgeHue(1)
        else if (k === "-") root.nudgeBrightness(-1)
        else if (k === "=" || k === "+") root.nudgeBrightness(1)
        else if (k === "c" && root.selectedIndex < root.groups.length) root.editDevice(root.groups[root.selectedIndex].id)
        else if (k === "s") root.startNaming()
        else if (k >= "1" && k <= "9") root.applyScene(Number(k) - 1)
      }

      Column {
        id: column
        width: parent.width
        spacing: Style.space(14)

        Item {
          width: parent.width
          implicitHeight: Math.max(heroIcon.implicitHeight, heroLabels.implicitHeight, powerSwitch.implicitHeight)

          Text {
            id: heroIcon
            textFormat: Text.PlainText
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            text: "\u{F0335}"
            color: root.lightsOn && root.connected ? root.paintColor : root.fg
            font.family: root.fontFamily
            font.pixelSize: Style.font.display
            opacity: root.lightsOn && root.connected ? 0.35 + 0.65 * root.brightness / 100 : 0.45
            Behavior on color { ColorAnimation { duration: Style.duration(180) } }
          }

          ToggleSwitch {
            id: powerSwitch
            checked: root.lightsOn
            foreground: root.fg
            accent: Commons.Color.accent
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            onToggled: root.toggleLights()
          }

          Column {
            id: heroLabels
            anchors.left: heroIcon.right
            anchors.leftMargin: Style.space(14)
            anchors.right: powerSwitch.left
            anchors.rightMargin: Style.space(12)
            anchors.verticalCenter: parent.verticalCenter
            spacing: Style.space(2)

            Text {
              textFormat: Text.PlainText
              text: "Lights"
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.title
              font.bold: true
              width: parent.width
            }

            Text {
              textFormat: Text.PlainText
              text: root.heroStatus.toUpperCase()
              color: root.connected && root.lastError === "" ? root.dim : Commons.Color.urgent
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              font.bold: true
              font.letterSpacing: 1.1
              elide: Text.ElideRight
              width: parent.width
            }
          }
        }

        PanelSeparator { foreground: root.fg }

        // While a device is being edited the color controls below belong
        // to it alone.
        Item {
          visible: root.editTarget !== ""
          width: parent.width
          height: visible ? Math.max(editText.implicitHeight, editDone.implicitHeight) : 0

          Text {
            id: editText
            textFormat: Text.PlainText
            anchors.left: parent.left
            anchors.right: editDone.left
            anchors.rightMargin: Style.space(8)
            anchors.verticalCenter: parent.verticalCenter
            text: ("Editing " + root.editLabel).toUpperCase()
            color: root.fg
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            font.bold: true
            font.letterSpacing: 1.1
            elide: Text.ElideRight
          }

          Text {
            id: editDone
            textFormat: Text.PlainText
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            text: "Done"
            color: doneMouse.containsMouse ? root.fg : root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            font.bold: true

            MouseArea {
              id: doneMouse
              anchors.fill: parent
              anchors.margins: -Style.space(6)
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: root.editTarget = ""
            }
          }
        }

        // Color: the theme accent first, a few fixed colors, then the two
        // strips for anything else. Faded while the effect ignores color.
        Row {
          opacity: Model.effectWearsColor(root.shownEffect) ? 1 : 0.4
          width: parent.width
          spacing: Style.space(8)

          Repeater {
            model: root.presets
            delegate: Rectangle {
              id: chip
              required property var modelData
              required property int index
              readonly property bool chosen: {
                if (root.editTarget !== "")
                  return modelData.theme === true ? !root.editingOwn : (root.editingOwn && Model.hexOf(modelData.hex) === root.shownColor)
                return modelData.theme === true
                  ? (root.themeSync && !(root.preview && root.preview.color))
                  : (!root.themeSync && Model.hexOf(modelData.hex) === root.paintColor)
              }
              width: Style.space(28)
              height: Style.space(28)
              radius: width / 2
              color: modelData.hex
              border.width: chosen ? Math.max(2, Style.space(2)) : Math.max(1, Style.space(1))
              border.color: chosen ? root.fg : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.35)
              scale: chipMouse.containsMouse ? 1.1 : 1.0
              Behavior on scale { NumberAnimation { duration: Style.duration(110); easing.type: Easing.OutCubic } }

              // The automatic chip carries a mark: a palette for the theme, a
              // link for "same as the rest".
              Text {
                visible: modelData.theme === true
                anchors.centerIn: parent
                textFormat: Text.PlainText
                text: modelData.mark || "\u{F03D8}"
                color: Model.rgbToHsv(modelData.hex).v > 60 && Model.rgbToHsv(modelData.hex).s < 60 ? "#000000" : "#ffffff"
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
                font.bold: true
              }

              MouseArea {
                id: chipMouse
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: root.choosePreset(modelData)
              }

              PanelToolTip {
                visible: chipMouse.containsMouse
                text: modelData.name
                fontFamily: root.fontFamily
              }
            }
          }
        }

        ColorStrip {
          opacity: Model.effectWearsColor(root.shownEffect) ? 1 : 0.4
          width: parent.width
          bar: root.bar
          stops: Model.hueStops()
          value: root.hue / 360
          step: 10 / 360
          knobColor: Model.hsvToHex(root.hue, 100, 100)
          onMoved: function(v) {
            var s = root.hsv.s > 0 ? root.hsv.s : 100
            root.previewColor(Model.hsvToHex(Math.round(v * 359), s, 100))
          }
          onReleased: root.commitPreview()
        }

        ColorStrip {
          opacity: Model.effectWearsColor(root.shownEffect) ? 1 : 0.4
          width: parent.width
          bar: root.bar
          stops: Model.saturationStops(root.hue)
          value: root.hsv.s / 100
          step: 0.05
          knobColor: root.shownColor !== "" ? root.shownColor : "#ffffff"
          onMoved: function(v) {
            root.previewColor(Model.hsvToHex(root.hue, Math.round(v * 100), 100))
          }
          onReleased: root.commitPreview()
        }

        Item {
          width: parent.width
          implicitHeight: Math.max(brightnessIcon.implicitHeight, brightnessSlider.implicitHeight)

          Text {
            id: brightnessIcon
            textFormat: Text.PlainText
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            text: "\u{F00DF}"
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.icon
          }

          PanelSlider {
            id: brightnessSlider
            bar: root.bar
            anchors.left: brightnessIcon.right
            anchors.leftMargin: Style.space(10)
            anchors.right: brightnessText.left
            anchors.rightMargin: Style.space(10)
            anchors.verticalCenter: parent.verticalCenter
            minimum: 5
            maximum: 100
            step: 5
            integer: true
            value: root.brightness
            onMoved: function(v) { root.previewChange({ brightness: Math.round(v) }) }
            onReleased: function(v) {
              root.previewChange({ brightness: Math.round(v) })
              root.commitPreview()
            }
          }

          Text {
            id: brightnessText
            textFormat: Text.PlainText
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            width: Style.space(40)
            horizontalAlignment: Text.AlignRight
            text: root.brightness + "%"
            color: root.fg
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
            font.bold: true
          }
        }

        // Effects run in each controller's firmware, or in software over
        // Direct mode for USB peripherals without firmware modes. Only those
        // some lit device (or the edited one) can do are offered.
        // Equal cells, three to a row: pills sized to their words wrapped
        // into a ragged second line.
        Grid {
          id: fxGrid
          visible: root.effectChoices.length > 1 || root.editTarget !== ""
          width: parent.width
          columns: 3
          spacing: Style.space(6)
          readonly property real cell: (width - spacing * (columns - 1)) / columns

          Repeater {
            model: root.editTarget !== ""
              ? [{ id: "", label: "Shared" }].concat(root.effectChoices)
              : root.effectChoices
            delegate: Rectangle {
              id: fxPill
              required property var modelData
              readonly property bool active: root.editTarget !== ""
                ? (modelData.id === "" ? !root.editingOwnEffect : (root.editingOwnEffect && root.shownEffect === modelData.id))
                : root.look === modelData.id
              width: fxGrid.cell
              height: Style.space(26)
              radius: Style.cornerRadius
              color: active
                ? Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.22)
                : (fxMouse.containsMouse ? Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.08) : "transparent")
              border.width: 1
              border.color: active ? Commons.Color.accent : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.25)

              Text {
                id: fxText
                anchors.centerIn: parent
                width: parent.width - Style.space(12)
                horizontalAlignment: Text.AlignHCenter
                elide: Text.ElideRight
                textFormat: Text.PlainText
                text: modelData.label
                color: fxPill.active ? root.fg : root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.body
                font.bold: fxPill.active
              }

              MouseArea {
                id: fxMouse
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: root.chooseEffect(modelData.id)
              }
            }
          }
        }

        Item {
          visible: root.anyMoving
          width: parent.width
          height: visible ? Math.max(speedIcon.implicitHeight, speedSlider.implicitHeight) : 0

          Text {
            id: speedIcon
            textFormat: Text.PlainText
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            text: "\u{F04C5}"
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.icon
          }

          PanelSlider {
            id: speedSlider
            bar: root.bar
            anchors.left: speedIcon.right
            anchors.leftMargin: Style.space(10)
            anchors.right: speedText.left
            anchors.rightMargin: Style.space(10)
            anchors.verticalCenter: parent.verticalCenter
            minimum: 0
            maximum: 100
            step: 10
            integer: true
            value: root.speed
            onMoved: function(v) { root.previewChange({ speed: Math.round(v) }) }
            onReleased: function(v) {
              root.previewChange({ speed: Math.round(v) })
              root.commitPreview()
            }
          }

          Text {
            id: speedText
            textFormat: Text.PlainText
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            width: Style.space(40)
            horizontalAlignment: Text.AlignRight
            text: root.speed <= 20 ? "Slow" : (root.speed >= 80 ? "Fast" : root.speed + "%")
            color: root.fg
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
            font.bold: true
          }
        }

        Text {
          textFormat: Text.PlainText
          visible: text !== ""
          width: parent.width
          wrapMode: Text.WordWrap
          text: {
            var bits = []
            if (root.unsupportedNote !== "") bits.push(root.unsupportedNote)
            if (!Model.effectWearsColor(root.shownEffect)) bits.push(Model.effectLabel(root.shownEffect) + " brings its own colors.")
            return bits.join(" ")
          }
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
        }

        PanelSeparator { foreground: root.fg }

        PanelSectionHeader {
          text: "SCENES"
          foreground: root.fg
          fontFamily: root.fontFamily
        }

        Flow {
          width: parent.width
          spacing: Style.space(6)
          visible: !root.naming

          Repeater {
            model: root.scenes
            delegate: Rectangle {
              id: pill
              required property var modelData
              required property int index
              readonly property bool active: index === root.activeScene
              width: pillRow.implicitWidth + Style.space(20)
              height: Style.space(28)
              radius: height / 2
              color: active
                ? Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.22)
                : (pillMouse.containsMouse ? Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.08) : "transparent")
              border.width: 1
              border.color: active ? Commons.Color.accent : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.25)

              Row {
                id: pillRow
                anchors.centerIn: parent
                spacing: Style.space(6)

                Rectangle {
                  anchors.verticalCenter: parent.verticalCenter
                  width: Style.space(8)
                  height: width
                  radius: width / 2
                  color: modelData.themeSync ? Commons.Color.accent : (modelData.color !== "" ? modelData.color : "#ffffff")
                }

                Text {
                  textFormat: Text.PlainText
                  anchors.verticalCenter: parent.verticalCenter
                  text: modelData.name
                  color: pill.active ? root.fg : root.dim
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.body
                  font.bold: pill.active
                }
              }

              MouseArea {
                id: pillMouse
                anchors.fill: parent
                hoverEnabled: true
                acceptedButtons: Qt.LeftButton | Qt.RightButton
                cursorShape: Qt.PointingHandCursor
                onClicked: function(mouse) {
                  if (mouse.button === Qt.RightButton) root.deleteScene(modelData.name)
                  else root.applyScene(index)
                }
              }

              PanelToolTip {
                visible: pillMouse.containsMouse
                text: (index < 9 ? (index + 1) + " · " : "") + modelData.brightness + "% · right click deletes"
                fontFamily: root.fontFamily
              }
            }
          }

          // Saves what the lights are doing now as a new scene.
          Rectangle {
            visible: root.scenes.length < Model.MAX_SCENES
            width: height
            height: Style.space(28)
            radius: height / 2
            color: addMouse.containsMouse ? Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.08) : "transparent"
            border.width: 1
            border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.25)

            Text {
              anchors.centerIn: parent
              textFormat: Text.PlainText
              text: "+"
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.subtitle
              font.bold: true
            }

            MouseArea {
              id: addMouse
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: root.startNaming()
            }

            PanelToolTip {
              visible: addMouse.containsMouse
              text: "Save the current lights as a scene"
              fontFamily: root.fontFamily
            }
          }
        }

        TextField {
          id: sceneNameField
          visible: root.naming
          width: parent.width
          height: visible ? implicitHeight : 0
          foreground: root.fg
          placeholderText: "Scene name, Enter saves, Esc cancels"
          maximumLength: 24
          onAccepted: {
            if (Model.sceneName(text) !== "") root.saveScene(text)
            root.stopNaming()
          }
          Keys.onEscapePressed: function(event) {
            root.stopNaming()
            event.accepted = true
          }
        }

        PanelSeparator { foreground: root.fg }

        PanelSectionHeader {
          text: "DEVICES"
          foreground: root.fg
          fontFamily: root.fontFamily
        }

        Text {
          textFormat: Text.PlainText
          visible: root.connected && root.groups.length === 0
          width: parent.width
          wrapMode: Text.WordWrap
          text: "OpenRGB reported no lighting devices."
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
        }

        Text {
          textFormat: Text.PlainText
          visible: !root.connected
          width: parent.width
          wrapMode: Text.WordWrap
          text: root.openrgbMissing
            ? "OpenRGB is not installed. It is the one dependency: it knows how to talk to the keyboard, the board, the GPU and the RAM."
            : "Waiting for the OpenRGB server on 127.0.0.1:6742. The color goes back on by itself once it is up."
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
        }

        Button {
          visible: !root.connected
          enabled: !startProc.running && !root.startPending
          opacity: enabled ? 1 : 0.5
          bordered: true
          iconText: root.openrgbMissing ? "\u{F01DA}" : "\u{F040A}"
          text: root.openrgbMissing ? "Install OpenRGB\u2026"
            : (startProc.running || root.startPending ? "Starting\u2026" : "Start OpenRGB")
          foreground: root.fg
          fontFamily: root.fontFamily
          onClicked: root.openrgbMissing ? root.installOpenRGB() : root.startOpenRGB()
        }

        Repeater {
          model: root.groups
          delegate: Rectangle {
            id: row
            required property var modelData
            required property int index
            readonly property bool on: root.groupEnabled(modelData.id)
            width: column.width
            implicitHeight: Style.space(48)
            radius: Style.cornerRadius
            color: root.keyboardNav && index === root.selectedIndex
              ? Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.08)
              : (rowMouse.containsMouse ? Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.05) : "transparent")

            MouseArea {
              id: rowMouse
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: {
                root.selectedIndex = index
                root.toggleGroup(modelData.id)
              }
            }

            // The color this device is set to. Click it to give the device
            // its own color. A small dot appears only when the hardware
            // reports something else (it hasn't taken the color).
            Rectangle {
              id: swatch
              readonly property bool editing: root.editTarget === modelData.id
              anchors.left: parent.left
              anchors.leftMargin: Style.space(8)
              anchors.verticalCenter: parent.verticalCenter
              width: Style.space(22)
              height: width
              radius: width / 2
              color: row.on ? root.colorOf(modelData.id) : "transparent"
              border.width: editing ? Math.max(2, Style.space(2)) : 1
              border.color: editing ? root.fg : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, swatchMouse.containsMouse ? 0.8 : 0.4)
              scale: swatchMouse.containsMouse ? 1.1 : 1.0
              Behavior on color { ColorAnimation { duration: Style.duration(180) } }
              Behavior on scale { NumberAnimation { duration: Style.duration(110); easing.type: Easing.OutCubic } }

              // An effect that brings its own colors shows as a spectrum.
              Rectangle {
                readonly property string fx: root.effectOf(modelData.id)
                visible: row.on && !Model.effectWearsColor(fx) && root.supports(modelData.id, fx)
                anchors.fill: parent
                anchors.margins: 1
                radius: width / 2
                gradient: Gradient {
                  orientation: Gradient.Horizontal
                  GradientStop { position: 0.0; color: "#ff3b30" }
                  GradientStop { position: 0.33; color: "#30d158" }
                  GradientStop { position: 0.66; color: "#4a81f7" }
                  GradientStop { position: 1.0; color: "#bf5af2" }
                }
              }

              Rectangle {
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                width: Style.space(8)
                height: width
                radius: width / 2
                visible: row.on && root.hardwareDiffers(modelData.id, modelData.color)
                color: modelData.color
                border.width: 1
                border.color: Commons.Color.background
              }

              MouseArea {
                id: swatchMouse
                anchors.fill: parent
                anchors.margins: -Style.space(4)
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                  root.selectedIndex = row.index
                  root.editDevice(modelData.id)
                }
              }

              PanelToolTip {
                visible: swatchMouse.containsMouse
                text: swatch.editing ? "Done" : "Color and effect for " + Model.groupLabel(modelData.id) + " (C)"
                fontFamily: root.fontFamily
              }
            }

            Column {
              anchors.left: swatch.right
              anchors.leftMargin: Style.space(12)
              anchors.right: rowSwitch.left
              anchors.rightMargin: Style.space(8)
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(1)

              Text {
                textFormat: Text.PlainText
                width: parent.width
                text: Model.groupLabel(modelData.id)
                color: row.on ? root.fg : root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.subtitle
                font.bold: true
                elide: Text.ElideRight
              }

              Text {
                textFormat: Text.PlainText
                width: parent.width
                text: {
                  if (!row.on) return "Dark"
                  var bits = []
                  if (root.deviceColors[modelData.id] !== undefined) bits.push("Own color")
                  if (modelData.count > 1) bits.push(modelData.count + (modelData.id === "memory" ? " sticks" : " devices"))
                  var fx = root.effectOf(modelData.id)
                  if (fx !== "solid") bits.push(root.supports(modelData.id, fx) ? Model.effectLabel(fx) : "Solid, no " + Model.effectLabel(fx).toLowerCase())
                  if (root.deviceEffects[modelData.id] !== undefined) bits.push("Own effect")
                  return bits.length ? bits.join(" · ") : "Shared color"
                }
                color: root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
                elide: Text.ElideRight
              }
            }

            ToggleSwitch {
              id: rowSwitch
              checked: row.on
              interactive: false
              foreground: root.fg
              accent: Commons.Color.accent
              anchors.right: parent.right
              anchors.rightMargin: Style.space(8)
              anchors.verticalCenter: parent.verticalCenter
            }
          }
        }

      }
    }
  }
}
