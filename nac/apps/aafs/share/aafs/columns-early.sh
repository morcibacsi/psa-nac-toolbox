#!/bin/sh
# The side columns' changed files over the originals, before their process first
# starts (nac-aafs-columns.service, about 3 s after power-on). start.d/64-aafs.sh
# made and checked the files; it also checks later whether this was in time.
#
# Every program started here takes up to 0.1 s at that moment, so it uses the
# shell's own commands where it can. For the NAC's BusyBox 1.21.1 sh.
# Must keep LF line endings.

S=/Data/mnt-wt/custom/var/aafs-columns   # the two files, armed, tries
R=/run/nac-aafs
QM=/mnt/mmc_ovip/media/datastore/ui/HMIApplications/UIFramework/UIFwkApplications/HMIInternalApplication/qml/StatusBar
QL=LWHDScreenUILogicZ5.qml
QR=RWHDScreenUILogicZ5.qml
READY=/run/emmc_mounted_ro
OSRELEASE=/etc/os-release
PROC=/proc
MAX_TRIES=3

exec > /run/nac-aafs-columns.log 2>&1

# only on the firmware they were made for
b=
while IFS= read -r l; do
    case $l in BUILD_ID=*) b=${l#BUILD_ID=}; b=${b#\"}; b=${b%\"}; break ;; esac
done < "$OSRELEASE"
a=
IFS= read -r a < "$S/armed"
[ -n "$b" ] && [ "$a" = "$b" ] || { echo "made for another firmware"; exit 0; }

# starts in a row that 64-aafs.sh didn't confirm
n=0
[ ! -f "$S/tries" ] || read -r n < "$S/tries"
case $n in ''|*[!0-9]*) n=0 ;; esac
[ "$n" -lt "$MAX_TRIES" ] || { echo "not seen working after $n starts"; exit 0; }
echo $((n + 1)) > "$S/tries" || exit 0

mkdir -p "$R/qml" && cp "$S/$QL" "$S/$QR" "$R/qml/" || { echo "copying failed"; exit 0; }
i=0
while [ ! -e "$READY" ]; do   # the originals' file system
    [ $i -lt 250 ] || { echo "no $READY"; exit 0; }
    usleep 20000
    i=$((i + 1))
done
mount --bind "$R/qml/$QL" "$QM/$QL" && mount --bind "$R/qml/$QR" "$QM/$QR" || { echo "mounting failed"; exit 0; }
read -r u rest < "$PROC/uptime"
echo "${u%.*}${u#*.}" > "$R/columns.at"   # 1/100 s, as the start time in /proc/<pid>/stat
echo "in place at $u s"
