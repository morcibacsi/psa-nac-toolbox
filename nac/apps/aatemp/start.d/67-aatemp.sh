#!/bin/sh
# The outside temperature over Android Auto: started at every boot by
# /Data/mnt-wt/custom/start.sh, and run again after a change of the settings
# (/Data/mnt-wt/custom/etc/aatemp.conf).
#
# On 1920x720 NACs this script does nothing: their side columns show the temperature.
# Android Auto full screen (64-aafs.sh) hides those, and its left column then draws
# share/aatemp/column.qml instead, with the same settings. On other NACs:
#
#   - The box is drawn in Android Auto's own window, which lies over the phone's
#     picture. A copy of that window's QML (read-only datastore) with
#     the box added is made in /run and bind-mounted over the original.
#     AndroidAutoApp reads the file once, when Android Auto is first opened after
#     its start: when that was before this script, the box comes at the next start.
#     Nothing is restarted for it.
#   - The temperature is byte 6 (filtered; else 5) of the CAN frame 0x0F6: value / 2 - 40.
#     Every 10 s this script asks the App service for its latest CAN frames (GET
#     canframes.json; it is the one reader of /dev/vuc_spy) and writes what the box
#     shows to NOW. The box looks there every 2 s, and hides without that file.
#   - Rounded as the NAC does it (TemperatureGroup::getTemperature): halves up above
#     zero, cut off below.
# Nothing on the root filesystem or the datastore changes. With ENABLED=0, or when
# this file is deleted, the box goes away at once.
#
# BusyBox 1.21.1 sh. Must keep LF line endings.

CUSTOM=/Data/mnt-wt/custom
CONF=$CUSTOM/etc/aatemp.conf
SELF=$CUSTOM/start.d/67-aatemp.sh
QML=/media/datastore/ui/HMIApplications/AAuto/qml/AAutoHMILib/INTERNET_0033SkinLogic.qml
R=/run/nac-aatemp
NOW=$R/now              # "<temperature>|<C or F>|<1: ice warning>|<X>|<Y>"
LOADED=$R/loaded        # written by the box when AndroidAutoApp has loaded it
STATE=/tmp/nac-aatemp.state
PIDFILE=/tmp/nac-aatemp.pid
PROC=/proc
SCREEN=/sys/class/graphics/fb0/virtual_size
COLUMN=/run/nac-aafs/qml/LWHDScreenUILogicZ5.qml     # full screen's copy of the left column
SERVICE="127.0.0.1 18300"
EVERY=10
ICE=30                  # snowflake up to this, 1/10 degrees C

state() { echo "$1" > "$STATE"; echo "$1"; }

conf() {        # conf KEY DEFAULT MAX: the last valid line of the settings file
    v=$(sed -n "s/^[ 	]*$1[ 	]*=[ 	]*\([0-9][0-9]*\)[ 	]*\(#.*\)*\$/\1/p" "$CONF" 2>/dev/null | tail -n 1)
    [ -n "$v" ] && [ "${#v}" -le 5 ] && [ "$v" -le "$3" ] || v=$2
    echo "$v"
}

# --- the temperature ---

ask() {         # one WebSocket request; the mask is 0, so the text goes out as it is
    printf 'GET /?api=1 HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nOrigin: null\r\nSec-WebSocket-Key: bmFjLXRvb2xib3gxMjM0NQ==\r\nSec-WebSocket-Version: 13\r\n\r\n'
    printf '\201\250\000\000\000\000%s' '{"method":"GET","path":"canframes.json"}'    # 40 characters
    sleep 1
}

frame() {       # the bytes of 0x0F6 in the reply on stdin, when not older than 5 s
    tr '[' '\n' | sed -n 's/^"0F6","\([0-9A-F]\{14,16\}\)",\([0-9]*\)\].*/\1 \2/p' | {
        read -r hex age || exit 0
        [ "$age" -le 5000 ] && echo "$hex"
    }
}

shown() {       # shown HEX FAHRENHEIT: "<temperature>|<unit>|<ice>", nothing when the car sends none
    b=$(echo "$1" | cut -c13-14)
    [ "$b" != FF ] || b=$(echo "$1" | cut -c11-12)
    case $b in ''|FF) return ;; esac
    t=$((0x$b * 5 - 400))       # 1/10 degrees C
    ice=0
    [ $t -gt $ICE ] || ice=1
    unit=C
    [ "$2" != 1 ] || { t=$((t * 9 / 5 + 320)); unit=F; }
    up=0
    [ $((t % 10)) -lt 5 ] || up=1
    echo "$((t / 10 + up))|$unit|$ice"
}

put_now() {
    if [ -z "$1" ]; then rm -f "$NOW"
    elif [ "$(cat "$NOW" 2>/dev/null)" != "$1" ]; then echo "$1" > "$NOW.new" && mv -f "$NOW.new" "$NOW"
    fi
}

feed() {
    said=
    while [ -f "$SELF" ]; do
        s=$(shown "$(ask | nc $SERVICE 2>/dev/null | frame)" "$(conf FAHRENHEIT 0 1)")
        put_now "${s:+$s|$(conf X 0 1900)|$(conf Y 0 700)}"
        now=none
        [ -z "$s" ] || now=yes
        [ "$now" = "$said" ] || { said=$now; echo "$(date) temperature: $now $s"; }
        sleep $EVERY
    done
    rm -f "$NOW"        # the app was removed
    unmount
    rm -f "$PIDFILE" "$STATE"
}

wide() {        # 1920x720, with side columns
    w=$(cut -d, -f1 "$SCREEN" 2>/dev/null)
    [ "${w:-0}" -ge 1900 ]
}

# --- the box ---

QM=$(readlink -f "$QML" 2>/dev/null); QM=${QM:-$QML}    # /proc/mounts has the real path
mounted() { grep -q "^[^ ]* $QM[ \\]" "$PROC/mounts"; }
unmount() {
    i=0
    while mounted && [ $i -lt 5 ]; do umount -l "$QML"; i=$((i + 1)); done
}

box() {
    cat << 'EOF'
        // nac-toolbox: the outside temperature over Android Auto (start.d/67-aatemp.sh)
        Rectangle {
            id: nacTemp
            property var now: []
            property int misses: 0
            property bool big: parent.height > 600
            property bool ice: now.length === 5 && now[2] === "1"
            property int atX: now.length === 5 ? parseInt(now[3], 10) : 0
            property int atY: now.length === 5 ? parseInt(now[4], 10) : 0
            function read() {
                var r = new XMLHttpRequest()
                r.onreadystatechange = function() {
                    if (r.readyState !== XMLHttpRequest.DONE) return
                    var p = r.responseText.trim().split("|")
                    if (p.length === 5) { misses = 0; if (p.join("|") !== now.join("|")) now = p }
                    else if (++misses > 1 && now.length) now = []
                }
                r.open("GET", "file:///run/nac-aatemp/now")
                r.send()
            }
            // the settings are screen pixels
            x: atX > 0 ? Math.max(0, Math.min(atX - root.x, parent.width - width)) : big ? parent.width - width - 20 : ice ? 136 : 150
            y: atY > 0 ? Math.max(0, Math.min(atY - root.y, parent.height - height)) : big ? 36 : 422
            // 800x480: between Android Auto's microphone (ends at about 125) and media card (from about 242);
            // -17 with the snowflake is 100 wide, so then it starts further left
            width: nacTempRow.width + (big ? 32 : ice ? 16 : 24)
            height: big ? 52 : 36
            radius: height / 2
            color: "#E6101010"
            border.color: "#B0B0B0"
            border.width: 2
            visible: now.length === 5 && AAutoApi.renderingHandled && !AAutoApi.firstUserExperienceEnabled
            Row {
                id: nacTempRow
                anchors.centerIn: parent
                spacing: 3
                Text {
                    id: nacTempValue
                    text: nacTemp.now.length === 5 ? nacTemp.now[0] : ""
                    color: "white"
                    font.family: Style.ambiance.specific_statusline_temperature_font_family
                    font.pixelSize: nacTemp.big ? 36 : 26
                }
                Text {
                    anchors.baseline: nacTempValue.baseline
                    text: nacTemp.now.length === 5 ? "°" + nacTemp.now[1] : ""
                    color: "white"
                    font.family: Style.ambiance.specific_statusline_temperature_font_family
                    font.pixelSize: nacTemp.big ? 22 : 17
                }
                Image {
                    anchors.verticalCenter: parent.verticalCenter
                    source: "image://ambiance/1305_Snow"
                    width: nacTemp.big ? implicitWidth : 18
                    height: nacTemp.big ? implicitHeight : 18
                    fillMode: Image.PreserveAspectFit
                    visible: nacTemp.ice
                }
            }
            Timer {
                interval: 2000; running: true; repeat: true; triggeredOnStart: true
                onTriggered: nacTemp.read()
            }
            Component.onCompleted: {
                var w = new XMLHttpRequest()
                w.open("PUT", "file:///run/nac-aatemp/loaded")
                w.send(root.x + "," + root.y + " " + parent.width + "x" + parent.height)
            }
        }
EOF
}

fits() {        # is it the window this was made for? What the box relies on, not its exact text
    for l in 'import QtQuick 2.' 'import UiKit 1.' 'import AAutoApi 1.' 'FullscreenContentScreen {' '    id: root' \
             '        id: globalcontainer' 'AAutoApi.renderingHandled' 'AAutoApi.firstUserExperienceEnabled'; do
        grep -qF "$l" "$1" || { echo "no \"$l\""; return 1; }
    done
    [ "$(tr -d '\r' < "$1" | grep -v '^[ 	]*$' | tail -n 2 | tr '\n' ' ')" = "    } } " ] || { echo "another end"; return 1; }
}

add_box() {     # add_box ORIGINAL: the box as the last thing in globalcontainer, so on top
    box > "$R/box"
    tr -d '\r' < "$1" | awk -v box="$R/box" '{ a[NR] = $0 } /^    }$/ { e = NR }
        END { for (i = 1; i <= NR; i++) { if (i == e) while ((getline l < box) > 0) print l; print a[i] } }'
}

feeder() {
    p=$(cat "$PIDFILE" 2>/dev/null)
    [ -n "$p" ] && grep -q aatemp "$PROC/$p/cmdline" 2>/dev/null && echo "$p"
}

case $1 in
--feed)
    echo $$ > "$PIDFILE"
    feed
    exit 0
    ;;
"") ;;
*) echo "usage: $0 [--feed]"; exit 1 ;;
esac

p=$(feeder)
[ -z "$p" ] || kill "$p"
rm -f "$NOW" "$PIDFILE"
unmount
if [ "$(conf ENABLED 0 1)" != 1 ]; then
    state "off: ENABLED=0"
    exit 0
fi
if wide; then
    if grep -q aatemp "$COLUMN" 2>/dev/null; then state "on: drawn by Android Auto full screen"
    else state "off: this screen's side column shows the temperature; only Android Auto full screen hides it"
    fi
    exit 0
fi
[ -f "$QML" ] || { state "off: no $QML"; exit 1; }
mkdir -p "$R" && chmod 777 "$R" || { state "error: can't write $R"; exit 1; }
echo "$(sha256sum "$QML")"
if ! why=$(fits "$QML"); then
    mkdir -p "$CUSTOM/var" && cp "$QML" "$CUSTOM/var/aatemp-window.qml" 2>/dev/null    # to look at
    state "off: Android Auto's window is another one here ($why)"
    exit 1
fi
add_box "$QML" > "$R/window.qml"
if ! grep -q 'id: nacTemp$' "$R/window.qml" || ! mount --bind "$R/window.qml" "$QML"; then
    state "error: can't put the box in Android Auto's window"
    exit 1
fi
[ -f "$CUSTOM/bin/nac-appserver" ] && state "on" || state "on, but it needs the App service"
setsid sh "$0" --feed > /tmp/nac-custom/67-aatemp-feed.log 2>&1 < /dev/null &
