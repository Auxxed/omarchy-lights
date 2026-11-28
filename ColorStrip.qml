import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// A draggable color track: hue across the spectrum, or saturation from white
// to the chosen hue. `stops` is seven colors spread evenly along the track.
Item {
  id: root

  property QtObject bar: null
  property var stops: []
  property real value: 0
  property real step: 0.02
  property color knobColor: "#ffffff"
  property bool dragging: false
  property real liveValue: value

  readonly property real trackHeight: Math.max(Style.space(10), Math.round(Style.spacing.controlHeight * 0.3))
  readonly property real knobSize: trackHeight + Style.space(8)
  readonly property real progress: Math.max(0, Math.min(1, liveValue))
  readonly property bool _hot: mouseArea.containsMouse || dragging

  signal moved(real value)
  signal released(real value)

  onValueChanged: if (!dragging) liveValue = value

  implicitWidth: Style.space(200)
  implicitHeight: knobSize + Style.space(4)

  function stopColor(i) {
    return stops && stops.length > i ? stops[i] : "#808080"
  }

  Rectangle {
    id: track
    anchors.verticalCenter: parent.verticalCenter
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.leftMargin: root.knobSize / 2
    anchors.rightMargin: root.knobSize / 2
    height: root.trackHeight
    radius: height / 2
    border.width: 1
    border.color: Qt.rgba(0, 0, 0, 0.25)

    gradient: Gradient {
      orientation: Gradient.Horizontal
      GradientStop { position: 0 / 6; color: root.stopColor(0) }
      GradientStop { position: 1 / 6; color: root.stopColor(1) }
      GradientStop { position: 2 / 6; color: root.stopColor(2) }
      GradientStop { position: 3 / 6; color: root.stopColor(3) }
      GradientStop { position: 4 / 6; color: root.stopColor(4) }
      GradientStop { position: 5 / 6; color: root.stopColor(5) }
      GradientStop { position: 6 / 6; color: root.stopColor(6) }
    }
  }

  BorderSurface {
    width: root.knobSize
    height: root.knobSize
    radius: width / 2
    color: root.knobColor
    borderSpec: Border.flat(root.bar ? root.bar.foreground : Commons.Color.foreground, Math.max(2, Style.space(2)))
    anchors.verticalCenter: track.verticalCenter
    x: track.x + track.width * root.progress - width / 2
    scale: root._hot ? 1.12 : 1.0

    Behavior on x {
      enabled: !root.dragging
      NumberAnimation { duration: Style.duration(140); easing.type: Easing.OutCubic }
    }
    Behavior on scale {
      NumberAnimation { duration: Style.duration(110); easing.type: Easing.OutCubic }
    }
  }

  MouseArea {
    id: mouseArea
    anchors.fill: parent
    hoverEnabled: true
    cursorShape: Qt.PointingHandCursor

    function valueAt(x) {
      return Math.max(0, Math.min(1, (x - track.x) / Math.max(1, track.width)))
    }

    onPressed: function(mouse) {
      root.dragging = true
      root.liveValue = valueAt(mouse.x)
      root.moved(root.liveValue)
    }
    onPositionChanged: function(mouse) {
      if (!root.dragging) return
      root.liveValue = valueAt(mouse.x)
      root.moved(root.liveValue)
    }
    onReleased: {
      root.dragging = false
      root.released(root.liveValue)
      root.liveValue = Qt.binding(function() { return root.value })
    }
    onWheel: function(wheel) {
      var next = Math.max(0, Math.min(1, root.liveValue + (wheel.angleDelta.y > 0 ? root.step : -root.step)))
      root.liveValue = next
      root.moved(next)
      root.released(next)
      root.liveValue = Qt.binding(function() { return root.value })
    }
  }
}
