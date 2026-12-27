#!/bin/sh
# Android Auto turn-by-turn: started at every boot by /Data/mnt-wt/custom/start.sh,
# and run again by nac-uart-manager after a change (Tasks > Android Auto
# turn-by-turn). Loads libnac-aanav.so into the NAC's Android Auto service, so
# the phone sends its turns and distances (nac-appserver: GET navigation.json).
# See docs/research/ANDROID_AUTO.md.
#
# Settings: /Data/mnt-wt/custom/etc/aanav.conf (ENABLED=0 leaves the service
# alone; START=1 also asks the phone to start the feed; TURN_IMAGE=1, the
# default, makes the hook ask the phone for its turn pictures too; LANES=1,
# an experiment, makes it report Android Auto 1.6, so the phone sends lanes).
# LOG=1 makes the hook and nac-appserver log the directions; they read it from
# the file themselves, so changing it restarts nothing.
# Wireless Android Auto (etc/aawifi.conf, WIRELESS=1) adds libnac-aawifi.so to
# the same LD_PRELOAD, with AAWIFI_PORT; the rest of it is 66-aawifi.sh.
# Android Auto full screen adds libnac-aafs.so (its 720p crop) while it is on,
# i.e. while 64-aafs.sh's drop-in for AndroidAutoApp (AAFS_DROPIN) exists;
# 64-aafs.sh runs this script with NAC_AA_LOCKED=1 (it holds LOCK already)
# and NAC_AA_RESTART=1 (restart the service even if the drop-in stays).
#
# How: a systemd drop-in in /run (tmpfs, so nothing on the root filesystem
# changes and nothing is left after a reboot) sets LD_PRELOAD, and the
# service is restarted once to apply it. Nothing is restarted when the
# service already runs the way the settings ask.
#
# While a feature of NAC UNCHAINED loads its own libraries into the service
# (CLASH says so), none of ours goes in: only one LD_PRELOAD counts, theirs.
#
# The service never restarts alone under a running AndroidAutoApp (restart_unit):
# - The app opens the service's pipe for the car's data (night mode, speed, GPS)
#   once. The new service makes a new pipe, but the app keeps writing to the deleted
#   one: Android Auto stayed in day mode until the next start of the NAC (2026-12-27).
# - An app that is connecting meanwhile stays "connecting" for good and ignores
#   every phone and dongle (2026-12-25).
# So the app is stopped first and started again before the service (and Bluetooth,
# stuck otherwise: AA_WIRELESS.md). See "The sensor pipe" in ANDROID_AUTO.md.
# At boot 64-aafs.sh goes first when the full screen is on (AAFS_TURN): it runs
# this script, so the service is restarted once, not twice.
#
# If the service doesn't stay up with the hook, the drop-in is removed, the
# service restarted without it, and that build of the library is remembered
# in FAILED: it isn't tried again (at the next boot either) until the settings
# or the library change. Status for the manager: STATE.
#
# Early: nac-aanav.service runs "65-aanav.sh --early" before the service first
# starts. It sets the same LD_PRELOAD without a restart, and only what a normal
# run saw working (ARMED). The normal run then finds the service as asked.
# "65-aanav.sh --unhook" deletes that step.
#
# Installed by nac-uart-manager from
# nac/apps/aanav/start.d/65-aanav.sh; the
# library's source is nac/apps/aanav/src/. Must keep LF line endings.

L=/Data/mnt-wt/custom/bin/libnac-aanav.so
C=/Data/mnt-wt/custom/etc/aanav.conf
AW=/Data/mnt-wt/custom/bin/libnac-aawifi.so
AWC=/Data/mnt-wt/custom/etc/aawifi.conf
AF=/Data/mnt-wt/custom/bin/libnac-aafs.so
AAFS_DROPIN=/run/systemd/system/ovip-sys-connsrv-androidauto.service.d/50-aafs.conf
FAILED=/Data/mnt-wt/custom/etc/aanav.failed
CLASH=/Data/mnt-wt/custom/share/aanav/clash
UNIT=oip-pi-androidauto.service
APP=ovip-sys-connsrv-androidauto.service
AAFS_START=/Data/mnt-wt/custom/start.d/64-aafs.sh
AAFS_CONF=/Data/mnt-wt/custom/etc/aafs.conf
AAFS_TURN=/run/nac-aafs.turn   # 64-aafs.sh has had LOCK since the boot
D=/run/systemd/system/oip-pi-androidauto.service.d
F=$D/50-aanav.conf
STATE=/tmp/nac-aanav.state
PROC=/proc
SETTLE=20   # seconds the service must stay up with the hook
LOCK=/run/nac-aa.lock   # shared with 64-aafs.sh and 66-aawifi.sh: they restart the same services
RAN=/run/nac-aanav.ran   # a normal run since the boot

# the early step (--early): see "before the first start"
ARMED=/Data/mnt-wt/custom/var/aanav.armed
TRIES=/Data/mnt-wt/custom/var/aanav.tries
ENVF=/run/nac-aanav.env   # the environment --early gives the service
EARLY_UNIT=/Data/mnt-wt/custom/share/aanav/nac-aanav.service
EARLY_CONF="[Service]
EnvironmentFile=-$ENVF"
WANTED_BY="oip-cpi-mandatory.target"   # in every start; it doesn't wait for the step
SVC=$UNIT
SYSTEMD=/etc/systemd/system
OSRELEASE=/etc/os-release
EARLY_LOG=/run/nac-aanav.early.log
EARLY_MAX=12   # seconds
MAX_TRIES=3

state() { echo "$*" > "$STATE"; echo "$*"; }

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

remove_early() {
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
[ -n "$EARLY" ] || touch "$RAN" 2>/dev/null

if [ -z "$EARLY" ] && [ "$NAC_AA_LOCKED" != 1 ] && [ -f "$AAFS_START" ] &&
   grep -q '^[[:space:]]*FULLSCREEN[[:space:]]*=[[:space:]]*1' "$AAFS_CONF" 2>/dev/null; then
  i=0
  while [ $i -lt 10 ] && [ ! -e "$AAFS_TURN" ]; do sleep 1; i=$((i + 1)); done
fi
if [ -z "$EARLY" ] && [ "$NAC_AA_LOCKED" != 1 ] && [ -d "${LOCK%/*}" ]; then   # a failed redirection would end the script
    exec 9> "$LOCK"
    flock -w 300 9 || echo "waited 300 s for $LOCK, going on"
fi

# KEY=0|1 without sourcing the file (a broken file must not stop us); the last one wins
setting() { sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*\([01]\).*/\1/p" "${2:-$C}" 2>/dev/null | tail -n 1; }
number() { sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*\([0-9][0-9]*\).*/\1/p" "$2" 2>/dev/null | tail -n 1; }

pid_of_service() { pidof conn_AndroidAutoProjection.out | cut -d' ' -f1; }

# Does the running app depend on this service? Not when 64-aafs.sh has just stopped the
# service and started a new app: that one has no pipe yet, so it needs no other restart.
app_uses_service() {
  a=$(pidof AndroidAutoApp | cut -d' ' -f1)
  [ -n "$a" ] || return 1
  [ -n "$(pid_of_service)" ] || ls -l "$PROC/$a/fd" 2>/dev/null | grep -q AndroidAutoPipe
}

restart_unit() {
  systemctl daemon-reload
  systemctl reset-failed "$UNIT" 2>/dev/null
  if app_uses_service; then
    systemctl stop "$APP"   # ends a session properly
    systemctl stop "$UNIT"
    systemctl reset-failed "$APP" 2>/dev/null
    systemctl restart "$APP"
    i=0
    while [ $i -lt 15 ] && [ -z "$(pidof AndroidAutoApp)" ]; do sleep 1; i=$((i + 1)); done
    systemctl restart bluetooth.service
  fi
  systemctl restart "$UNIT"
}

# every library of $libs (separated by spaces) mapped (empty $libs: none of ours mapped)
hooked() {
  p=$(pid_of_service)
  [ -n "$p" ] || return 1
  if [ -z "$libs" ]; then
    grep -qE "libnac-aanav|libnac-aawifi|libnac-aafs" "$PROC/$p/maps" 2>/dev/null
    return $?
  fi
  for l in $libs; do
    grep -q "${l##*/}" "$PROC/$p/maps" 2>/dev/null || return 1
  done
  return 0
}

ENABLED=$(setting ENABLED); ENABLED=${ENABLED:-0}   # off by default, as every app's switch
START=$(setting START); START=${START:-0}
TURN_IMAGE=$(setting TURN_IMAGE); TURN_IMAGE=${TURN_IMAGE:-1}
LANES=$(setting LANES); LANES=${LANES:-0}   # experiment: protocol 1.6

WIRELESS=$(setting WIRELESS "$AWC"); WIRELESS=${WIRELESS:-0}
AW_PORT=$(number PORT "$AWC"); AW_PORT=${AW_PORT:-5288}

want=""
libs=""
off="off: ENABLED=0 in $C"
if [ "$ENABLED" = 1 ]; then
  if [ ! -f "$L" ]; then
    off="off: $L missing"
  else
    libs=$L
  fi
fi
if [ "$WIRELESS" = 1 ] && [ -f "$AW" ]; then
  libs="$libs${libs:+ }$AW"   # a list with spaces; LD_PRELOAD gets it with ':'
fi
if [ -f "$AAFS_DROPIN" ] && [ -f "$AF" ]; then
  libs="$libs${libs:+ }$AF"
fi
if [ -n "$libs" ] && [ -f "$CLASH" ]; then
  clash=$(sh "$CLASH")
  [ -n "$clash" ] && { off="off: $clash"; libs=""; }
fi
if [ -n "$libs" ]; then
  sum=$(for l in $libs; do sha256sum "$l" | cut -d' ' -f1; done | tr '\n' ' ')
  if [ -f "$FAILED" ] && [ "$(cat "$FAILED")" = "$sum" ]; then
    off="off: the Android Auto service didn't stay up with this build of the hook (see $FAILED)"
    libs=""
  else
    want="[Service]
Environment=LD_PRELOAD=$(echo $libs | tr ' ' ':')"
    if [ "$ENABLED" = 1 ] && [ -f "$L" ]; then
      [ "$START" = 1 ] && want="$want
Environment=NAC_AANAV_START=1"
      [ "$TURN_IMAGE" = 1 ] && want="$want
Environment=NAC_AANAV_IMAGE=1"
      [ "$LANES" = 1 ] && want="$want
Environment=NAC_AANAV_LANES=1"
    fi
    case "$libs" in *libnac-aawifi*) want="$want
Environment=AAWIFI_PORT=$AW_PORT" ;; esac
  fi
fi

# what was seen working: the libraries, the firmware and the settings
stamp() { printf '%s\n%s\n' "$sum$(build_id)" "$want"; }

early() {
  [ -n "$want" ] || { echo "$off"; return; }
  # started again later by a restart of the service, or too late: the normal run does it
  [ ! -e "$RAN" ] && [ -z "$(pid_of_service)" ] || { echo "too late"; return; }
  may_start_early "$(stamp)" || return
  mkdir -p "$D" && printf '%s\n' "$want" > "$F.new" && mv -f "$F.new" "$F" &&
    printf '%s\n' "$want" | sed -n 's/^Environment=//p' > "$ENVF" && echo "hook in place"
}

if [ -n "$EARLY" ]; then
  early > "$EARLY_LOG" 2>&1
  exit 0
fi
[ -n "$want" ] || rm -f "$ARMED" "$TRIES"

# In place since --early: the service may still be starting
if [ -e "$ENVF" ]; then
  i=0
  while [ $i -lt 20 ] && ! hooked; do sleep 1; i=$((i + 1)); done
fi

have=$(cat "$F" 2>/dev/null)
if [ "$want" = "$have" ] && [ "$NAC_AA_RESTART" != 1 ]; then
  if [ -n "$want" ] && hooked; then
    arm "$(stamp)"
    state "on: hooked into pid $(pid_of_service)"
    exit 0
  fi
  if [ -z "$want" ] && ! hooked; then
    state "$off"
    exit 0
  fi
fi

# Change the drop-in and restart the service to apply it
rm -f "$ENVF"   # from here on the drop-in says it
if [ -n "$want" ]; then
  mkdir -p "$D" && printf '%s\n' "$want" > "$F.new" && mv -f "$F.new" "$F"
else
  rm -f "$F"
fi
restart_unit

if [ -z "$want" ]; then
  if hooked; then
    state "error: the Android Auto service still has the hook after a restart"
    exit 1
  fi
  state "$off"
  exit 0
fi

# The hook is in: the service must stay up with it, with the same pid
sleep 3
first=$(pid_of_service)
sleep "$SETTLE"
if [ -n "$first" ] && [ "$(pid_of_service)" = "$first" ] && systemctl is-active "$UNIT" >/dev/null 2>&1 &&
   hooked; then
  arm "$(stamp)"
  state "on: hooked into pid $first"
  exit 0
fi

# It didn't: take the hook out again, and don't try this build again
echo "$sum" > "$FAILED.new" && mv -f "$FAILED.new" "$FAILED"
rm -f "$F" "$ARMED" "$TRIES"
restart_unit
state "off: the Android Auto service didn't stay up with the hook; removed again (see $FAILED)"
exit 1
