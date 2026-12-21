#!/bin/sh
# swl-time-fix.sh: let an old NAC install a genuine PSA firmware update whose
# signing certificate has expired relative to the unit's "secure time".
#
# The update is still authentic: its signature, file hashes and CRLs are all
# still checked and must pass. The only thing that fails on an old unit is the
# certificate's validity window, because libsecuUtils.so verifies the signature
# AS OF the secure time stored in ERG_OVIP_SECURE_DATE_AND_TIME. This script
# sets that clock to the update media's own creation time, which is inside the
# certificate's window by construction (PSA signed it then), so no date needs to
# be looked up per package. See docs/development/SECURE_TIME_UPDATE_FIX.md.
#
#   swl-time-fix.sh [-y] [MEDIA_DIR]
#     MEDIA_DIR   the mounted update stick (default: search /media/* )
#     -y          also stop SecureDateAndTime so it can't overwrite the value
#
# Run it on the NAC right before starting the official update. Written for the
# NAC's BusyBox sh; keep LF line endings.

set -u

CUSTOM=${CUSTOM:-/Data/mnt-wt/custom}
SECURETIME=${SECURETIME:-$CUSTOM/bin/nac-securetime}
APP=${APP:-ovip-sys-brw-webbrowser}
export DBUS_SYSTEM_BUS_ADDRESS=${DBUS_SYSTEM_BUS_ADDRESS:-unix:path=/run/dbus/system_bus_socket}

STOP_SVC=0
MEDIA=""
for arg in "$@"; do
    case $arg in
    -y) STOP_SVC=1 ;;
    -*) echo "usage: swl-time-fix.sh [-y] [MEDIA_DIR]" >&2; exit 2 ;;
    *)  MEDIA=$arg ;;
    esac
done

die() { echo "swl-time-fix: $*" >&2; exit 1; }

[ -x "$SECURETIME" ] || die "nac-securetime not found at $SECURETIME"

# Find the update's MediaVersion.ini.
find_ini() {
    if [ -n "$MEDIA" ]; then
        for p in "$MEDIA/MediaHeader/MediaVersion.ini" "$MEDIA/MediaVersion.ini"; do
            [ -f "$p" ] && { echo "$p"; return 0; }
        done
        # a stick with the SWL tree one level down
        for p in "$MEDIA"/*/MediaHeader/MediaVersion.ini; do
            [ -f "$p" ] && { echo "$p"; return 0; }
        done
        return 1
    fi
    for p in /media/*/MediaHeader/MediaVersion.ini /media/*/*/MediaHeader/MediaVersion.ini; do
        [ -f "$p" ] && { echo "$p"; return 0; }
    done
    return 1
}

INI=$(find_ini) || die "no MediaHeader/MediaVersion.ini found (give the stick path)"
echo "swl-time-fix: update header $INI"

# MediaCreationDate=YYYYMMDDHHMMSS (14 digits), CR-safe.
MCD=$(tr -d '\r' < "$INI" | sed -n 's/^MediaCreationDate=\([0-9]\{14\}\).*/\1/p' | head -n 1)
[ -n "$MCD" ] || die "no 14-digit MediaCreationDate in $INI"
echo "swl-time-fix: MediaCreationDate $MCD"

echo "swl-time-fix: secure time before:"
"$SECURETIME" -a "$APP" -g || die "could not read the current secure time (try another -a app)"

if [ "$STOP_SVC" = 1 ]; then
    echo "swl-time-fix: stopping SecureDateAndTime"
    systemctl stop ovip-core-ssw-security-sdat.service 2>/dev/null \
        || systemctl stop SecureDateAndTime 2>/dev/null \
        || echo "swl-time-fix: could not stop the service (name differs?); continuing"
fi

echo "swl-time-fix: setting secure time to the update's creation date"
"$SECURETIME" -a "$APP" -d "$MCD" || die "failed to set secure time"

echo "swl-time-fix: secure time after:"
"$SECURETIME" -a "$APP" -g
echo "swl-time-fix: done. Start the official update now (before any time re-sync)."
