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
#   - Every 10 s this script writes what the box shows to NOW. The box looks there every
#     2 s, and hides without that file.
#   - The temperature is the NAC's own, with its unit and ice warning, read from a memory its
#     programs share (OWN_SIZE; only read). It must agree with the car's: byte 6 (filtered;
#     else 5) of the CAN frame 0x0F6, value / 2 - 40, from the App service (GET canframes.json;
#     it is the one reader of /dev/vuc_spy). When it doesn't, as on a firmware with
#     another layout, the car's is shown, in Celsius.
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
ICE=30                  # snowflake up to this, 1/10 degrees C, without the NAC's own values
# The NAC's programs share the temperature, unit and ice warning as they show them in a System V
# shared memory (SettingsSharedMemory in libHmiCommon.so): its size, and where the 48 bytes start.
# In them: 6 the ice warning, 36 the unit (1: Fahrenheit), 44 the temperature in 1/10 degrees.
OWN_SIZE=1420
OWN_AT=1344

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

celsius() {     # celsius HEX: 1/10 degrees C, nothing when the car sends none
    b=$(echo "$1" | cut -c13-14)
    [ "$b" != FF ] || b=$(echo "$1" | cut -c11-12)
    case $b in ''|FF) return ;; esac
    echo $((0x$b * 5 - 400))
}

block() {       # the 48 bytes with the NAC's own values, as numbers (see OWN_SIZE)
    id=$(awk -v size=$OWN_SIZE '$4 == size { print $2; exit }' "$PROC/sysvipc/shm" 2>/dev/null)
    p=$(pidof AndroidAutoApp | cut -d' ' -f1)
    [ -n "$id" ] && [ -n "$p" ] || return
    a=$(sed -n "s/^\([0-9a-f]*\)-[^ ]* [^ ]* [^ ]* [^ ]* $id  *[^ ]*SYSV.*/\1/p" "$PROC/$p/maps" | head -n 1)
    [ -n "$a" ] || return
    dd if="$PROC/$p/mem" bs=4 skip=$(((0x$a + OWN_AT) / 4)) count=12 2>/dev/null | hexdump -v -e '1/1 "%u "'
}

own() {         # own CELSIUS BYTES: "<1/10 degrees> <1: Fahrenheit> <1: ice warning>", when they fit the car's
    echo "$2" | awk -v c="$1" '
        NF != 48 || $7 > 1 || $37 > 1 || $38 + $39 + $40 { exit }
        {
            v = $45 + 256 * $46 + 65536 * $47 + 16777216 * $48
            if (v >= 2147483648) v -= 4294967296
            d = v - ($37 ? c * 9 / 5 + 320 : c)
            if (d >= -40 && d <= 40) printf "%d %d %d\n", v, $37, $7
        }'
}

show() {        # show TENTHS FAHRENHEIT ICE: "<temperature>|<unit>|<ice>"
    up=0
    [ $(($1 % 10)) -lt 5 ] || up=1
    unit=C
    [ "$2" != 1 ] || unit=F
    echo "$(($1 / 10 + up))|$unit|$3"
}

put_now() {
    if [ -z "$1" ]; then rm -f "$NOW"
    elif [ "$(cat "$NOW" 2>/dev/null)" != "$1" ]; then echo "$1" > "$NOW.new" && mv -f "$NOW.new" "$NOW"
    fi
}

feed() {
    said=
    while [ -f "$SELF" ]; do
        s=
        now=none
        c=$(celsius "$(ask | nc $SERVICE 2>/dev/null | frame)")
        if [ -n "$c" ]; then
            bytes=$(block)
            o=$(own "$c" "$bytes")
            if [ -n "$o" ]; then
                now="the NAC's own"
                s=$(show $o)
            else
                now="from the car, in Celsius"
                ice=0
                [ "$c" -gt $ICE ] || ice=1
                s=$(show "$c" 0 $ice)
            fi
        fi
        put_now "${s:+$s|$(conf X 0 1900)|$(conf Y 0 700)}"
        if [ "$now" != "$said" ]; then
            said=$now
            echo "$(date) temperature: $now $s"
            [ -z "$c" ] || [ -n "$o" ] || echo "car: $c, the NAC's values not recognised: ${bytes:-none}"
        fi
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
