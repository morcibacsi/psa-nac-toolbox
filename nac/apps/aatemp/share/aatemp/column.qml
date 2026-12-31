// The outside temperature over full-screen Android Auto on 1920x720 NACs. The NAC's left side
// column makes this into an item (aafs, start.d/64-aafs.sh: COL_LEFT) and shrinks its window to
// it while "shown". From the column come groupTemperature, the NAC's own temperature, and
// aafsHide, true while Android Auto is in front. The settings are read here every 5 s.
// Other screens: start.d/67-aatemp.sh. Must keep LF line endings.
import QtQuick 2.0
import UiKit 1.0

Rectangle {
    id: nacTemp
    property int atX: 1670
    property int atY: 36
    property int boxWidth: 140
    property int boxHeight: 52
    property bool enabledInConf: false
    // the children of the stock group: anchor, number (hidden when the car sends none), ice warning, unit
    property var parts: groupTemperature.item ? groupTemperature.item.children : []
    property bool shown: enabledInConf && parts.length > 3 && parts[1].visible

    // as conf() in 67-aatemp.sh: the last valid line, the default when it is over the limit
    function parse(text) {
        var max = { ENABLED: 1, X: 1900, Y: 700 }
        var v = { ENABLED: 0, X: 0, Y: 0 }
        text.split("\n").forEach(function(line) {
            var m = /^\s*(ENABLED|X|Y)\s*=\s*(\d{1,9})\s*(#.*)?$/.exec(line)
            if (m) v[m[1]] = parseInt(m[2], 10)
        })
        for (var key in v) if (v[key] > max[key]) v[key] = 0
        return v
    }
    function read() {
        var r = new XMLHttpRequest()
        r.onreadystatechange = function() {
            if (r.readyState !== XMLHttpRequest.DONE) return
            var v = parse(r.responseText)
            atX = v.X > 0 ? Math.min(v.X, 1920 - boxWidth) : 1670
            atY = v.Y > 0 ? Math.min(v.Y, 720 - boxHeight) : 36
            enabledInConf = v.ENABLED === 1
        }
        r.open("GET", "file:///Data/mnt-wt/custom/etc/aatemp.conf")
        r.send()
    }
    Timer { interval: 5000; repeat: true; running: aafsHide; triggeredOnStart: true; onTriggered: nacTemp.read() }

    anchors.fill: parent
    visible: aafsHide && shown
    radius: height / 2
    color: "#E6101010"
    border.color: "#B0B0B0"
    border.width: 2
    Row {
        anchors.centerIn: parent
        spacing: 3
        Text {
            id: nacTempValue
            text: nacTemp.shown ? nacTemp.parts[1].text : ""
            color: "white"
            font.family: Style.ambiance.specific_statusline_temperature_font_family
            font.pixelSize: 36
        }
        Text {
            anchors.baseline: nacTempValue.baseline
            text: nacTemp.shown ? nacTemp.parts[3].text : ""
            color: "white"
            font.family: Style.ambiance.specific_statusline_temperature_font_family
            font.pixelSize: 22
        }
        Image {
            anchors.verticalCenter: parent.verticalCenter
            source: "image://ambiance/1305_Snow"
            visible: nacTemp.shown && nacTemp.parts[2].visible
        }
    }
}
