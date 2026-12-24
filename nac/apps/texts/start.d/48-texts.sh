#!/bin/sh
# Texts: your own words in the NAC's interface (docs/guides/TEXTS.md).
#
# The interface reads its words from one language file per language, on the
# read-only eMMC. nac-uart-manager makes changed copies of those files; this
# script bind-mounts them over the originals as the NAC starts, before the
# interface reads them. The originals never change.
#
#   48-texts.sh             check the set and switch it on or off, as ENABLED in
#                           etc/texts.conf says (at every start, and after a
#                           change of the setting)
#   48-texts.sh --early     mount it (nac-texts.service, seconds after power-on)
#   48-texts.sh --install   take over the set the manager put in $D/new
#   48-texts.sh --clear     delete the set: there are no changes any more
#   48-texts.sh --remove    delete the set and the start-up step
#   48-texts.sh --unhook    delete the start-up step only, the set stays
#   48-texts.sh --status    TX_... lines for the manager
#
# $D (/Data/mnt-wt/custom/texts):
#   set/       xx-XX.qm, manifest, rules.json (the manager's list of changes)
#   armed      this set and this firmware were checked: --early may mount it
#   tries      starts with the set since the interface was last seen running
#   failed     the set that was switched off, and why
#   language   the interface's language, as last seen
#
# A mount takes the NAC about 50 ms, 31 languages 2 s: too long to keep the
# interface waiting. So --early mounts the files it reads first, and the others
# right after, in the background. That part then also watches whether the
# interface runs, so it doesn't need the boot hook that starts this script later.
#
# Fail-safe: --early does nothing unless "armed" fits both the set and the
# firmware, so after a firmware update the NAC has its own texts until the
# manager makes a new set. When the interface wasn't seen running after
# MAX_TRIES starts in a row, the set is switched off; switching Texts off and on,
# or a new set, tries again.
#
# Mounts are left alone until the next start: programs that run keep the texts
# they read, and a half-changed interface would only confuse.
#
# Installed by nac-uart-manager or a USB stick from
# nac/apps/texts/start.d/48-texts.sh. For the NAC's BusyBox 1.21.1 sh (which has
# no stat). Must keep LF line endings.

CUSTOM=/Data/mnt-wt/custom
C=$CUSTOM/etc/texts.conf
D=$CUSTOM/texts
UNIT=$CUSTOM/share/texts/nac-texts.service
Q=/mnt/mmc_ovip/media/datastore/ui/HMILanguages
MASTER=ovip-sys-hmi-uifwkmasterprocess.service
SYSTEMD=/etc/systemd/system
R=/run/nac-texts
OSRELEASE=/etc/os-release
PROC=/proc
MOUNTS=/proc/mounts
FIRST=3      # files mounted before the interface starts
MAX_TRIES=3
STABLE=3     # checks, 5 s apart, the interface must stay up for
GIVE_UP=60   # checks until it counts as not started

LANG_OK='[a-z][a-z]-[A-Z][A-Z]'
DAMAGED="files missing or damaged"

state() { echo "$*" > "$R/state.new" && mv -f "$R/state.new" "$R/state"; echo "$*"; }
enabled() { [ "$(sed -n 's/^[[:space:]]*ENABLED[[:space:]]*=[[:space:]]*\([01]\).*/\1/p' "$C" 2>/dev/null | tail -n 1)" = 1 ]; }
set_id() { sha256sum < "$D/set/manifest" | cut -c1-64; }
# the set and the firmware it was checked on
stamp() { echo "$(set_id) $(sed -n 's/^BUILD_ID=//p' "$OSRELEASE" | head -n 1 | tr -d '" ')"; }
manifest() { grep "^$LANG_OK [0-9]* [0-9a-f]* [0-9]* [0-9a-f]*$" "$1/manifest"; }
# (deleted): a newer set replaced the files, which stay mounted until the next start
mounted() { grep -c "^[^ ]* $Q/${1:-$LANG_OK}\.qm\(\\\\040(deleted)\)\{0,1\} " "$MOUNTS"; }
mount_one() { mount --bind "$D/set/$1.qm" "$Q/$1.qm"; }
languages() { manifest "$D/set" | cut -d' ' -f1; }
mount_missing() {
    for l in "$@"; do
        [ "$(mounted "$l")" != 0 ] || mount_one "$l" || echo "mounting $l failed"
    done
}
# a file is there completely or not at all, also after a power cut
put() { echo "$2" > "$1.new" && mv -f "$1.new" "$1"; }

# --- before the interface starts ---------------------------------------------------

# The files are as long as the manifest says (reading them all would take too long here)
sizes_ok() {
    { ls -ln "$D/set"; echo ==; ls -ln "$Q"; echo ==; manifest "$D/set"; } | awk '
        $1 == "==" { part++; next }
        part < 2   { if (NF >= 9) size[part + 0, $9] = $5; next }
                   { n++; if (size[0, $1 ".qm"] != $4 || size[1, $1 ".qm"] != $2) bad = 1 }
        END        { exit !(n && !bad) }'
}

early() {
    enabled || { echo "off"; return; }
    [ "$(mounted)" = 0 ] || { echo "already mounted"; return; }
    s=$(stamp)
    [ "$(cat "$D/armed" 2>/dev/null)" = "$s" ] || { echo "not checked for this firmware"; return; }
    n=$(cat "$D/tries" 2>/dev/null)
    case $n in ''|*[!0-9]*) n=0 ;; esac
    if [ "$n" -ge "$MAX_TRIES" ]; then
        put "$D/failed" "$(set_id) the interface wasn't seen running after $n starts with it"
        rm -f "$D/armed"
        echo "switched off after $n starts"
        return
    fi
    sizes_ok || { echo "$DAMAGED"; return; }
    put "$D/tries" $((n + 1)) || return   # can't count: don't try
    # the language in use, English (the interface's fallback), then any
    now=$(cat "$D/language" 2>/dev/null)
    first= rest= n=0
    for l in $(languages | awk -v now="$now" '
            $1 == now { print 1, $1; next } $1 == "en-EN" { print 2, $1; next } { print 3, $1 }' | sort | cut -d' ' -f2); do
        if [ $n -lt "$FIRST" ]; then first="$first $l"; else rest="$rest $l"; fi
        n=$((n + 1))
    done
    ok=
    for l in $first; do
        if ! mount_one "$l"; then
            for m in $ok; do umount "$Q/$m.qm" || umount -l "$Q/$m.qm"; done
            echo "mounting $l failed"
            return
        fi
        ok="$ok $l"
    done
    echo "$s" > "$R/mounted"
    echo "mounted:$first"
    later "$s" $rest < /dev/null &
}

# later STAMP LANGUAGE...: with the lock, as the normal run at start-up may be on already
later() {
    sync      # the count must be on the flash before a set that crashes the NAC can do so
    exec 9> "$R/lock"
    flock -w 60 9
    s=$1
    shift
    # another set meanwhile, or switched off: that is for the next start
    if [ "$(cat "$D/armed" 2>/dev/null)" = "$s" ]; then
        mount_missing "$@"
        echo "then: $*"
    fi
    exec 9>&-
    confirm "$s" >> "$R/confirm.log" 2>&1
}

# --- checking a set -------------------------------------------------------------------

# check DIR: "" when its files and the NAC's originals are the manifest's, else why not
check() {
    [ -n "$(manifest "$1")" ] || { echo "the set has no texts in it"; return; }
    # The language folder without what is mounted over its files
    mkdir -p "$R/orig"
    mount --bind "$Q" "$R/orig" || { echo "can't look at the NAC's own texts"; return; }
    manifest "$1" | while read -r l osize osum nsize nsum; do
        if [ "$(sha256sum < "$1/$l.qm" | cut -c1-64)" != "$nsum" ]; then
            echo "$l.qm is damaged: put the texts on the NAC again"
            break
        elif [ "$(sha256sum < "$R/orig/$l.qm" | cut -c1-64)" != "$osum" ]; then
            echo "made for another firmware: open Edit texts in the manager and put them on the NAC again"
            break
        fi
    done 2>/dev/null
    umount "$R/orig" || umount -l "$R/orig"
}

# The start-up step, once: the only file on the read-only root filesystem
install_unit() {
    u=$SYSTEMD/nac-texts.service
    w=$SYSTEMD/$MASTER.wants/nac-texts.service
    cmp -s "$UNIT" "$u" && [ -L "$w" ] && return 0
    [ -f "$UNIT" ] && mount -o remount,rw / || return 1
    cp "$UNIT" "$u.tmp" && chmod 644 "$u.tmp" && mv -f "$u.tmp" "$u" && mkdir -p "${w%/*}" && ln -sf "$u" "$w"
    rc=$?
    sync
    mount -o remount,ro / || echo "the root filesystem is still writable until the next start"
    return $rc
}

remove_unit() {
    u=$SYSTEMD/nac-texts.service
    w=$SYSTEMD/$MASTER.wants/nac-texts.service
    [ -e "$u" ] || [ -L "$w" ] || return 0
    mount -o remount,rw / || return 1
    rm -f "$w" "$u" "$u.tmp"
    rc=$?
    rmdir "${w%/*}" 2>/dev/null
    sync
    mount -o remount,ro / || echo "the root filesystem is still writable until the next start"
    return $rc
}

# --- did the interface start with it? ---------------------------------------------------

confirm() {      # confirm STAMP: of the set this start has
    i=0; good=0; last=
    while [ $i -lt "$GIVE_UP" ]; do
        # changed or switched off meanwhile: that set starts from zero
        [ "$(cat "$D/armed" 2>/dev/null)" = "$1" ] || return
        pid=$(systemctl show -p MainPID "$MASTER" | cut -d= -f2)
        if [ "${pid:-0}" != 0 ] && [ "$pid" = "$last" ] && systemctl is-active "$MASTER" > /dev/null 2>&1; then
            good=$((good + 1))
        else
            good=0
        fi
        if [ $good -ge "$STABLE" ]; then
            rm -f "$D/tries"
            sync
            # English is open too, as the fallback; for the next start
            l=$(grep -o "HMILanguages/$LANG_OK" "$PROC/$pid/maps" | cut -d/ -f2 | grep -v en-EN | head -n 1)
            [ "$(cat "$D/language" 2>/dev/null)" = "$l" ] || put "$D/language" "$l"
            echo "the interface runs with them"
            return
        fi
        last=$pid
        i=$((i + 1))
        sleep 5
    done
    put "$D/failed" "${1%% *} the interface didn't stay up with it"
    rm -f "$D/armed"
    state "off from the next start: the interface didn't stay up with these texts"
}

# --- switching on and off ------------------------------------------------------------------

apply() {
    [ -d "$D/set" ] || [ ! -d "$D/old" ] || mv "$D/old" "$D/set"   # stopped between two moves
    if ! enabled; then
        rm -f "$D/armed" "$D/failed" "$D/tries"
        if [ "$(mounted)" != 0 ]; then state "off from the next start of the NAC"; else state "off"; fi
        return 0
    fi
    if [ ! -f "$D/set/manifest" ]; then
        rm -f "$D/armed" "$D/tries"
        state "on, but there are no changed texts yet (Edit texts in the manager)"
        return 0
    fi
    if [ "$(cut -d' ' -f1 "$D/failed" 2>/dev/null)" = "$(set_id)" ]; then
        rm -f "$D/armed"
        state "off: $(cut -d' ' -f2- "$D/failed"). Switch Texts off and on to try again"
        return 1
    fi
    if grep -q "$DAMAGED" "$R/early.log" 2>/dev/null; then   # this start found it so: look closely
        rm -f "$D/armed" "$R/early.log"
    fi
    s=$(stamp)
    if [ "$(cat "$D/armed" 2>/dev/null)" != "$s" ]; then
        why=$(check "$D/set")
        if [ -n "$why" ]; then
            rm -f "$D/armed"
            state "off: $why"
            return 1
        fi
        rm -f "$D/tries"
        put "$D/armed" "$s"
    fi
    if ! install_unit; then
        state "off: can't write the start-up step to $SYSTEMD"
        return 1
    fi
    sync
    if [ "$(cat "$R/mounted" 2>/dev/null)" = "$s" ] && [ "$(mounted)" != 0 ]; then
        mount_missing $(languages)   # any that --early couldn't
        state "on"
    else
        state "on from the next start of the NAC"
    fi
    return 0
}

install_set() {
    why=$(check "$D/new")
    if [ -n "$why" ]; then
        rm -rf "$D/new"
        echo "TX_REFUSED=$why"
        return 1
    fi
    sync
    rm -rf "$D/old"
    [ ! -d "$D/set" ] || mv "$D/set" "$D/old"
    mv "$D/new" "$D/set" || return 1
    rm -rf "$D/old" "$D/armed" "$D/tries" "$D/failed"
    sync
    echo "TX_TAKEN"
}

status() {
    if enabled; then echo "TX_ENABLED=1"; else echo "TX_ENABLED=0"; fi
    if [ -f "$D/set/manifest" ]; then echo "TX_LANGUAGES=$(manifest "$D/set" | wc -l | tr -d ' ')"; fi
    echo "TX_MOUNTED=$(mounted)"
    echo "TX_STATE=$(cat "$R/state" 2>/dev/null)"
}

mkdir -p "$R"
if [ "$1" = --status ]; then status; exit 0; fi
if [ "$1" = --early ]; then
    early > "$R/early.log" 2>&1
    exit 0      # the interface starts, whatever happened here
fi

exec 9> "$R/lock"
flock -w 60 9 || echo "waited 60 s for another run, going on"
mkdir -p "$D"
case $1 in
--install) install_set && apply ;;
--clear)   rm -rf "$D/set" "$D/old" "$D/new" "$D/armed" "$D/tries" "$D/failed"; apply; echo "TX_CLEARED" ;;
--remove)  remove_unit && rm -rf "$D" && rm -f "$R/state" && echo "TX_REMOVED" ;;
--unhook)  remove_unit && rm -f "$D/armed" "$R/state" && echo "TX_REMOVED" ;;
"")        apply ;;
*)         echo "unknown: $1"; exit 2 ;;
esac
