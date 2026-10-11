import QtQuick
import Quickshell.Io
import qs.Commons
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
  readonly property color fg: bar ? bar.foreground : Color.foreground
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property color dim: Qt.darker(fg, 1.45)

  readonly property string accentHex: Model.hexOf(Color.accent)
  readonly property bool vivid: setting("vivid", false) === true
  readonly property string deviceAccent: {
    var hex = accentHex
    if (hex === "") return ""
    return vivid ? Model.ledAccent(hex) : hex
  }
  readonly property bool themeSync: setting("themeSync", true) !== false
  readonly property bool lightsOn: setting("lightsOn", true) !== false
  readonly property string look: setting("look", "solid") === "breathe" ? "breathe" : "solid"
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
      out.push({
        id: id,
        count: count,
        color: Model.hexOf(item.color),
        canBreathe: item.canBreathe === true
      })
    }
    return out
  }

  readonly property bool anyBreathe: {
    for (var i = 0; i < groups.length; i++) if (groups[i].canBreathe) return true
    return false
  }

  // The first chip is automatic: the theme accent for the shared color, or
  // "same as the rest" while a device is being edited.
  readonly property var presets: {
    var list = editTarget !== ""
      ? [{ id: "shared", name: "Same as the rest", hex: paintColor !== "" ? paintColor : "#ffffff", theme: true, mark: "=" }]
      : [{ id: "theme", name: "Theme accent", hex: deviceAccent !== "" ? deviceAccent : "#ffffff", theme: true, mark: "A" }]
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
      : (themeSync && !(preview && preview.color) ? "Theme accent" : paintColor.toUpperCase())]
    if (ownColorCount > 0) bits.push(ownColorCount + " own " + (ownColorCount === 1 ? "color" : "colors"))
    if (look === "breathe") bits.push("Breathing")
    return bits.join(" · ")
  }

  property int selectedIndex: 0

  // Scenes: saved setups of everything but power. Seeded with two until the
  // first one is saved or deleted.
  readonly property var scenes: Model.cleanScenes(settings ? settings.scenes : undefined)
  readonly property var currentScene: ({
    themeSync: themeSync,
    color: Model.hexOf(storedColor),
    brightness: storedBrightness,
    look: look,
    groups: Model.cleanGroups(setting("groups", ({}))),
    colors: storedColors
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
      groups: scene.groups,
      deviceColors: scene.colors,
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
      groups: setting("groups", ({})),
      colors: storedColors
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
    preview = null
    persist(values)
  }

  function toggleLights() { persist({ lightsOn: !lightsOn }) }
  function setLights(on) { if (lightsOn !== on) persist({ lightsOn: on }) }
  function toggleTheme() { persist({ themeSync: !themeSync, lightsOn: true }) }
  function followTheme() { persist({ themeSync: true, lightsOn: true }) }

  function setLook(value) {
    if (value !== "solid" && value !== "breathe") return
    persist({ look: value, lightsOn: true })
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
    onTriggered: root.commitPreview()
  }

  // Deferred: these handlers can run before paintColor's own binding has
  // caught up, so pushing straight away sent the previous theme's color.
  function pushSoon() { if (leader) Qt.callLater(pushLive) }
  onDeviceAccentChanged: pushSoon()
  onSettingsChanged: pushSoon()
  onLeaderChanged: pushSoon()
  onServiceChanged: claim()
  onOpenedChanged: {
    if (opened && service && typeof service.refresh === "function") service.refresh()
    if (!opened) {
      editTarget = ""
      naming = false
    }
  }
  Component.onCompleted: {
    claim()
    if (leader) pushLive()
  }
  Component.onDestruction: if (service && service.owner === root) service.owner = null

  Connections {
    target: root.service
    ignoreUnknownSignals: true
    function onConnectedChanged() { if (root.connected) root.pushSoon() }
    // Deferred: on shell exit the old leader clears owner from its
    // onDestruction, and claiming synchronously would build the IpcHandler
    // mid-teardown and segfault quickshell. A queued call never runs then.
    function onOwnerChanged() { Qt.callLater(root.claim) }
  }

  Loader {
    active: root.leader
    sourceComponent: IpcHandler {
      target: "lights"

      function open(): void { root.open() }
      function close(): void { root.close() }
      function show(): void { root.open() }
      function hide(): void { root.close() }
      function toggle(): void { root.toggle() }
      function lights(): void { root.toggleLights() }
      function on(): void { root.setLights(true) }
      function off(): void { root.setLights(false) }
      function theme(): void { root.followTheme() }
      function color(hex: string): string { return root.setColor(hex) ? "ok" : "invalid color" }
      function brightness(percent: int): void { root.setBrightness(percent) }
      // device is a group id (keyboard, board, gpu, memory, ...); an empty
      // color or "reset" puts it back on the shared color.
      function deviceColor(device: string, hex: string): string {
        var value = hex === "reset" ? "" : hex
        return root.setDeviceColor(device, value) ? "ok" : "invalid device or color"
      }
      function resetColors(): void { root.clearDeviceColors() }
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
        if (dy !== 0) root.moveDevice(dy)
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
        else if (k === "b") root.setLook(root.look === "breathe" ? "solid" : "breathe")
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
            Behavior on color { ColorAnimation { duration: 180 } }
          }

          ToggleSwitch {
            id: powerSwitch
            checked: root.lightsOn
            foreground: root.fg
            accent: Color.accent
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
              color: root.connected && root.lastError === "" ? root.dim : Color.urgent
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
            text: ("Color for " + root.editLabel).toUpperCase()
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
        // strips for anything else.
        Row {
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
              Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }

              // The automatic chip carries a mark: A for the theme, = for
              // "same as the rest".
              Text {
                visible: modelData.theme === true
                anchors.centerIn: parent
                textFormat: Text.PlainText
                text: modelData.mark || "A"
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

        ButtonGroup {
          visible: root.anyBreathe
          width: parent.width
          height: visible ? implicitHeight : 0
          options: [
            { value: "solid", label: "Solid" },
            { value: "breathe", label: "Breathe" }
          ]
          value: root.look
          foreground: root.fg
          accent: Color.accent
          fontFamily: root.fontFamily
          focusable: false
          onChanged: function(value) { root.setLook(value) }
        }

        Text {
          textFormat: Text.PlainText
          visible: root.look === "breathe"
          width: parent.width
          wrapMode: Text.WordWrap
          text: "Breathing runs in the firmware of the devices that have it. The keyboard stays solid."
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
                ? Qt.rgba(Color.accent.r, Color.accent.g, Color.accent.b, 0.22)
                : (pillMouse.containsMouse ? Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.08) : "transparent")
              border.width: 1
              border.color: active ? Color.accent : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.25)

              Row {
                id: pillRow
                anchors.centerIn: parent
                spacing: Style.space(6)

                Rectangle {
                  anchors.verticalCenter: parent.verticalCenter
                  width: Style.space(8)
                  height: width
                  radius: width / 2
                  color: modelData.themeSync ? Color.accent : (modelData.color !== "" ? modelData.color : "#ffffff")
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
          text: "Waiting for the OpenRGB server on 127.0.0.1:6742. The color goes back on by itself once it is up."
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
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
            color: index === root.selectedIndex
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
            // its own color; the small dot is what the hardware reports.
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
              Behavior on color { ColorAnimation { duration: 180 } }
              Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }

              Rectangle {
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                width: Style.space(8)
                height: width
                radius: width / 2
                visible: row.on && modelData.color !== "" && modelData.color !== "#000000"
                color: modelData.color
                border.width: 1
                border.color: Color.background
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
                text: swatch.editing ? "Done" : "Color for " + Model.groupLabel(modelData.id)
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
                  if (root.look === "breathe") bits.push(modelData.canBreathe ? "Breathing" : "Solid")
                  return bits.length ? bits.join(" · ") : "On"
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
              accent: Color.accent
              anchors.right: parent.right
              anchors.rightMargin: Style.space(8)
              anchors.verticalCenter: parent.verticalCenter
            }
          }
        }

        Text {
          textFormat: Text.PlainText
          width: parent.width
          wrapMode: Text.WordWrap
          text: "O power · T theme · C device color · S save scene · 1–9 scenes · [ ] hue · ← → brightness"
          color: root.dim
          opacity: 0.7
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
        }
      }
    }
  }
}
