#!/bin/sh
# Writes a dump of the NAC for the PSA NAC Emulator to a USB drive, then reads it back.
# Started by nacdump.sh (from the NAC settings page) or by NAC Manager
# (manager/src/nac_manager/emulator_dump.py), which follow it through its files in /tmp/.nacdump:
#   plan    one line per file to make: <name> <device, - for system.tar> <at MiB> <count MiB> <bytes>
#   folder  the dump's folder on the drive
#   pid     of this script, which leads a process group: TERM to the group stops it
#   status  written here, one line per step:
#             START <name>, PIECE <name> <bytes>, CHECK <i> <n> <name>, LOG <text>,
#             and at the end DONE <files>, STOPPED or FAILED <text>
#   sh nacdump-job.sh MOUNT FOLDER RO UNIT DIR...
# MOUNT: the drive; RO: 1 = it was read-only: writable only until the end; UNIT: the ID of
# the NAC's eMMC; DIR...: what goes into system.tar, relative to /.
# This file's name has "nacdump" and its path "appserver": those who look for a running
# dump and for the holder of the drive lock know it by them.
# Written for the NAC's BusyBox 1.21.1 sh. Must keep LF line endings.
J=/tmp/.nacdump M=$1 OUT=$2 RO=$3 UNIT=$4
L=/tmp/nac-usbdrive.lock    # shared with 40-usbupdate.sh and nac-appserver's log copy (logcopy.h)
shift 4
say() { echo "$*" >> $J/status; }
drive_lock() {    # as in 40-usbupdate.sh; nacdump.sh may have taken it for this process
    [ "$(readlink "$L" 2>/dev/null)" != "pid-$$" ] || return 0
    ln -s "pid-$$" "$L" 2>/dev/null && return 0
    p=$(readlink "$L" 2>/dev/null)
    p=${p#pid-}
    [ -n "$p" ] && grep -q -e usbupdate -e appserver -e nac-handoff "/proc/$p/cmdline" 2>/dev/null && return 1
    rm -f "$L"
    ln -s "pid-$$" "$L" 2>/dev/null
}
end() {
    trap '' TERM
    rm -f piece.tmp
    [ ! -f dump-state.txt ] || cp $J/status log.txt
    cd /
    sync
    n=0
    while [ "$RO" = 1 ] && ! mount -o remount,ro "$M"; do    # a program that was stopped may still have its file open
        n=$((n + 1))
        [ $n -lt 10 ] || { say "LOG The drive is still read-write: wait 10 s before removing it"; break; }
        sleep 1
    done
    rm -f "$L"
    say "$*"
    exit
}
size() { ls -ln "$1" 2>/dev/null | awk '{print $5}'; }
forget() { grep -v "  $1\$" MD5SUMS > MD5SUMS.new; mv MD5SUMS.new MD5SUMS; }

trap 'say STOPPED; exit' TERM
n=0
until drive_lock; do
    n=$((n + 1))
    [ $n -lt 150 ] || { say "FAILED Another program is using the drive"; exit; }
    sleep 2
done
cd "$OUT" || { cd /tmp; end "FAILED The folder on the drive can't be opened"; }
trap 'end STOPPED' TERM
[ "$RO" != 1 ] || mount -o remount,rw "$M"    # again: who had the lock may have made it read-only
opened=
while read -r name dev at count bytes <&4; do
    say "START $name"
    if [ "$dev" = - ]; then
        sum=$(nice -n 19 tar -cf - -C / "$@" 2>/dev/null | tee piece.tmp | md5sum)
        # A finished archive ends with 1024 zero bytes
        [ "$(size piece.tmp)" -gt 1024 ] && [ "$(tail -c 1024 piece.tmp | tr -d '\000' | wc -c)" -eq 0 ] ||
            end "FAILED $name could not be written whole (drive full or removed?)"
    else
        [ -r "$dev" ] || end "FAILED $dev can't be read"    # a failed exec would end the script here
        [ "$opened" = "$dev" ] || { exec 3< "$dev"; opened=$dev pos=0; }
        ahead=$((at - pos))
        if [ $ahead -gt 0 ]; then    # read and thrown away: this dd can't seek beyond 4 GiB
            nice -n 19 dd bs=1048576 count=$ahead of=/dev/null <&3 2>$J/dd
            grep -q "^$ahead+0 records in" $J/dd || end "FAILED $dev could not be read up to $name"
        fi
        sum=$(nice -n 19 dd bs=1048576 count=$count <&3 2>/dev/null | tee piece.tmp | md5sum)
        pos=$((at + count))
        [ "$(size piece.tmp)" = "$bytes" ] || end "FAILED $name could not be written whole (drive full or removed?)"
    fi
    sync
    mv piece.tmp "$name" && forget "$name" && echo "${sum%% *}  $name" >> MD5SUMS || end "FAILED $name could not be saved"
    say "PIECE $name $(size "$name")"
done 4< $J/plan
exec 3<&-

# Read back from the drive, not from the memory
sync
echo 3 > /proc/sys/vm/drop_caches
n=$(grep -c . MD5SUMS) i=0 bad=
while read -r sum name <&4; do
    i=$((i + 1))
    say "CHECK $i $n $name"
    [ "$(nice -n 19 md5sum < "$name" | cut -c1-32)" = "$sum" ] || bad="$bad $name"
done 4< MD5SUMS
if [ -n "$bad" ]; then
    for name in $bad; do forget "$name"; done
    end "FAILED Read back differently from the drive:$bad. Run the dump again to copy only these"
fi
echo "complete $UNIT" > dump-state.txt || end "FAILED The drive can't be written"
end "DONE $n"
