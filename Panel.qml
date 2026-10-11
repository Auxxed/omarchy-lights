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

  // Hue and saturation of the color on the strips. Gray has no hue, so the
  // hue strip keeps the last one it had.
  property int lastHue: 0
  readonly property var hsv: Model.rgbToHsv(paintColor !== "" ? paintColor : "#ffffff")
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

  readonly property var presets: {
    var list = [{ id: "theme", name: "Theme accent", hex: deviceAccent !== "" ? deviceAccent : "#ffffff", theme: true }]
    for (var i = 0; i < Model.PRESETS.length; i++) list.push(Model.PRESETS[i])
    return list
  }

  readonly property string tooltip: {
    if (!connected) return "Lights, OpenRGB is not running"
    if (!lightsOn) return "Lights off"
    return "Lights " + brightness + "%" + (themeSync ? ", following the theme" : "")
  }

  readonly property string heroStatus: {
    if (!service) return "Starting"
    if (!connected) return Model.plain(lastError !== "" ? lastError : "OpenRGB is not running", 80)
    if (lastError !== "") return Model.plain(lastError, 80)
    if (!lightsOn) return "Off"
    if (groups.length === 0) return "No devices"
    var bits = [themeSync && !preview ? "Theme accent" : paintColor.toUpperCase()]
    if (look === "breathe") bits.push("Breathing")
    return bits.join(" · ")
  }

  property int selectedIndex: 0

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

  function commitPreview() {
    commitTimer.stop()
    if (!preview) return
    var values = { lightsOn: true }
    if (preview.color) {
      values.color = preview.color
      values.themeSync = false
    }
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

  function choosePreset(preset) {
    if (!preset) return
    if (preset.theme === true) followTheme()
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
    previewChange({ color: Model.hsvToHex(hue + steps * 10, s, 100) })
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
  onOpenedChanged: if (opened && service && typeof service.refresh === "function") service.refresh()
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
      function status(): string {
        return JSON.stringify({
          on: root.lightsOn, connected: root.connected, theme: root.themeSync,
          color: root.paintColor, brightness: root.brightness, look: root.look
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
      onMoveRequested: function(dx, dy) {
        if (dy !== 0) root.moveDevice(dy)
        else if (dx !== 0) root.nudgeBrightness(dx)
      }
      onActivateRequested: root.toggleSelected()
      onCloseRequested: root.close()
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
              readonly property bool chosen: modelData.theme === true
                ? (root.themeSync && !root.preview)
                : (!root.themeSync && Model.hexOf(modelData.hex) === root.paintColor)
              width: Style.space(28)
              height: Style.space(28)
              radius: width / 2
              color: modelData.hex
              border.width: chosen ? Math.max(2, Style.space(2)) : Math.max(1, Style.space(1))
              border.color: chosen ? root.fg : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.35)
              scale: chipMouse.containsMouse ? 1.1 : 1.0
              Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }

              // The theme chip carries an "A" so it reads as automatic.
              Text {
                visible: modelData.theme === true
                anchors.centerIn: parent
                textFormat: Text.PlainText
                text: "A"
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
            root.previewChange({ color: Model.hsvToHex(Math.round(v * 359), s, 100) })
          }
          onReleased: root.commitPreview()
        }

        ColorStrip {
          width: parent.width
          bar: root.bar
          stops: Model.saturationStops(root.hue)
          value: root.hsv.s / 100
          step: 0.05
          knobColor: root.paintColor !== "" ? root.paintColor : "#ffffff"
          onMoved: function(v) {
            root.previewChange({ color: Model.hsvToHex(root.hue, Math.round(v * 100), 100) })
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

            // What the hardware reports it is showing right now.
            Rectangle {
              id: swatch
              anchors.left: parent.left
              anchors.leftMargin: Style.space(10)
              anchors.verticalCenter: parent.verticalCenter
              width: Style.space(14)
              height: width
              radius: width / 2
              color: modelData.color !== "" && modelData.color !== "#000000" ? modelData.color : "transparent"
              border.width: 1
              border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.4)
              Behavior on color { ColorAnimation { duration: 180 } }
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
          text: "O power · T theme · [ ] hue · ← → brightness"
          color: root.dim
          opacity: 0.7
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
        }
      }
    }
  }
}
