#!/bin/sh
# Starts a dump of the NAC for the PSA NAC Emulator on a USB drive: finds out what to copy,
# continues an unfinished dump of this NAC if the drive has one, and goes on as nacdump-job.sh.
# Run by nac-appserver (src/dump.c) for the NAC settings page, in a process group of its own,
# with an empty /tmp/.nacdump (the files there: nacdump-job.sh).
#   sh nacdump.sh MOUNT
# NAC Manager does the same from the PC (emulator_dump.py): the names, the sizes and the
# files in the dump's folder must stay the same in both.
# Written for the NAC's BusyBox 1.21.1 sh. Must keep LF line endings.
PATH=$PATH:/bin:/sbin:/usr/bin:/usr/sbin
export PATH
J=/tmp/.nacdump M=$1
L=/tmp/nac-usbdrive.lock    # shared with 40-usbupdate.sh and nac-appserver's log copy
PIECE=256                   # MiB in one file
TAR=1200                    # MiB to keep free for system.tar
RO= RW= LOCKED=

end() {
    trap '' TERM
    cd /
    [ -z "$RW" ] || { sync; mount -o remount,ro "$M"; }
    [ -z "$LOCKED" ] || rm -f "$L"
    echo "$*" >> $J/status
    exit
}
size() { ls -ln "$1" 2>/dev/null | awk '{print $5}'; }
drive_lock() {    # as in 40-usbupdate.sh
    ln -s "pid-$$" "$L" 2>/dev/null && return 0
    p=$(readlink "$L" 2>/dev/null)
    p=${p#pid-}
    [ -n "$p" ] && grep -q -e usbupdate -e appserver -e nac-handoff "/proc/$p/cmdline" 2>/dev/null && return 1
    rm -f "$L"
    ln -s "pid-$$" "$L" 2>/dev/null
}
pieces() {    # pieces DEVICE SECTORS: its lines of the plan. In sectors and MiB: bytes don't fit this shell
    i=0 at=0 left=$2
    while [ "$left" -gt 0 ]; do
        n=$left
        [ $n -le $((PIECE * 2048)) ] || n=$((PIECE * 2048))
        echo "$1.part$(printf %04d $i) /dev/$1 $at $(((n + 2047) / 2048)) $((n * 512))"
        i=$((i + 1)) at=$((at + PIECE)) left=$((left - n))
    done
}
report() {
    echo '## os-release'; cat /etc/os-release
    echo; echo '## uname'; uname -a
    echo; echo '## cmdline'; cat /proc/cmdline
    echo; echo '## mtd'; cat /proc/mtd
    echo; echo '## partitions'; cat /proc/partitions
    echo; echo '## ubi volumes'
    for v in /sys/class/ubi/ubi*_*; do
        [ ! -d "$v" ] || echo "${v##*/} name=$(cat "$v/name") type=$(cat "$v/type") data_bytes=$(cat "$v/data_bytes")"
    done
    echo; echo '## mounts'; cat /proc/mounts
    echo; echo '## df'; df
}

trap 'end STOPPED' TERM
n=0
until drive_lock; do
    n=$((n + 1))
    [ $n -lt 30 ] || end "FAILED The USB updater is using the drive. Try again in a minute."
    sleep 2
done
LOCKED=1

# --- what to copy ---
options=$(awk -v m="$M" '$2 == m {o = $4} END {print o}' /proc/mounts)
[ -n "$options" ] || end "FAILED The drive was removed"
case ,$options, in *,ro,*) RO=1 ;; esac
unit=$(cat /sys/class/block/mmcblk1/device/cid 2>/dev/null)
mtd0=$(awk '$1 == "mtd0:" {print $2}' /proc/mtd)
p1=$(cat /sys/class/block/mmcblk1p1/size 2>/dev/null)
p2=$(cat /sys/class/block/mmcblk1p2/size 2>/dev/null)
p3=$(cat /sys/class/block/mmcblk1p3/size 2>/dev/null)
[ -n "$unit" ] && [ -n "$mtd0" ] && [ "${p1:-0}" -gt 0 ] && [ "${p2:-0}" -gt 0 ] && [ "${p3:-0}" -gt 0 ] ||
    end "FAILED This NAC's storage isn't laid out as the emulator expects"
{
    echo "system.tar - 0 0 0"
    pieces mtd0 $((0x$mtd0 / 512))
    pieces mmcblk1p1 $p1
    pieces mmcblk1p2 $p2
    pieces mmcblk1p3 $p3
} > $J/all
# For system.tar, as the emulator's own script: /opt/oip/speech is mmcblk1p2, which has its image
set --
for d in /bin /boot /etc /home /lib /root /sbin /usr /var /Data/mnt-wt /opt/* /opt/oip/* /tmp/nacu06-usb.log; do
    case $d in /opt/oip | /opt/oip/speech) continue ;; esac
    [ ! -e "$d" ] || set -- "$@" "${d#/}"
done

# --- where to: only an unfinished dump of this same NAC is continued ---
OUT=
for d in "$M"/nac-dump-*; do
    [ "$(cat "$d/dump-state.txt" 2>/dev/null)" != "unfinished $unit" ] || OUT=$d    # the last one
done
if [ -z "$OUT" ]; then
    name=$M/nac-dump-$(date +%Y%m%d-%H%M%S) n=1
    OUT=$name
    while [ -e "$OUT" ]; do    # the NAC's clock can be wrong
        n=$((n + 1)) OUT=$name-$n
    done
fi
need=0
while read -r name dev at count bytes; do
    if [ -f "$OUT/$name" ] && grep -q "^[0-9a-f]*  $name\$" "$OUT/MD5SUMS" 2>/dev/null; then
        have=$(size "$OUT/$name")
        [ "$have" != "$bytes" ] || continue
        [ "$dev" != - ] || [ "${have:-0}" -eq 0 ] || continue
    fi
    [ "$dev" = - ] && need=$((need + TAR)) || need=$((need + count))
    echo "$name $dev $at $count $bytes"
done < $J/all > $J/plan.new
free=$(df -k "$M" | awk 'NR > 1 {f = $(NF - 2)} END {print int(f / 1024)}')
left=$(size "$OUT/piece.tmp")    # of a dump cut off by a power loss: removed below
free=$((${free:-0} + ${left:-0} / 1048576))
[ "$need" -le "$free" ] ||
    end "FAILED Not enough space: $((need * 1049 / 1000)) MB needed, $((free * 1049 / 1000)) MB free"

# --- make the folder, and go on as the job ---
if [ -n "$RO" ]; then
    RW=1
    mount -o remount,rw "$M" || { RW=; end "FAILED The drive can't be written to"; }
fi
mkdir -p "$OUT" && cd "$OUT" && rm -f piece.tmp && echo "unfinished $unit" > dump-state.txt && touch MD5SUMS ||
    end "FAILED The drive can't be written to"
report > report.txt 2>/dev/null
echo "$OUT" > $J/folder
mv $J/plan.new $J/plan
exec sh "${0%/*}/nacdump-job.sh" "$M" "$OUT" "${RO:-0}" "$unit" "$@"
