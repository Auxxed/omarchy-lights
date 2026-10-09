import QtQuick
import Quickshell.Io
import qs.Commons
import qs.Ui
import "Model.js" as Model

// Lights for this machine: keyboard, motherboard, graphics card and the four
// RAM sticks as one row. The bar icon is the color the hardware is wearing.
// Right click turns every included device off.
Panel {
  id: root
  moduleName: "auxxed.lights"
  ipcTarget: "lights"
  manageIpc: false

  readonly property var service: (bar && bar.shell && typeof bar.shell.serviceFor === "function")
    ? bar.shell.serviceFor(moduleName) : null
  readonly property bool leader: {
    var items = bar && typeof bar.moduleWidgets === "function" ? bar.moduleWidgets(moduleName) : null
    if (!items || !items.length) return true
    return items[0] === root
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
  readonly property string paintColor: themeSync ? deviceAccent : storedColor
  readonly property color lampColor: (lightsOn && connected && paintColor !== "") ? paintColor : fg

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
        mode: Model.modeLabel(item.mode),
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
    var list = [{ id: "theme", name: "Theme", hex: deviceAccent !== "" ? deviceAccent : "#ffffff", theme: true }]
    for (var i = 0; i < Model.PRESETS.length; i++) list.push(Model.PRESETS[i])
    return list
  }

  readonly property string tooltip: {
    if (!connected) return "Lights, OpenRGB is not running"
    if (!lightsOn) return "Lights off"
    if (themeSync) return "Lights, following the theme"
    return "Lights"
  }

  readonly property string heroStatus: {
    if (!service) return "Starting"
    if (!connected) return Model.plain(lastError !== "" ? lastError : "OpenRGB is not running", 80)
    if (!lightsOn) return "Off"
    if (groups.length === 0) return "No devices"
    if (themeSync) return "Following the theme"
    return look === "breathe" ? "Breathing" : "On"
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

  function toggleLights() {
    persist({ lightsOn: !lightsOn })
  }

  function toggleTheme() {
    persist({ themeSync: !themeSync, lightsOn: true })
  }

  function setLook(value) {
    if (value !== "solid" && value !== "breathe") return
    persist({ look: value, lightsOn: true })
  }

  function choosePreset(preset) {
    if (!preset) return
    if (preset.theme === true) persist({ themeSync: true, lightsOn: true })
    else persist({ themeSync: false, lightsOn: true, color: Model.hexOf(preset.hex) })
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

  onDeviceAccentChanged: if (leader) pushLive()
  onSettingsChanged: if (leader) pushLive()
  onLeaderChanged: if (leader) pushLive()
  onServiceChanged: if (leader) pushLive()
  Component.onCompleted: if (leader) pushLive()

  Connections {
    target: root.service
    ignoreUnknownSignals: true
    function onConnectedChanged() { if (root.leader && root.connected) root.pushLive() }
  }

  IpcHandler {
    enabled: root.leader
    target: "lights"

    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.toggle() }
    function lights(): void { root.toggleLights() }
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
      onMoveRequested: function(dx, dy) { if (dy !== 0) root.moveDevice(dy) }
      onActivateRequested: root.toggleSelected()
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(t) {
        if (t === "o" || t === "O") root.toggleLights()
        else if (t === "t" || t === "T") root.toggleTheme()
        else if (t === "b" || t === "B") root.setLook(root.look === "breathe" ? "solid" : "breathe")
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
            opacity: root.lightsOn && root.connected ? 1 : 0.45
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
              color: root.dim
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

        Toggle {
          width: parent.width
          label: "Follow the theme"
          description: "The accent color, on every device that is switched on"
          checked: root.themeSync
          foreground: root.fg
          accent: Color.accent
          fontFamily: root.fontFamily
          onClicked: root.toggleTheme()
        }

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
                ? root.themeSync
                : (!root.themeSync && Model.hexOf(modelData.hex) === root.paintColor)
              width: Style.space(26)
              height: Style.space(26)
              radius: width / 2
              color: modelData.hex
              border.width: chosen ? Math.max(2, Style.space(2)) : Math.max(1, Style.space(1))
              border.color: chosen ? root.fg : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.35)

              MouseArea {
                id: chipMouse
                anchors.fill: parent
                hoverEnabled: true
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
          text: "Breathing runs on the devices that have it. The keyboard stays solid."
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
          text: "OpenRGB reported no lighting devices."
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
              : "transparent"

            MouseArea {
              anchors.fill: parent
              onClicked: {
                root.selectedIndex = index
                root.toggleGroup(modelData.id)
              }
            }

            Column {
              anchors.left: parent.left
              anchors.leftMargin: Style.space(10)
              anchors.right: rowSwitch.left
              anchors.rightMargin: Style.space(8)
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(1)

              Text {
                textFormat: Text.PlainText
                width: parent.width
                text: Model.groupLabel(modelData.id)
                color: root.fg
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
                  if (modelData.count > 1) bits.push(modelData.count + " sticks")
                  if (modelData.mode !== "") bits.push(modelData.mode)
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
      }
    }
  }
}
