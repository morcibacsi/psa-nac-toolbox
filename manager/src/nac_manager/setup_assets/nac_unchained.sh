#!/bin/sh
# Runs NAC UNCHAINED's own installers on the NAC for nac-uart-manager
# (docs/development/EXTERNAL_PATCHES_PLAN.md). Copied to $W by the manager.
#
#   status                               what is installed, the firmware, our apps
#   unpack SHA256                        $W/package.tgz -> $W/package
#   start install FIRMWARE TAG COMMIT NN[=ANSWER]...
#   start remove NN...
#   start check NN...                    is anything left of a removed feature
#   progress N                           the job's log after its line N, as
#                                        "<number>:<line>", then "@@RC <code>"
#                                        once it has ended
#
# "start" runs the job in a session of its own: it goes on when SSH drops.
# Plain BusyBox 1.21 ash. NACU_ROOT is only for tests on a PC. LF line endings.

R=${NACU_ROOT:-}
W=${0%/*}
P=$W/package
FEATURES=$R/opt/nac-unchained/features
CUSTOM=$R/Data/mnt-wt/custom
RECORD=$CUSTOM/etc/external/nac-unchained      # "NN TAG COMMIT" a line

setting() { sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*\([01]\).*/\1/p" "$CUSTOM/etc/$2.conf" 2>/dev/null | tail -n 1; }
ours() {        # NAME KEY: our app NAME if it is installed and on
    if [ -f "$CUSTOM/bin/libnac-$1.so" ] && [ "$(setting "$2" "$1")" = 1 ]; then echo "NU_OURS=$1"; fi
}
running() { [ -f "$W/pid" ] && [ ! -f "$W/rc" ] && kill -0 "$(cat "$W/pid")" 2>/dev/null; }

status() {
    for d in "$FEATURES"/[0-9][0-9]-*/; do
        [ -d "$d" ] || continue
        id=${d%/}; id=${id##*/}
        if [ -e "$d/DISABLED" ]; then on=off; else on=on; fi
        echo "NU_FEATURE=${id%%-*} $on"
    done
    [ -f "$RECORD" ] && sed 's/^/NU_RECORD=/' "$RECORD"
    ours aanav ENABLED
    ours aawifi WIRELESS
    ours aafs FULLSCREEN
    echo "NU_FREE=$(df -k "$R/opt" 2>/dev/null | tail -n 1 | awk '{ print $(NF-2) }')"
    if running; then echo NU_JOB=running; fi
    if [ -f "$W/fw-detect.sh" ]; then
        ( . "$W/fw-detect.sh"; fw_detect; echo "NU_FW=$FW_VERSION"; echo "NU_FW_NAME=$FW_NAME" )
    fi
    echo NU_END
}

unpack() {
    if running; then echo NU_BUSY; return 1; fi
    if [ "$(sha256sum < "$W/package.tgz" | cut -c1-64)" != "$1" ]; then
        rm -f "$W/package.tgz"; echo NU_BAD; return 1
    fi
    rm -rf "${P:?}"
    if mkdir -p "$P" && tar xzf "$W/package.tgz" -C "$P"; then echo NU_UNPACKED; else rm -rf "${P:?}"; echo NU_NOROOM; fi
    rm -f "$W/package.tgz"
}

folder_of() { ls -d "$P/$1"_*/ 2>/dev/null | head -n 1; }
record() {      # NN [TAG COMMIT]: the release NN is from; without: forget it
    mkdir -p "${RECORD%/*}" || return 1
    { grep -v "^$1 " "$RECORD" 2>/dev/null; [ -z "$2" ] || echo "$1 $2 $3"; } > "$RECORD.new" && mv -f "$RECORD.new" "$RECORD" ||
        { rm -f "$RECORD.new"; echo "!! the release of $1 could not be recorded in $RECORD"; }
}

install_one() { # NN[=ANSWER]
    n=${1%%=*}; answer=""
    case $1 in *=*) answer=${1#*=} ;; esac
    d=$(folder_of "$n")
    [ -n "$d" ] || { echo "!! feature $n isn't in the package"; return 1; }
    NACU_FW_OK=$FW NACU_FEATURE_ANSWER=$answer sh "${d}install.sh" --no-reboot < /dev/null || return 1
    record "$n" "$TAG" "$COMMIT"
    return 0
}
# Why feature $1 can't go next to our apps that are on (the manager's rule, clash() in unchained.py)
clash() {
    d=$(folder_of "$1"); on=""
    [ -n "$d" ] || return 0
    # Since v2.0 payload/ is packed (pack.bin): the uninstaller, which isn't, names the service too
    if grep -q 'oip-pi-androidauto\.service' "${d}uninstall.sh" 2>/dev/null ||
       { cat "${d}payload/"*.sh 2>/dev/null | grep -q oip-pi-androidauto && cat "${d}payload/"*.sh | grep -q preload/; }; then
        on=$(ours aanav ENABLED; ours aawifi WIRELESS; ours aafs FULLSCREEN)
    elif [ "$1" = 03 ]; then
        on=$(ours aafs FULLSCREEN)
    fi
    for x in $on; do echo "!! $1 clashes with our ${x#*=}, which is on: switch that off first"; done
}
do_install() {
    FW=$1; TAG=$2; COMMIT=$3; shift 3
    refused=0
    for a in "$@"; do
        why=$(clash "${a%%=*}")
        if [ -n "$why" ]; then echo "$why"; echo "@@FAIL ${a%%=*}"; refused=1; fi
    done
    [ $refused = 0 ] || { echo "Nothing was installed."; return 1; }
    failed=""; good=0
    for a in "$@"; do
        echo "@@START ${a%%=*}"
        if install_one "$a"; then good=1; echo "@@OK ${a%%=*}"; else failed="$failed $a"; echo "@@FAIL ${a%%=*}"; fi
    done
    # One more try, as the author's install-all.sh does: a feature may have
    # refused because of an older version of another one, updated just now.
    if [ -n "$failed" ] && [ $good = 1 ]; then
        again=$failed; failed=""
        for a in $again; do
            echo "@@START ${a%%=*}"
            if install_one "$a"; then echo "@@OK ${a%%=*}"; else failed="$failed $a"; echo "@@FAIL ${a%%=*}"; fi
        done
    fi
    [ -z "$failed" ]
}
do_scripts() {  # SCRIPT NN...
    script=$1; shift; result=0
    for n in "$@"; do
        echo "@@START $n"
        d=$(folder_of "$n")
        if [ -n "$d" ] && [ -f "$d$script" ] && sh "$d$script" --no-reboot < /dev/null; then
            [ "$script" = uninstall.sh ] && record "$n"
            echo "@@OK $n"
        else
            echo "@@FAIL $n"; result=1
        fi
    done
    return $result
}

job() {
    trap '' HUP
    echo $$ > "$W/pid"
    verb=$1; shift
    case $verb in
        install) do_install "$@" ;;
        remove) do_scripts uninstall.sh "$@" ;;
        check) do_scripts check-clean.sh "$@" ;;
        *) echo "!! unknown job: $verb"; false ;;
    esac
    code=$?
    rm -rf "${P:?}"
    sync
    echo $code > "$W/rc.new"; mv -f "$W/rc.new" "$W/rc"
}
start() {
    if running; then echo NU_BUSY; return 1; fi
    [ -d "$P" ] || { echo NU_NOPACKAGE; return 1; }
    rm -f "$W/rc" "$W/pid"
    setsid sh "$0" job "$@" < /dev/null > "$W/log" 2>&1 &
    i=0
    while [ ! -f "$W/pid" ] && [ $i -lt 10 ]; do sleep 1; i=$((i + 1)); done
    if [ -f "$W/pid" ]; then echo NU_STARTED; else echo NU_NOSTART; fi
}
progress() {
    # The end is looked for first: then the log read after it is complete.
    # Before that its last line may be half written, so it waits.
    if [ -f "$W/rc" ]; then
        awk -v n="$1" 'NR > n { print NR ":" $0 }' "$W/log"; echo; echo "@@RC $(cat "$W/rc")"
    elif running; then
        awk -v n="$1" 'NR > n { print NR ":" $0 }' "$W/log" | sed '$d'
    elif [ -f "$W/rc" ]; then       # it ended just now: the next call reads it
        :
    else
        awk -v n="$1" 'NR > n { print NR ":" $0 }' "$W/log" 2>/dev/null; echo; echo "@@RC lost"
    fi
}

verb=$1; [ $# -gt 0 ] && shift
case $verb in
    status) status ;;
    unpack) unpack "$1" ;;
    start) start "$@" ;;
    job) job "$@" ;;
    progress) progress "$1" ;;
    *) echo "usage: $0 status|unpack|start|progress"; exit 2 ;;
esac
