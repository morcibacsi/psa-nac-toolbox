#!/bin/sh
# 45-updateunlock.sh: let a stuck NAC install a genuine PSA firmware update that
# its own update check would otherwise refuse. Two independent firmware checks
# block an owner on old software:
#
#   1. The signing certificate has expired relative to the unit's "secure time"
#      (ERG_OVIP_SECURE_DATE_AND_TIME); libsecuUtils.so verifies the signature
#      as of that clock. Fix: set it to the update media's own MediaCreationDate,
#      which is inside the certificate window by construction.
#   2. swl-manager's anti-rollback check compares the media version against an
#      "installed version" it keeps in persistence (app "swl-manager", ldbid
#      0xff, key ERG_OIP_SWL_VERSION_INFO, a 231-byte record with the four
#      version bytes at offsets 5..8 and 9..12). Fix: set that record's version
#      to the update's own version, so it reads as a same-grade (re)install,
#      which every package allows (ALLOW_SAMEGRADES).
#
# The update stays fully authentic: signature, file hashes and CRLs are still
# checked and must pass. See docs/development/SECURE_TIME_UPDATE_FIX.md.
#
# This is a NAC app hook: /Data/mnt-wt/custom/start.sh starts it at boot (when
# the "Update unlock" app is enabled). It polls /media; when a genuine PSA SWL
# update appears it backs up the version record, lowers it and sets the secure
# time, then leaves the official update to the NAC. The original version record
# is restorable from the backup, or rebuilt from /etc/os-release if none exists.
#
#   45-updateunlock.sh              the watch loop (default)
#   45-updateunlock.sh --once       one scan, then exit
#   45-updateunlock.sh --scan      arm for any genuine update under /media, then exit
#   45-updateunlock.sh --arm DIR    arm for the update stick at DIR, then exit
#   45-updateunlock.sh --setver V   set the install-version record to V (e.g. 42.01.72.32)
#   45-updateunlock.sh --restore    restore the version record (backup or os-release)
#   45-updateunlock.sh --status     print the current version record and backup
#   45-updateunlock.sh --selftest   check this script can work here (exit 0 = yes)
#
# Written for the NAC's BusyBox 1.21.1 sh. Must keep LF line endings.

set -u

CUSTOM=${CUSTOM:-/Data/mnt-wt/custom}
BIN=${BIN:-$CUSTOM/bin}
PCLBLOB=${PCLBLOB:-$BIN/nac-pclblob}
SECURETIME=${SECURETIME:-$BIN/nac-securetime}
STATE=${STATE:-$CUSTOM/state/updateunlock}
BACKUP=${BACKUP:-$STATE/swl-version-info.hex}
MEDIA=${MEDIA:-/media}
SECAPP=${SECAPP:-ovip-sys-brw-webbrowser}
INTERVAL=${INTERVAL:-5}
SETTLE=${SETTLE:-3}
HANDLED=${HANDLED:-/tmp/nac-custom/updateunlock.handled}
CONF=${CONF:-$CUSTOM/etc/updateunlock.conf}
PIDFILE=${PIDFILE:-/tmp/nac-updateunlock.pid}
WATCHLOG=${WATCHLOG:-/tmp/nac-custom/updateunlock-watch.log}
export DBUS_SYSTEM_BUS_ADDRESS=${DBUS_SYSTEM_BUS_ADDRESS:-unix:path=/run/dbus/system_bus_socket}

log_msg() { echo "$(date '+%H:%M:%S') updateunlock: $*"; }

# "42.01.72.32" -> "2a014820" (8 hex chars), or empty on a bad version.
dotted_to_verhex() {
    _v=$(printf '%s' "$1" | tr -d '\r' | tr -cd '0-9.')
    _a=$(echo "$_v" | cut -d. -f1); _b=$(echo "$_v" | cut -d. -f2)
    _c=$(echo "$_v" | cut -d. -f3); _d=$(echo "$_v" | cut -d. -f4)
    for _x in "$_a" "$_b" "$_c" "$_d"; do
        case $_x in ''|*[!0-9]*) return 1 ;; esac
        [ "$_x" -ge 0 ] 2>/dev/null && [ "$_x" -le 255 ] 2>/dev/null || return 1
    done
    printf '%02x%02x%02x%02x' "$_a" "$_b" "$_c" "$_d"
}

# current 231-byte record as hex, or empty.
record_read() {
    [ -x "$PCLBLOB" ] || return 1
    "$PCLBLOB" -r 2>/dev/null | grep '^PCLBLOB_HEX=' | head -n1 | cut -d= -f2
}

record_write() {
    [ -x "$PCLBLOB" ] || return 1
    "$PCLBLOB" -w "$1" 2>/dev/null | grep -q '^PCLBLOB_WROTE=231'
}

record_backup() {
    mkdir -p "$STATE"
    if [ -s "$BACKUP" ]; then
        log_msg "version backup already present ($BACKUP)"
        return 0
    fi
    _h=$(record_read)
    if [ "${#_h}" = 462 ]; then
        printf '%s\n' "$_h" > "$BACKUP"
        log_msg "backed up original version record to $BACKUP"
        return 0
    fi
    log_msg "could not read a 231-byte version record to back up (got ${#_h}/462 hex)"
    return 1
}

# splice VERHEX (8 hex) into bytes 5..8 and 9..12 of the live record and write it.
record_set_version() {
    _ver=$1
    _cur=$(record_read)
    if [ "${#_cur}" != 462 ]; then
        log_msg "version record is ${#_cur}/462 hex, refusing to patch"
        return 1
    fi
    _head=$(printf '%s' "$_cur" | cut -c1-10)
    _tail=$(printf '%s' "$_cur" | cut -c27-)
    _new="${_head}${_ver}${_ver}${_tail}"
    if [ "${#_new}" != 462 ]; then
        log_msg "spliced record is ${#_new}/462 hex, refusing to write"
        return 1
    fi
    record_write "$_new"
}

osrelease_verhex() {
    _ver=$(grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' /etc/os-release 2>/dev/null | head -n1)
    [ -n "$_ver" ] || return 1
    dotted_to_verhex "$_ver"
}

record_restore() {
    if [ -s "$BACKUP" ]; then
        _h=$(tr -d '\r\n' < "$BACKUP")
        if [ "${#_h}" = 462 ] && record_write "$_h"; then
            log_msg "restored version record from backup"
            return 0
        fi
        log_msg "backup present but restore failed"
        return 1
    fi
    log_msg "no backup; rebuilding version record from /etc/os-release"
    _ver=$(osrelease_verhex) || { log_msg "no version in /etc/os-release"; return 1; }
    _cur=$(record_read)
    if [ "${#_cur}" = 462 ]; then
        _head=$(printf '%s' "$_cur" | cut -c1-10); _tail=$(printf '%s' "$_cur" | cut -c27-)
        _new="${_head}${_ver}${_ver}${_tail}"
    else
        _zeros=$(printf '%0436d' 0)
        _new="0100000000${_ver}${_ver}"
        _new="${_new}$(printf '%s' "$_zeros" | cut -c1-$((462 - ${#_new})))"
    fi
    if [ "${#_new}" = 462 ] && record_write "$_new"; then
        log_msg "rebuilt version record from os-release ($_ver)"
        return 0
    fi
    log_msg "os-release rebuild failed"
    return 1
}

find_update_ini() {
    for p in "$MEDIA"/*/MediaHeader/MediaVersion.ini "$MEDIA"/*/*/MediaHeader/MediaVersion.ini; do
        [ -f "$p" ] && { echo "$p"; return 0; }
    done
    return 1
}

target_verhex() {
    _root=$1
    for p in "$_root"/Firmware/FirmwareList.ini "$_root"/*/Firmware/FirmwareList.ini; do
        [ -f "$p" ] || continue
        _ver=$(tr -d '\r' < "$p" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -n1)
        [ -n "$_ver" ] && { dotted_to_verhex "$_ver" && return 0; }
    done
    return 1
}

arm() {
    _ini=$1
    _root=$(dirname "$(dirname "$_ini")")
    log_msg "genuine update header: $_ini"

    _mcd=$(tr -d '\r' < "$_ini" | grep -oE 'MediaCreationDate=[0-9]{14}' | head -n1 | cut -d= -f2)
    if [ -z "$_mcd" ]; then
        log_msg "no 14-digit MediaCreationDate; not arming"
        return 1
    fi

    record_backup || return 1

    if [ -x "$SECURETIME" ]; then
        systemctl stop ovip-core-ssw-security-sdat.service 2>/dev/null || true
        if "$SECURETIME" -a "$SECAPP" -d "$_mcd" >/dev/null 2>&1; then
            log_msg "secure time set to $_mcd"
        else
            log_msg "WARNING: could not set secure time"
        fi
    fi

    _ver=$(target_verhex "$_root")
    if [ -z "$_ver" ]; then
        _ver=00000000
        log_msg "update version unknown; lowering installed version to 0.0.0.0"
    else
        log_msg "setting installed version to the update's version ($_ver)"
    fi
    if record_set_version "$_ver"; then
        log_msg "armed: insert complete, start the official update now"
    else
        log_msg "WARNING: could not set the version record"
    fi
}

scan_once() {
    _ini=$(find_update_ini) || return 1
    _sig=$(printf '%s' "$_ini" | tr -c 'A-Za-z0-9' '_')
    if [ -f "$HANDLED.$_sig" ]; then
        return 0
    fi
    sleep "$SETTLE"
    [ -f "$_ini" ] || return 1
    mkdir -p "$(dirname "$HANDLED")"
    arm "$_ini"
    : > "$HANDLED.$_sig"
}

# --- on/off switch (ENABLED in the conf) and the background watcher ----------

# ENABLED without sourcing the file (a broken file must not start us).
read_enabled() {
    sed -n 's/^[[:space:]]*ENABLED[[:space:]]*=[[:space:]]*\([01]\).*/\1/p' "$CONF" 2>/dev/null | tail -n 1
}

watcher_pid() {
    _p=$(cat "$PIDFILE" 2>/dev/null)
    [ -n "$_p" ] && grep -q updateunlock /proc/$_p/cmdline 2>/dev/null && echo "$_p"
}

# Start or stop the --watch loop to match the switch. Run at boot and after each
# settings change (apply=restart in share/updateunlock/settings); must not block.
manage() {
    _en=$(read_enabled)
    _run=$(watcher_pid)
    if [ "${_en:-0}" != 1 ]; then
        if [ -n "$_run" ]; then kill "$_run" 2>/dev/null; log_msg "switched off: stopped watcher $_run"
        else log_msg "switched off"; fi
        return 0
    fi
    [ -x "$PCLBLOB" ] || { log_msg "nac-pclblob missing at $PCLBLOB"; return 1; }
    if [ -n "$_run" ]; then log_msg "already watching ($_run)"; return 0; fi
    mkdir -p "$(dirname "$WATCHLOG")" "$(dirname "$PIDFILE")"
    sh "$0" --watch >> "$WATCHLOG" 2>&1 < /dev/null &
    echo $! > "$PIDFILE"
    log_msg "watching started ($!)"
}

case "${1:-}" in
--selftest)
    [ -x "$PCLBLOB" ] && [ -x "$SECURETIME" ] || { echo "tools missing"; exit 1; }
    exit 0 ;;
--status)
    _h=$(record_read); log_msg "version record (${#_h}/462 hex): $_h"
    [ -s "$BACKUP" ] && log_msg "backup: $(cat "$BACKUP")" || log_msg "no backup file"
    exit 0 ;;
--setver)
    [ $# -ge 2 ] || { echo "usage: --setver V.V.V.V" >&2; exit 2; }
    _vh=$(dotted_to_verhex "$2") || { echo "bad version (want N.N.N.N, each 0-255)" >&2; exit 2; }
    record_backup || exit 1
    if record_set_version "$_vh"; then log_msg "set install version to $2 ($_vh)"
    else echo "failed to set the version record" >&2; exit 1; fi ;;
--restore)
    record_restore ;;
--arm)
    [ $# -ge 2 ] || { echo "usage: --arm DIR" >&2; exit 2; }
    _ini=""
    for p in "$2"/MediaHeader/MediaVersion.ini "$2"/*/MediaHeader/MediaVersion.ini; do
        [ -f "$p" ] && { _ini=$p; break; }
    done
    [ -n "$_ini" ] || { echo "no MediaVersion.ini under $2" >&2; exit 1; }
    arm "$_ini" ;;
--scan)
    _ini=$(find_update_ini) || { echo "no genuine PSA update found under $MEDIA" >&2; exit 1; }
    arm "$_ini" ;;
--once)
    scan_once ;;
--watch)
    log_msg "watching $MEDIA for genuine PSA updates (every ${INTERVAL}s)"
    while :; do
        scan_once || true
        sleep "$INTERVAL"
    done ;;
*)
    manage ;;
esac
