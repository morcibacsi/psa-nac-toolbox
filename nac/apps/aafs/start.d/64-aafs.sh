#!/bin/sh
# Android Auto full screen: started at every boot by /Data/mnt-wt/custom/start.sh,
# and run again by nac-uart-manager or the NAC settings page after a change
# (Tasks > Android Auto full screen). See docs/research/AA_FULLSCREEN.md.
#
# Settings: /Data/mnt-wt/custom/etc/aafs.conf (FULLSCREEN=1 to switch it on;
# the side columns then also move away while Android Auto is in front;
# TEMPERATURE=1 keeps the outside temperature over it, at TEMP_X, TEMP_Y).
#
# With FULLSCREEN=1 (only on the firmwares it was made for, 42.01.72.32,
# 42.03.31.32 and 42.03.33.42: the SHA-256 of libAAutoHMILib is checked first,
# and the library checks every word it patches):
#   - /home/root/cfg asks AndroidAutoApp for 1080p video, of which the
#     middle 1920x720 is shown. /home/root is on the read-only root
#     filesystem, so a copy of it with cfg is made in /run (tmpfs) and
#     bind-mounted over it.
#   - a systemd drop-in in /run loads libnac-aafs.so into AndroidAutoApp; it
#     patches the app's visible area to the whole width as the app starts.
#   - AndroidAutoApp is restarted to read both, then Bluetooth (a restart of
#     that app leaves Bluetooth stuck otherwise, AA_WIRELESS.md) and the
#     Android Auto service (oip-pi-androidauto.service: its picture and
#     touches follow the new size). That one through 65-aanav.sh, which owns
#     the service's LD_PRELOAD and adds libnac-aafs.so to it while our drop-in
#     exists: it fixes the service's crop and touches for phones that choose 720p.
#   - copies of the two side columns' QML (read-only
#     datastore, checked by SHA-256) are made in /run with some lines more
#     (below the screen and transparent while the status line is in its
#     projection state, "SMALL", and the main menu isn't over it),
#     bind-mounted over the originals, and the process that draws them
#     (ovip-sys-hmi-uifwkappprocess.service) restarted. The left one reads the
#     TEMP... settings itself each time Android Auto comes to the front, so
#     they need no restart.
# With FULLSCREEN=0 all of that is undone, with the same restarts, but only if
# anything was on. Nothing on the root filesystem changes; a reboot without
# this script leaves the NAC as it came. Nothing is restarted when the NAC
# already runs the way the settings ask.
#
# While a clashing feature of NAC UNCHAINED is installed (CLASH says so), it
# stays off as with FULLSCREEN=0.
#
# If AndroidAutoApp doesn't stay up patched, everything is undone and that
# build of the library is remembered in FAILED: it isn't tried again (at the
# next boot either) until the library changes or FAILED is deleted (the
# manager does when it applies the settings). If the columns' process doesn't
# stay up with the copies, only they are undone. Status for the manager: STATE.
#
# 64-aafs.sh, 65-aanav.sh and 66-aawifi.sh restart the same services, and
# start.sh starts them all at once: each takes LOCK first, and at boot this one
# gets it first (TURN; the other two wait for it while FULLSCREEN=1). Otherwise
# 65-aanav.sh's 20 s check came first, and our restarts ended a session the user
# had started meanwhile.
#
# The restarts never leave AndroidAutoApp waiting for a connection that is gone:
# if the service goes away while the app is connecting, the app stays "connecting"
# and ignores every phone and dongle until it is restarted (2026-12-25). So the
# app is stopped first (that ends a session properly), then the service, and the
# new app starts with nothing to connect to until the service is back.
#
# Early: nac-aafs.service runs "64-aafs.sh --early" seconds after power-on, before
# the app first starts. It puts the cfg and the library in place without restarting
# anything, and only what a normal run saw working (ARMED). The normal run then
# finds them as asked. "64-aafs.sh --unhook" deletes that step.
# The side columns have a step of their own (nac-aafs-columns.service,
# share/aafs/columns-early.sh). Their process starts with the interface, which must
# never wait for us, so that step is a race: this script restarts the process only
# when the files came too late for it.
#
# Installed by nac-uart-manager from
# nac/apps/aafs/start.d/64-aafs.sh; the
# library's source is nac/apps/aafs/src/. Must keep LF line endings.

C=/Data/mnt-wt/custom/etc/aafs.conf
L=/Data/mnt-wt/custom/bin/libnac-aafs.so
FAILED=/Data/mnt-wt/custom/etc/aafs.failed
CLASH=/Data/mnt-wt/custom/share/aafs/clash
HMILIB=/usr/lib/ovip/AAuto/libAAutoHMILib.so.1.0.0
# libAAutoHMILib's SHA-256 and the firmware it is from (aafs.c has their patches)
HMI_SHAS="b7d3a29c64d4fb2ab88f6a12c273b569d6dbbd72233124801c684c9622a8a270:42.01.72.32
ab2ac924ea397347cc2a9bb00defe68a547d1afc12470385301bdd5c6fd3a3cc:42.03.31.32
3dee14d35b2acc8d4070639931c0a2b32dc18e9561a17ffb1e51a00cdb87d538:42.03.33.42"
APP=ovip-sys-connsrv-androidauto.service
SERVICE=oip-pi-androidauto.service
COLUMNS=ovip-sys-hmi-uifwkappprocess.service
D=/run/systemd/system/ovip-sys-connsrv-androidauto.service.d
F=$D/50-aafs.conf
R=/run/nac-aafs
H=/home/root
QD=/media/datastore/ui/HMIApplications/UIFramework/UIFwkApplications/HMIInternalApplication/qml/StatusBar
QL=LWHDScreenUILogicZ5.qml
QL_SHA=669a764529f436b50df3781cd0d5c16f4039f51d4c22abddea5b4ad735815983   # 42.01.72.32
QR=RWHDScreenUILogicZ5.qml
QR_SHA=f9a928324eb9e3fc6789368c9d5a00f0ff67a7f855d06fe6a82ba6431ddb52e5   # 42.01.72.32
STATE=/tmp/nac-aafs.state
LOG=/tmp/nac-aafs.log
CROP_LOG=/tmp/nac-aafs-crop.log   # the library's report from the Android Auto service
AANAV=/Data/mnt-wt/custom/start.d/65-aanav.sh
LOCK=/run/nac-aa.lock
TURN=/run/nac-aafs.turn   # this script has had LOCK since the boot
PROC=/proc
SETTLE=20   # seconds AndroidAutoApp must stay up patched
COLUMNS_SETTLE=10

# the early step (--early): see "before the first start"
ARMED=/Data/mnt-wt/custom/var/aafs.armed
TRIES=/Data/mnt-wt/custom/var/aafs.tries
ENVF=/run/nac-aafs.env   # the environment --early gives the service
EARLY_UNIT=/Data/mnt-wt/custom/share/aafs/nac-aafs.service
EARLY_CONF="[Service]
EnvironmentFile=-$ENVF"
WANTED_BY="oip-cpi-mandatory.target"   # in every start; it doesn't wait for the step
SVC=$APP
SYSTEMD=/etc/systemd/system
OSRELEASE=/etc/os-release
EARLY_LOG=/run/nac-aafs.early.log
EARLY_MAX=12   # seconds
MAX_TRIES=3
COL_UNIT=/Data/mnt-wt/custom/share/aafs/nac-aafs-columns.service
COL_STORE=/Data/mnt-wt/custom/var/aafs-columns   # what columns-early.sh puts in place

CFG="readFromFile=true
screenWidth=1920
screenHeight=1080
widthMargin=0
heigthMargin=360
videoDPI=240
videoResolution=1080p"

state() { echo "$*" > "$STATE"; echo "$*"; }
setting() { sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*\([01]\).*/\1/p" "$C" 2>/dev/null | tail -n 1; }

app_pid() { pidof AndroidAutoApp | cut -d' ' -f1; }
mounted() { grep -q " $H " "$PROC/mounts"; }
loaded() { p=$(app_pid); [ -n "$p" ] && grep -q libnac-aafs "$PROC/$p/maps" 2>/dev/null; }
patched() {
    loaded && grep "^pid=$p " "$LOG" 2>/dev/null | tail -n 1 |
        grep -qE "^pid=$p (patched|already) [^ ]+ fallbacks=(patched|already)( |$)"
}
service_pid() { pidof conn_AndroidAutoProjection.out | cut -d' ' -f1; }
# the library in the Android Auto service too (only through 65-aanav.sh)
crop_loaded() { [ ! -f "$AANAV" ] || { p=$(service_pid); [ -n "$p" ] && grep -q libnac-aafs "$PROC/$p/maps" 2>/dev/null; }; }
crop_state() {
    [ -f "$AANAV" ] || { echo "720p phones: no crop fix ($AANAV missing)"; return; }
    p=$(service_pid)
    r=$(grep "^pid=$p crop=" "$CROP_LOG" 2>/dev/null | tail -n 1 | sed 's/.*crop=//; s/ touch=/, touch /; s/ firmware=.*//')
    echo "720p crop ${r:-not reported}"
}
QM=$(readlink -f "$QD" 2>/dev/null); QM=${QM:-$QD}   # /proc/mounts has the real path (/media is a link)
# also a copy deleted while mounted: /proc/mounts then has "<path>\040(deleted)"
column_mounted() { grep -qF -e " $QM/$1 " -e " $QM/$1\040(deleted) " "$PROC/mounts"; }
columns_pid() { pidof HMIInternalApplication | cut -d' ' -f1; }

# --- before the first start (--early) ---
# Only what a normal run saw working (ARMED), and at most MAX_TRIES starts in a
# row without a normal run seeing it work again: then the normal run does it.
put() { mkdir -p "${1%/*}" && echo "$2" > "$1.new" && mv -f "$1.new" "$1"; }
build_id() { sed -n 's/^BUILD_ID=//p' "$OSRELEASE" 2>/dev/null | head -n 1 | tr -d '" '; }

may_start_early() {   # what this start would have
    [ "$(cat "$ARMED" 2>/dev/null)" = "$1" ] || { echo "not seen working yet"; return 1; }
    n=$(cat "$TRIES" 2>/dev/null)
    case $n in ''|*[!0-9]*) n=0 ;; esac
    if [ "$n" -ge "$MAX_TRIES" ]; then
        rm -f "$ARMED"
        echo "not seen working after $n starts"
        return 1
    fi
    put "$TRIES" $((n + 1))   # can't count: don't try
}

# It works: the next start may do it early
arm() {
    [ "$(cat "$ARMED" 2>/dev/null)" = "$1" ] || put "$ARMED" "$1"
    rm -f "$TRIES"
    install_early "$SVC" || echo "can't write the early step to $SYSTEMD"
}

# The early step: small files on the read-only root filesystem, written once.
# The drop-in only names ENVF; without that file the service starts as it came.
install_early() {
    u=$SYSTEMD/${EARLY_UNIT##*/}
    c=$SYSTEMD/$1.d/50-${u##*/}.conf
    same=1
    cmp -s "$EARLY_UNIT" "$u" && [ "$(cat "$c" 2>/dev/null)" = "$EARLY_CONF" ] || same=
    for w in $WANTED_BY; do [ -L "$SYSTEMD/$w.wants/${u##*/}" ] || same=; done
    [ -z "$same" ] || return 0
    [ -f "$EARLY_UNIT" ] && mount -o remount,rw / || return 1
    cp "$EARLY_UNIT" "$u.tmp" && chmod 644 "$u.tmp" && mv -f "$u.tmp" "$u" &&
        mkdir -p "${c%/*}" && echo "$EARLY_CONF" > "$c.tmp" && chmod 644 "$c.tmp" && mv -f "$c.tmp" "$c"
    rc=$?
    for w in $WANTED_BY; do
        [ $rc = 0 ] && { mkdir -p "$SYSTEMD/$w.wants" && ln -sf "$u" "$SYSTEMD/$w.wants/${u##*/}" || rc=1; }
    done
    sync
    mount -o remount,ro / || echo "the root filesystem is still writable until the next start"
    return $rc
}

# The side columns' step: one unit and its link
install_columns() {
    u=$SYSTEMD/${COL_UNIT##*/}
    w=$SYSTEMD/$WANTED_BY.wants/${COL_UNIT##*/}
    cmp -s "$COL_UNIT" "$u" && [ -L "$w" ] && return 0
    [ -f "$COL_UNIT" ] && mount -o remount,rw / || return 1
    cp "$COL_UNIT" "$u.tmp" && chmod 644 "$u.tmp" && mv -f "$u.tmp" "$u" && mkdir -p "${w%/*}" && ln -sf "$u" "$w"
    rc=$?
    sync
    mount -o remount,ro / || echo "the root filesystem is still writable until the next start"
    return $rc
}

remove_columns() {
    rm -rf "$COL_STORE"
    u=$SYSTEMD/${COL_UNIT##*/}
    w=$SYSTEMD/$WANTED_BY.wants/${COL_UNIT##*/}
    [ -e "$u" ] || [ -L "$w" ] || return 0
    mount -o remount,rw / || return 1
    rm -f "$w" "$u" "$u.tmp"
    sync
    mount -o remount,ro / || echo "the root filesystem is still writable until the next start"
    return 0
}

# What the copies are made of, and the copies themselves
# (no apostrophes or backslashes in the QML: it is quoted and echoed here)
COL_INSERT='    // nac-uart-manager (Android Auto full screen): off the screen while a projection is in front
    property bool aafsSmall: StatusLineApi.statusBarState === "SMALL"
    property bool aafsMenu: false   // the main menu is over it (the state stays SMALL)
    property bool aafsHide: aafsSmall && !aafsMenu
    y: aafsHide ? ScreenInfo.height : 0
    opacity: aafsHide ? 0 : 1
    Connections {
        target: screenManager
        onSgnFocusLost: aafsMenu = true
        onSgnFocusGained: aafsMenu = false
    }'
# The outside temperature over Android Auto: the column shrinks to a small box with the
# values of the stock group (its children: anchor, number, ice warning, unit)
COL_LEFT='    property bool aafsShow: false
    property int aafsX: 1670
    property int aafsY: 36
    property var aafsParts: groupTemperature.item ? groupTemperature.item.children : []
    property bool aafsPill: aafsHide && aafsShow && aafsParts.length > 3 && aafsParts[1].visible
    function aafsRead() {
        var r = new XMLHttpRequest()
        r.onreadystatechange = function() {
            if (r.readyState !== XMLHttpRequest.DONE || !r.responseText) return
            var v = { TEMPERATURE: 0, TEMP_X: 1670, TEMP_Y: 36 }
            r.responseText.split(String.fromCharCode(10)).forEach(function(line) {
                var at = line.indexOf("=")
                var key = line.substring(0, at).trim()
                var n = parseInt(line.substring(at + 1), 10)
                if (at > 0 && v[key] !== undefined && n >= 0) v[key] = n
            })
            aafsX = Math.min(v.TEMP_X, 1780)
            aafsY = Math.min(v.TEMP_Y, 668)
            aafsShow = v.TEMPERATURE === 1
        }
        r.open("GET", "file:///Data/mnt-wt/custom/etc/aafs.conf")
        r.send()
    }
    onAafsHideChanged: if (aafsHide) aafsRead()
    Component.onCompleted: aafsRead()
    states: State {
        when: aafsPill
        PropertyChanges { target: idLWHDScreenUILogicZ5; x: aafsX; y: aafsY; width: 140; height: 52; opacity: 1 }
        PropertyChanges { target: groupTemperature.parent.parent; opacity: 0; enabled: false }
    }
    Rectangle {
        anchors.fill: parent
        visible: aafsPill
        radius: height / 2
        color: "#E6101010"
        border.color: "#B0B0B0"
        border.width: 2
        Row {
            anchors.centerIn: parent
            spacing: 3
            Text {
                id: aafsValue
                text: aafsPill ? aafsParts[1].text : ""
                color: "white"
                font.family: Style.ambiance.specific_statusline_temperature_font_family
                font.pixelSize: 36
            }
            Text {
                anchors.baseline: aafsValue.baseline
                text: aafsPill ? aafsParts[3].text : ""
                color: "white"
                font.family: Style.ambiance.specific_statusline_temperature_font_family
                font.pixelSize: 22
            }
            Image {
                anchors.verticalCenter: parent.verticalCenter
                source: "image://ambiance/1305_Snow"
                visible: aafsPill && aafsParts[2].visible
            }
        }
    }'
# The NAC hides its clock while the state is SMALL
COL_RIGHT='    states: State {
        when: aafsSmall && aafsMenu
        PropertyChanges { target: groupTime; visibility: true }
    }'
columns_sum() { { echo "$COL_INSERT$COL_LEFT$COL_RIGHT"; cat "$R/qml/$QL" "$R/qml/$QR"; } 2>/dev/null | sha256sum | cut -d' ' -f1; }

# The mounted files work: keep them for the next start ("armed" last)
arm_columns() {
    b=$(build_id)
    [ -n "$b" ] || return 0
    if [ "$(cat "$COL_STORE/armed" 2>/dev/null)" != "$b" ] || ! cmp -s "$R/qml/$QL" "$COL_STORE/$QL" ||
       ! cmp -s "$R/qml/$QR" "$COL_STORE/$QR" || [ ! -f "$COL_STORE/made" ]; then
        rm -rf "$COL_STORE"
        mkdir -p "$COL_STORE" && cp "$R/qml/$QL" "$R/qml/$QR" "$COL_STORE/" || return
        columns_sum > "$COL_STORE/made"
        sync
        put "$COL_STORE/armed" "$b"
    fi
    rm -f "$COL_STORE/tries"
    install_columns || echo "can't write the side columns' early step to $SYSTEMD" >&2
}

remove_early() {
    remove_columns
    rm -f "$ARMED" "$TRIES" "$ENVF"
    u=$SYSTEMD/${EARLY_UNIT##*/}
    c=$SYSTEMD/$1.d/50-${u##*/}.conf
    [ -e "$u" ] || [ -e "$c" ] || return 0
    mount -o remount,rw / || return 1
    rm -f "$u" "$u.tmp" "$c" "$c.tmp"
    for w in $WANTED_BY; do rm -f "$SYSTEMD/$w.wants/${u##*/}"; rmdir "$SYSTEMD/$w.wants" 2>/dev/null; done
    sync
    mount -o remount,ro / || echo "the root filesystem is still writable until the next start"
    return 0
}

if [ "$1" = --unhook ]; then remove_early "$SVC"; exit $?; fi
# systemd must not be the one to stop a slow early step: the NAC's systemd first makes
# a crash dump, and Android Auto waited 30 s for that. So it has its own limit.
if [ "$1" = --early ]; then
    sh "$0" --early-now > /dev/null 2>&1 &
    p=$!
    ( sleep "$EARLY_MAX"; kill -9 $p ) > /dev/null 2>&1 &
    k=$!
    wait $p || echo "stopped after $EARLY_MAX s" >> "$EARLY_LOG"
    kill $k 2>/dev/null
    exit 0   # everything starts, whatever happened here
fi
EARLY=
[ "$1" = --early-now ] && EARLY=1

if [ -z "$EARLY" ] && [ -d "${LOCK%/*}" ]; then   # a failed redirection would end the script
    exec 9> "$LOCK"
    flock -w 300 9 || echo "waited 300 s for $LOCK, going on"
fi
[ -n "$EARLY" ] || touch "$TURN" 2>/dev/null

restart_all() {
    rm -f "$ENVF"   # from here on the drop-in F says it
    systemctl daemon-reload
    rm -f "$LOG"   # the app (not root) writes it
    systemctl reset-failed "$APP" 2>/dev/null
    systemctl stop "$APP"       # ends a running session properly
    systemctl stop "$SERVICE"   # no new one until the end of this
    systemctl restart "$APP"
    i=0
    while [ $i -lt 15 ] && [ -z "$(app_pid)" ]; do sleep 1; i=$((i + 1)); done
    systemctl restart bluetooth.service
    # The service last: 65-aanav.sh puts libnac-aafs.so (the 720p crop) into its
    # LD_PRELOAD while our drop-in F exists, and restarts it
    rm -f "$CROP_LOG"
    if [ -f "$AANAV" ]; then
        NAC_AA_LOCKED=1 NAC_AA_RESTART=1 sh "$AANAV" > /dev/null 2>&1
    else
        systemctl restart "$SERVICE"
    fi
}

# The full screen out; restart only if AndroidAutoApp may have read any of it
undo() {
    was=""
    { [ -f "$F" ] || mounted || loaded; } && was=1
    rm -f "$F"
    mounted && umount -l "$H"
    rm -rf "$R/home"
    if [ -n "$was" ]; then
        restart_all
    fi
}

# The columns' copies out; restart their process only if one was mounted
columns_off() {
    was=""
    for q in $QL $QR; do
        if column_mounted $q; then
            umount -l "$QD/$q"
            was=1
        fi
    done
    rm -rf "$R/qml" "$R/columns.at"
    rm -f "$COL_STORE/armed" "$COL_STORE/tries" "$COL_STORE/made"
    if [ -n "$was" ]; then
        systemctl reset-failed "$COLUMNS" 2>/dev/null
        systemctl restart "$COLUMNS"
    fi
}

# Restart their process with the mounted files; it must stay up
columns_restart() {
    systemctl reset-failed "$COLUMNS" 2>/dev/null
    systemctl restart "$COLUMNS"
    first=$(columns_pid)
    sleep "$COLUMNS_SETTLE"
    if [ -n "$first" ] && [ "$(columns_pid)" = "$first" ] && systemctl is-active "$COLUMNS" > /dev/null 2>&1; then
        arm_columns
        echo "side columns away while Android Auto is in front"
        return 0
    fi
    columns_off > /dev/null
    echo "side columns left as they are: their process didn't stay up with the copies; undone"
    return 1
}

# Were the files of columns-early.sh in place before the process started?
columns_in_time() {
    p=$(columns_pid)
    [ -n "$p" ] && systemctl is-active "$COLUMNS" > /dev/null 2>&1 || return 1
    s=$(sed 's/.*) //' "$PROC/$p/stat" 2>/dev/null | cut -d' ' -f20)   # its start, 1/100 s
    at=$(cat "$R/columns.at")
    [ -n "$s" ] && [ -n "$at" ] && [ "$at" -lt "$s" ]
}

# Put there by columns-early.sh: from this version of the script, and undamaged?
columns_current() {
    [ ! -e "$R/columns.at" ] || [ "$(cat "$COL_STORE/made" 2>/dev/null)" = "$(columns_sum)" ]
}

# Prints what the columns are like afterwards
columns_on() {
    if column_mounted $QL && column_mounted $QR && grep -q aafsHide "$R/qml/$QL" 2>/dev/null &&
       grep -q aafsHide "$R/qml/$QR" 2>/dev/null && columns_current; then
        if [ -e "$R/columns.at" ]; then   # put there by columns-early.sh
            if ! columns_in_time; then
                rm -f "$R/columns.at"
                columns_restart
                return
            fi
            arm_columns
        fi
        echo "side columns away while Android Auto is in front"
        return 0
    fi
    columns_off > /dev/null   # half of it (one mounted), or old copies: start again
    if [ "$(sha256sum "$QD/$QL" 2>/dev/null | cut -d' ' -f1)" != "$QL_SHA" ] ||
       [ "$(sha256sum "$QD/$QR" 2>/dev/null | cut -d' ' -f1)" != "$QR_SHA" ]; then
        echo "side columns left as they are: not the QML this was made for"
        return 1
    fi
    mkdir -p "$R/qml"
    for q in $QL $QR; do
        own=$COL_RIGHT
        [ $q = $QR ] || own=$COL_LEFT
        { echo "$COL_INSERT"; echo "$own"; } > "$R/qml/insert"
        sed '/^    width: 320$/r '"$R/qml/insert" "$QD/$q" > "$R/qml/$q"
        if [ "$(grep -c 'property bool aafsHide:' "$R/qml/$q")" != 1 ]; then
            rm -rf "$R/qml"
            echo "side columns left as they are: the copy of $q came out wrong"
            return 1
        fi
    done
    for q in $QL $QR; do
        if ! mount --bind "$R/qml/$q" "$QD/$q"; then
            columns_off > /dev/null
            echo "side columns left as they are: mounting $q failed"
            return 1
        fi
    done
    columns_restart
}

FULLSCREEN=$(setting FULLSCREEN); FULLSCREEN=${FULLSCREEN:-0}
DROPIN="[Service]
Environment=LD_PRELOAD=$L"

on=""
off="off: FULLSCREEN=0 in $C"
hmi_sum=$(sha256sum "$HMILIB" 2>/dev/null | cut -d' ' -f1)
FW=$([ -n "$hmi_sum" ] && echo "$HMI_SHAS" | sed -n "s/^$hmi_sum://p")
if [ "$FULLSCREEN" = 1 ]; then
    clash=$([ -f "$CLASH" ] && sh "$CLASH")
    if [ -n "$clash" ]; then
        off="off: $clash"
    elif [ ! -f "$L" ]; then
        off="off: $L missing"
    elif [ -z "$FW" ]; then
        off="off: $HMILIB isn't from a firmware this was made for (42.01.72.32, 42.03.31.32, 42.03.33.42)"
    else
        sum=$(sha256sum "$L" | cut -d' ' -f1)
        if [ -f "$FAILED" ] && [ "$(cat "$FAILED")" = "$sum" ]; then
            off="off: AndroidAutoApp didn't stay up with this build of the library (see $FAILED)"
        else
            on=1
        fi
    fi
fi

# The cfg over /home/root and the drop-in; nothing is restarted here
prepare() {
    if ! mounted; then
        rm -rf "$R/home"
        mkdir -p "$R/home" && cp -a "$H/." "$R/home/"
    fi
    printf '%s\n' "$CFG" > "$R/home/cfg"
    if ! mounted && ! mount --bind "$R/home" "$H"; then
        rm -rf "$R/home"
        return 1
    fi
    mkdir -p "$D" && printf '%s\n' "$DROPIN" > "$F.new" && mv -f "$F.new" "$F"
}

early() {
    [ -n "$on" ] || { echo "$off"; return; }
    # started again later by a restart of the app, or too late: the normal run does it
    [ ! -e "$TURN" ] && [ -z "$(app_pid)" ] || { echo "too late"; return; }
    may_start_early "$(stamp)" || return
    prepare || { echo "mounting the cfg failed"; return; }
    echo "LD_PRELOAD=$L" > "$ENVF"
    echo "full screen in place"
}

# what was seen working: the library and the firmware
stamp() { echo "$sum $hmi_sum $(build_id)"; }

if [ -n "$EARLY" ]; then
    early > "$EARLY_LOG" 2>&1
    exit 0
fi

# Done: the columns follow (away only with the full screen on)
finish() {   # rc, what the full screen is like
    if [ "$1" = 0 ] && [ -n "$on" ]; then arm "$(stamp)"; else rm -f "$ARMED" "$TRIES"; fi
    if [ "$1" = 0 ] && [ -n "$on" ]; then
        cols=$(columns_on)
    else
        columns_off
        cols="side columns as they came"
        if column_mounted $QL || column_mounted $QR; then
            state "error: $2; the side columns' copies are still mounted"
            exit 1
        fi
    fi
    state "$2; $cols"
    exit "$1"
}

if [ -z "$on" ]; then
    undo
    if loaded || mounted; then
        state "error: still on after undoing it"
        exit 1
    fi
    finish 0 "$off"
fi

# In place since --early: the app and the service may still be starting
if [ -e "$ENVF" ]; then
    i=0
    while [ $i -lt 20 ] && ! { patched && crop_loaded; }; do sleep 1; i=$((i + 1)); done
fi
if [ "$(cat "$F" 2>/dev/null)" = "$DROPIN" ] && mounted && [ "$(cat "$R/home/cfg" 2>/dev/null)" = "$CFG" ] &&
   patched && crop_loaded; then
    finish 0 "on: AndroidAutoApp pid $(app_pid) patched (firmware $FW), 1080p cfg mounted, $(crop_state)"
fi

# --- switch it on ---
if ! prepare; then
    on=""
    finish 1 "error: mounting the cfg over $H failed"
fi
restart_all

# AndroidAutoApp must stay up patched, with the same pid
i=0
while [ $i -lt 15 ] && ! patched; do sleep 1; i=$((i + 1)); done
first=$(app_pid)
sleep "$SETTLE"
if [ -n "$first" ] && [ "$(app_pid)" = "$first" ] && systemctl is-active "$APP" > /dev/null 2>&1 && patched; then
    finish 0 "on: AndroidAutoApp pid $first patched (firmware $FW), 1080p cfg mounted, $(crop_state)"
fi

# It didn't: take it all out again, and don't try this build again
why=$(tail -n 1 "$LOG" 2>/dev/null)
echo "$sum" > "$FAILED.new" && mv -f "$FAILED.new" "$FAILED"
undo
on=""
finish 1 "off: AndroidAutoApp didn't stay up patched (${why:-no report from the library}); undone (see $FAILED)"
