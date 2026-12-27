#!/bin/sh
# set-url-psa.sh: set the browser start page (coding value URL_PSA) on the NAC
# itself, with no telecoding device, through the NAC's own coding service.
#
# Bare pclKeyWriteData on URL_PSA is refused (UPDATE_NOT_ALLOWED): the secured
# persistence policy rejects per-key writes to it from everyone. The coding
# service (DiagSvcPlfCoding) writes the whole datagroup and flushes the secured
# container, the one path the policy allows, so nac-diagsvc drives that:
#   DiagsvcFunction((v){ ay }), ay = [FctId u32 BE][block u16 BE][payload]
# URL_PSA lives in the Calibration_Fct_INTERNET datagroup (block 0x110, 300
# bytes = three 100-byte space-padded ASCII URLs: ACCUEIL@0, PSA@100, PROXI@200).
# To change only URL_PSA we read the current three via nac-pclblob, rebuild the
# datagroup with URL_PSA replaced, and write it back. See
# TELECODE_DLT_CAPTURE_BRIEF.md and the route-a-plfcoding notes.
#
# Device-driven: the block id, datagroup size and field offsets come from the
# NAC's own /etc/SysCfg coding XML at run time, and the layout is gated against
# what this tool expects before anything is written.
#
#   set-url-psa.sh -r                 read and print the current three URLs
#   set-url-psa.sh <url>              discover, read, and DRY-RUN (print the ay)
#   set-url-psa.sh -y <url>           guarded write: back up, no-op write-back +
#                                     read-back verify, then the real change
#
# Bench use only. Written for the NAC's BusyBox sh; keep LF line endings.

set -u

CUSTOM=${CUSTOM:-/Data/mnt-wt/custom}
DIAGSVC=${DIAGSVC:-$CUSTOM/bin/nac-diagsvc}
PCLBLOB=${PCLBLOB:-$CUSTOM/bin/nac-pclblob}
URLPSA=${URLPSA:-$CUSTOM/bin/nac-urlpsa}
APP=${APP:-ovip-sys-brw-webbrowser}
SYSCFG=${SYSCFG:-/etc/SysCfg}
CST=${CST:-$SYSCFG/CodingCstCodingFile.xml}
MAP=${MAP:-$SYSCFG/SysCfgMapCodingFile.xml}
DG=${DG:-Calibration_Fct_INTERNET}
LDBID_DEC=${LDBID:-0}
FCTID=${FCTID:-3}
BACKUP_DIR=${BACKUP_DIR:-$CUSTOM}
export DBUS_SYSTEM_BUS_ADDRESS=${DBUS_SYSTEM_BUS_ADDRESS:-unix:path=/run/dbus/system_bus_socket}

die() { echo "set-url-psa: $*" >&2; exit 1; }

COMMIT=0
READONLY=0
URL=""
while [ $# -gt 0 ]; do
    case $1 in
    -y|--commit) COMMIT=1 ;;
    -r|--read)   READONLY=1 ;;
    -h|--help)   echo "usage: set-url-psa.sh [-r] [-y] <new-url>" >&2; exit 0 ;;
    -*)          die "unknown option $1 (see -h)" ;;
    *)           URL=$1 ;;
    esac
    shift
done

[ -x "$PCLBLOB" ] || die "nac-pclblob not found at $PCLBLOB (set PCLBLOB=)"
[ -f "$CST" ] || die "coding file not found: $CST (set CST=)"

# --- hex helpers --------------------------------------------------------------
hx() { [ -n "${1:-}" ] || die "empty hex value from discovery"; printf '%d' "$((0x$1))"; }

# field_tag FUNCTION TAG : the digits of <TAG>NNNh</TAG> inside the given
# coding Function, read from the CST (device-driven).
field_tag() {
    fn="name=\"$1\""
    awk -v fn="$fn" -v tag="$2" '
        index($0, fn) { f = 1 }
        f && index($0, "<" tag ">") {
            if (match($0, /[0-9A-Fa-f]+h/)) { print substr($0, RSTART, RLENGTH - 1); exit }
        }
    ' "$CST"
}

read_field() {   # KEY -> prints its current value as hex, or fails
    o=$("$PCLBLOB" -r -l "$LDBID_DEC" -k "$1" -n "$FIELD_BYTES" -a "$APP" 2>&1) || { echo "$o" >&2; return 1; }
    l=$(echo "$o" | sed -n 's/^PCLBLOB_LEN=//p')
    h=$(echo "$o" | sed -n 's/^PCLBLOB_HEX=//p')
    [ "$l" = "$FIELD_BYTES" ] || { echo "$o" >&2; return 1; }
    printf '%s' "$h"
}

build_psa() {    # URL -> 2*FIELD_BYTES hex chars, space (0x20) padded
    u=$1
    ulen=${#u}
    [ "$ulen" -le "$FIELD_BYTES" ] || die "URL is $ulen bytes, more than the $FIELD_BYTES-byte field"
    uh=$(printf '%s' "$u" | od -An -tx1 | tr -dc '0-9a-f')
    pad=$((FIELD_BYTES - ulen))
    ph=""
    i=0
    while [ "$i" -lt "$pad" ]; do ph="${ph}20"; i=$((i + 1)); done
    printf '%s%s' "$uh" "$ph"
}

# --- device-driven discovery --------------------------------------------------
PAT="name=\"$DG\""
BLOCK_HEX=${BLOCK_HEX:-$(awk -v p="$PAT" 'index($0, p) { print prev } { prev = $0 }' "$CST" | sed -n 's/.*address="\([0-9A-Fa-f]*\)h".*/\1/p' | head -n1)}
DGSIZE_HEX=${DGSIZE_HEX:-$(awk -v p="$PAT" 'index($0, p) { print }' "$CST" | sed -n 's/.*units="\([0-9A-Fa-f]*\)h".*/\1/p' | head -n1)}

[ -n "$BLOCK_HEX" ] || die "could not find datagroup $DG address in $CST"
[ -n "$DGSIZE_HEX" ] || die "could not find datagroup $DG size in $CST"
BLOCK_DEC=$(hx "$BLOCK_HEX")
DGSIZE_DEC=$(hx "$DGSIZE_HEX")
A_START=$(hx "$(field_tag URL_ACCUEIL Start)")
P_START=$(hx "$(field_tag URL_PSA Start)")
X_START=$(hx "$(field_tag URL_PROXI Start)")
P_SIZE=$(hx "$(field_tag URL_PSA Size)")
FIELD_BYTES=$P_SIZE

# gate the layout: refuse to write if the device does not match expectations
[ "$DGSIZE_DEC" -eq 300 ] || die "datagroup $DG is $DGSIZE_DEC bytes, expected 300 -- unknown layout, aborting"
[ "$FIELD_BYTES" -eq 100 ] || die "URL_PSA field is $FIELD_BYTES bytes, expected 100 -- aborting"
[ "$A_START" -eq 0 ] && [ "$P_START" -eq 100 ] && [ "$X_START" -eq 200 ] \
    || die "URL offsets $A_START/$P_START/$X_START not 0/100/200 -- aborting"

echo "set-url-psa: $DG block 0x$BLOCK_HEX, $DGSIZE_DEC bytes; URL_ACCUEIL@$A_START URL_PSA@$P_START URL_PROXI@$X_START, $FIELD_BYTES each"

# --- read the current datagroup ----------------------------------------------
ACC=$(read_field ERG_OVIP_URL_ACCUEIL) || die "read ERG_OVIP_URL_ACCUEIL failed (DBUS set? right -a app?)"
PSA_OLD=$(read_field ERG_OVIP_URL_PSA) || die "read ERG_OVIP_URL_PSA failed"
PROXI=$(read_field ERG_OVIP_URL_PROXI) || die "read ERG_OVIP_URL_PROXI failed"
ORIG_BLOCK="$ACC$PSA_OLD$PROXI"
[ "${#ORIG_BLOCK}" -eq "$((DGSIZE_DEC * 2))" ] || die "assembled block is ${#ORIG_BLOCK} hex chars, expected $((DGSIZE_DEC * 2))"

if [ -x "$URLPSA" ]; then
    echo "set-url-psa: current start page:"
    "$URLPSA" -a "$APP" 2>/dev/null || true
fi

if [ "$READONLY" = 1 ]; then
    echo "set-url-psa: ERG_OVIP_URL_ACCUEIL=$ACC"
    echo "set-url-psa: ERG_OVIP_URL_PSA=$PSA_OLD"
    echo "set-url-psa: ERG_OVIP_URL_PROXI=$PROXI"
    exit 0
fi

[ -n "$URL" ] || die "no URL given (usage: set-url-psa.sh [-r] [-y] <url>)"
[ -x "$DIAGSVC" ] || die "nac-diagsvc not found at $DIAGSVC (set DIAGSVC=)"

# --- assemble the new datagroup ----------------------------------------------
NEW_PSA=$(build_psa "$URL")
[ "${#NEW_PSA}" -eq "$((FIELD_BYTES * 2))" ] || die "internal: new URL_PSA field is ${#NEW_PSA} hex chars"
NEW_BLOCK="$ACC$NEW_PSA$PROXI"

echo "set-url-psa: new URL (${#URL} bytes): $URL"
echo "set-url-psa: dry-run request:"
"$DIAGSVC" --block "0x$BLOCK_HEX" --fctid "$FCTID" --dry-run --data-hex "$NEW_BLOCK" || die "dry-run failed"

if [ "$COMMIT" != 1 ]; then
    echo "set-url-psa: dry-run only. Re-run with -y to write (bench only; a backup is taken first)."
    exit 0
fi

# --- guarded write ------------------------------------------------------------
TS=$(date +%Y%m%d-%H%M%S 2>/dev/null || echo manual)
BK="$BACKUP_DIR/url-psa-backup-$TS.txt"
if {
    echo "ERG_OVIP_URL_ACCUEIL=$ACC"
    echo "ERG_OVIP_URL_PSA=$PSA_OLD"
    echo "ERG_OVIP_URL_PROXI=$PROXI"
} > "$BK" 2>/dev/null; then
    echo "set-url-psa: backup of the current datagroup written to $BK"
else
    die "could not write backup to $BK -- refusing to change anything (set BACKUP_DIR=)"
fi

echo "set-url-psa: no-op write-back (unchanged datagroup) to prove the write path is safe..."
"$DIAGSVC" --block "0x$BLOCK_HEX" --fctid "$FCTID" --data-hex "$ORIG_BLOCK" || die "no-op write-back failed; nothing was changed"
V_ACC=$(read_field ERG_OVIP_URL_ACCUEIL) && V_PSA=$(read_field ERG_OVIP_URL_PSA) && V_PROXI=$(read_field ERG_OVIP_URL_PROXI) \
    || die "read-back after the no-op failed"
[ "$V_ACC$V_PSA$V_PROXI" = "$ORIG_BLOCK" ] || die "the no-op write-back CHANGED the datagroup -- aborting; restore from $BK"
echo "set-url-psa: no-op verified, datagroup unchanged."

echo "set-url-psa: writing the new URL_PSA..."
"$DIAGSVC" --block "0x$BLOCK_HEX" --fctid "$FCTID" --data-hex "$NEW_BLOCK" || die "the write failed; read back and compare against $BK"
N_ACC=$(read_field ERG_OVIP_URL_ACCUEIL) && N_PSA=$(read_field ERG_OVIP_URL_PSA) && N_PROXI=$(read_field ERG_OVIP_URL_PROXI) \
    || die "read-back after the write failed; verify manually against $BK"
[ "$N_PSA" = "$NEW_PSA" ] || die "URL_PSA read-back does not match what was written; restore from $BK"
[ "$N_ACC" = "$ACC" ] && [ "$N_PROXI" = "$PROXI" ] || die "ACCUEIL or PROXI changed unexpectedly; restore from $BK"
echo "set-url-psa: done. URL_PSA updated; ACCUEIL and PROXI preserved. Backup: $BK"
if [ -x "$URLPSA" ]; then
    echo "set-url-psa: new start page:"
    "$URLPSA" -a "$APP" 2>/dev/null || true
fi
