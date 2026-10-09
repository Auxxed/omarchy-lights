import QtQuick
import Quickshell.Io

// One bridge for every monitor. The panel decides the color and which groups
// are on; this item only keeps the process and the last report.
Item {
  id: root

  property var shell: null
  property var manifest: null

  property bool connected: false
  property string lastError: ""
  property var groups: []

  property var request: null
  property string lastSent: ""
  property bool stopping: false

  readonly property string bridgePath: {
    var url = String(Qt.resolvedUrl("bridge/lights.py"))
    if (url.indexOf("file://") === 0)
      url = url.slice(7)
    return url
  }

  function apply(payload) {
    request = payload
    flushTimer.restart()
  }

  function flush() {
    if (!request || !bridge.running) return
    var body = JSON.stringify(request)
    if (body === lastSent) return
    bridge.write(body + "\n")
    lastSent = body
  }

  function handleLine(line) {
    var trimmed = String(line || "").replace(/^\s+|\s+$/g, "")
    if (trimmed === "" || trimmed.length > 8192) return
    var msg
    try {
      msg = JSON.parse(trimmed)
    } catch (e) {
      return
    }
    if (!msg || typeof msg !== "object") return
    if (msg.event === "result") {
      if (msg.ok === false) {
        lastError = String(msg.error || "OpenRGB rejected the command").slice(0, 160)
        lastSent = ""
      }
      return
    }
    if (msg.event !== "state") return
    var up = msg.connected === true
    connected = up
    groups = up && msg.groups && typeof msg.groups.length === "number" ? msg.groups : []
    lastError = up ? String(msg.error || "").slice(0, 160) : String(msg.error || "OpenRGB is not running").slice(0, 160)
    if (!up) lastSent = ""
  }

  Timer {
    id: flushTimer
    interval: 80
    repeat: false
    onTriggered: root.flush()
  }

  Timer {
    id: restartTimer
    interval: 2000
    repeat: false
    onTriggered: bridge.running = true
  }

  Process {
    id: bridge
    command: ["/usr/bin/python3", "-I", "-S", root.bridgePath]
    stdinEnabled: true

    stdout: SplitParser {
      splitMarker: "\n"
      onRead: function(data) { root.handleLine(data) }
    }

    stderr: SplitParser {
      splitMarker: "\n"
      onRead: function(data) {
        var text = String(data || "").replace(/^\s+|\s+$/g, "")
        if (text !== "") console.warn("lights: " + text.slice(0, 200))
      }
    }

    onRunningChanged: if (bridge.running) root.flush()

    onExited: function(exitCode, exitStatus) {
      root.connected = false
      root.groups = []
      root.lastSent = ""
      if (root.stopping) return
      if (root.lastError === "") root.lastError = "OpenRGB bridge stopped"
      restartTimer.restart()
    }
  }

  Component.onCompleted: bridge.running = true
  Component.onDestruction: {
    stopping = true
    restartTimer.stop()
    if (bridge.running) bridge.write("{\"op\":\"quit\"}\n")
  }
}
