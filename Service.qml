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

  // The one bar widget (of one per monitor) that pushes the theme color and
  // answers `omarchy-shell lights`. Any other takes over when it goes away.
  property var owner: null

  property var request: null
  property string lastSent: ""
  property bool stopping: false

  readonly property string bridgePath: {
    var url = String(Qt.resolvedUrl("bridge/lights.py"))
    if (url.indexOf("file://") === 0)
      url = url.slice(7)
    return url
  }

  // Throttle, not debounce: a drag sends a frame every 80 ms instead of
  // waiting for the pointer to stop. The bridge also drops stale frames.
  function apply(payload) {
    request = payload
    if (!flushTimer.running) flushTimer.start()
  }

  // Re-read what the controllers report, for the device swatches.
  function refresh() {
    if (bridge.running) bridge.write("{\"op\":\"refresh\"}\n")
  }

  // A flash (Model.flashCommand) skips the throttle and is never lastSent:
  // the bridge runs it over its last paint and puts that back. A paint still
  // waiting goes first, so what comes back is the newest look.
  function flash(command) {
    if (!bridge.running) return false
    flushTimer.stop()
    flush()
    bridge.write(JSON.stringify(command) + "\n")
    return true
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
    // A plugin reload can fire this after the service is torn down.
    onTriggered: if (root) root.flush()
  }

  // lights.py reconnects to OpenRGB by itself; this only restarts the
  // process when it dies, waiting longer each time it dies again quickly
  // (2 s doubling to 5 min) so a broken install doesn't respawn forever.
  Timer {
    id: restartTimer
    property real startedAt: 0
    interval: 2000
    repeat: false
    onTriggered: {
      if (!root || root.stopping) return
      startedAt = Date.now()
      bridge.running = true
    }
  }

  Process {
    id: bridge
    command: ["/usr/bin/python3", "-I", "-S", root.bridgePath]
    stdinEnabled: true

    stdout: SplitParser {
      splitMarker: "\n"
      onRead: function(data) { if (root) root.handleLine(data) }
    }

    stderr: SplitParser {
      splitMarker: "\n"
      onRead: function(data) {
        var text = String(data || "").replace(/^\s+|\s+$/g, "")
        if (text !== "") console.warn("lights: " + text.slice(0, 200))
      }
    }

    onRunningChanged: if (root && bridge.running) root.flush()

    onExited: function(exitCode, exitStatus) {
      if (!root) return
      root.connected = false
      root.groups = []
      root.lastSent = ""
      if (root.stopping) return
      if (root.lastError === "") root.lastError = "OpenRGB bridge stopped"
      var quick = Date.now() - restartTimer.startedAt < 60000
      restartTimer.interval = quick ? Math.min(restartTimer.interval * 2, 300000) : 2000
      restartTimer.restart()
    }
  }

  Component.onCompleted: {
    restartTimer.startedAt = Date.now()
    bridge.running = true
  }
  Component.onDestruction: {
    stopping = true
    flushTimer.stop()
    restartTimer.stop()
    if (bridge.running) bridge.write("{\"op\":\"quit\"}\n")
  }
}
