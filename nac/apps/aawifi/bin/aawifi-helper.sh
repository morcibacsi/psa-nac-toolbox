#!/bin/sh
# Wireless Android Auto: the rare actions of nac-aawifi daemon (nac/apps/aawifi/src/,
# AA_WIRELESS.md). Must keep LF line endings.
#
#   aawifi-helper.sh ap-on SSID KEYFILE [CHANNEL [WIDTH]]
#                                         the NAC's own hotspot (wifimgr) with
#                                         SSID and the key in KEYFILE, until ap-off;
#                                         CHANNEL 1, 6 or 11 (else automatic),
#                                         WIDTH 20 MHz (else as the NAC has it, 40)
#   aawifi-helper.sh ap-off               the hotspot off, its own settings back
#   aawifi-helper.sh ap-lost              the hotspot went away by itself: only our config out
#   aawifi-helper.sh client-off           the NAC's Wi-Fi client off (it shares the
#                                         radio and its scans stall the session),
#                                         all saved ones without AutoConnect meanwhile
#   aawifi-helper.sh client-keep-off      the same for a saved network connman finds later
#                                         (every 5 s while the client is off)
#   aawifi-helper.sh client-on            the client back on the networks it had
#   aawifi-helper.sh client-restore       at boot: AutoConnect back where a client-off
#                                         before the reboot took it
#   aawifi-helper.sh client-check         the client on a network? if not at two checks in a row,
#                                         a saved one in range (and AutoConnect back on it, if
#                                         it was off); never while it is connecting
#   aawifi-helper.sh event TEXT           a line in the event log (below)
#
# The event log, /Data/mnt-wt/custom/var/aawifi-events.log, keeps what went on
# across reboots (/tmp and the journal, about 2 minutes here, don't): the
# daemon's decisions (66-aawifi.sh copies them), every hotspot try, and
# wifimgr's own lines when a start fails. At 64 KB it moves to .1.
#
# The hotspot settings are never changed: a config in /run (tmpfs) is
# bind-mounted over wifimgr's file while the hotspot is on, and unmounted after.
# Exit status 0 when it worked.

R=/run/nac-aawifi
C=/Data/mnt-wt/public/efs/wifi/shim-hostapd.conf
W="dbus-send --system --print-reply --dest=com.contiautomotive.WIFI.MgrService /com/contiautomotive/WIFI/WIFIObject com.contiautomotive.WIFIManager"
CM="dbus-send --system --print-reply --dest=net.connman"

EVENTS=/Data/mnt-wt/custom/var/aawifi-events.log
# The client's networks client-off took AutoConnect from, kept across a reboot
# (/run isn't): client-restore gives it back at boot (66-aawifi.sh).
KEEP=${EVENTS%/*}/aawifi-client.off

event() {
    mkdir -p "${EVENTS%/*}"
    [ -f "$EVENTS" ] && [ "$(wc -c < "$EVENTS")" -gt 65536 ] && mv -f "$EVENTS" "$EVENTS.1"
    echo "$(date '+%Y-%m-%d %H:%M:%S') up $(cut -d. -f1 /proc/uptime 2>/dev/null) $*" >> "$EVENTS"
}
# wifimgr's and hostapd's journal lines of the last $1 seconds, without its constant noise
wifimgr_lines() {
    journalctl -q --no-pager --since -"$1"s 2>/dev/null | grep -E 'wifimgr|hostapd|dnsmasq' |
        grep -vE 'P2P OUI|akmSuite|CsrWifiSmeMibAccess|ApFreeMessageContents|WifiApHandler|CSR_WIFI_SME_PRIM|unifi0 |Mode:|RTS thr|Encryption key|Power Management|Link Quality|Rx invalid|Tx excessive' |
        tail -n 15 | cut -c 1-200
}
mounted() { grep -q " $C " /proc/mounts; }
ap_address() { ip -4 addr show unifi1 2>/dev/null | grep -q "inet "; }
# the address alone can be left over from an earlier hotspot
ap_master() { iwconfig unifi1 2>/dev/null | grep -q "Mode:Master"; }
ap_frequency() { iwconfig unifi1 2>/dev/null | sed -n 's/.*Frequency[:=]\([0-9.]* GHz\).*/, \1/p'; }
AP_TRIES=2   # then the daemon resets the Wi-Fi chip (RESCUE=1) and tries again
# wifimgr logged a failed hotspot start since $1 (seconds since the epoch)
bss_failed() {
    journalctl -q --no-pager --since -$(( $(date +%s) - $1 + 1 ))s 2>/dev/null |
        grep -qE "BSS-START FAIL|'BSS-START' command timed out"
}
autoconnect_is() { $CM "$1" net.connman.Service.GetProperties 2>/dev/null | grep -A1 '"AutoConnect"' | grep -q "boolean $2"; }
# 0 only when connman has it: a network it hasn't found (yet) can't be changed
autoconnect() {
    $CM "$1" net.connman.Service.SetProperty string:AutoConnect variant:boolean:"$2" > /dev/null 2>&1
    autoconnect_is "$1" "$2"
}
# The networks in KEEP get AutoConnect back; those where that failed stay in it for
# the next time. Without AutoConnect connman never joins them by itself, at any start
# (2026-12-26: the file went although it had failed, and a bench NAC needed
# client-check at nearly every start). $1: who asks, for the event log.
give_back() {
    [ -f "$KEEP" ] || return 0
    left=""
    for s in $(cat "$KEEP"); do
        if autoconnect "$s" true; then
            event "$1: AutoConnect back on $s"
        else
            left="$left $s"
        fi
    done
    if [ -n "$left" ]; then
        printf '%s\n' $left > "$KEEP.new" && mv -f "$KEEP.new" "$KEEP"
    else
        rm -f "$KEEP"
    fi
}
service_state() {
    $CM "$1" net.connman.Service.GetProperties 2>/dev/null |
        grep -A1 '"State"' | sed -n 's/.*string "\([a-z]*\)".*/\1/p' | tail -n 1
}

# The client off every network, and no saved network in range with AutoConnect: with
# only the connected one switched off, connman joined another saved one during the
# session (2026-12-29, in a car: three sessions died). connman can only change a
# network it lists, so client-keep-off does the same for those found later. $1: who
# asks, for the event log; client-off also notes in client.services what to connect again.
# client.seen: networks looked at that need nothing more, so a pass over them is cheap.
take_off() {
    for s in $($CM / net.connman.Manager.GetServices 2>/dev/null |
               sed -n 's/.*object path "\(\/net\/connman\/service\/wifi_[^"]*\)".*/\1/p'); do
        kept=0
        grep -qxF "$s" "$KEEP" 2>/dev/null && kept=1
        [ $kept = 0 ] && grep -qxF "$s" "$R/client.seen" 2>/dev/null && continue
        case "$(service_state "$s")" in
        online|ready|association|configuration)
            [ "$1" = client-off ] && echo "$s" >> "$R/client.services"
            [ $kept = 1 ] || keep "$s"
            autoconnect "$s" false
            $CM "$s" net.connman.Service.Disconnect > /dev/null 2>&1
            echo "$1: $s"
            event "$1: $s"
            ;;
        *)
            if [ $kept = 1 ]; then
                autoconnect_is "$s" true && autoconnect "$s" false
            elif saved "$s" && autoconnect_is "$s" true; then
                keep "$s"
                autoconnect "$s" false
                event "$1: AutoConnect off on $s"
            elif [ -n "$(service_state "$s")" ]; then   # not when connman didn't answer
                echo "$s" >> "$R/client.seen"
            fi
            ;;
        esac
    done
}
# before the change, so a reboot in between can't lose it
keep() {
    mkdir -p "${KEEP%/*}"
    echo "$1" >> "$KEEP"
}
saved() { $CM "$1" net.connman.Service.GetProperties 2>/dev/null | grep -A1 '"Favorite"' | grep -q 'boolean true'; }

# Prints wifimgr's config with our SSID and key, on channel $1 and $2 MHz wide (CHANNEL and
# WIDTH in aawifi.conf; anything else leaves the NAC's own). 40 MHz needs its second half
# inside the band: above channel 1, below channel 11.
hotspot_config() {
    ch='s/^channel=/&/'
    ht='s/^ht_capab=/&/'
    case "$1" in
    1) ch='s/^channel=.*/channel=1/'; ht='s/\[HT40-\]/[HT40+]/' ;;
    6) ch='s/^channel=.*/channel=6/' ;;
    11) ch='s/^channel=.*/channel=11/'; ht='s/\[HT40+\]/[HT40-]/' ;;
    esac
    [ "$2" = 20 ] && ht='s/\[HT40[-+]\]//g'
    sed -e "s/^ssid=.*/ssid=$SSID/" -e "/^wpa_passphrase=/d" -e "/^wpa_psk=/d" \
        -e "$ch" -e "$ht" -e '/^ht_capab=$/d' "$C" && echo "wpa_passphrase=$KEY"
}

mkdir -p "$R"
chmod 700 "$R"

case "$1" in
ap-on)
    SSID=$2
    KEY=$(head -n 1 "$3" 2>/dev/null)
    [ -n "$SSID" ] && [ ${#KEY} -ge 8 ] || { echo "ap-on: SSID or key missing"; exit 1; }
    mounted && umount "$C"
    umask 077
    hotspot_config "$4" "$5" > "$R/shim-hostapd.conf" && hotspot_config > "$R/own-radio.conf" || exit 1
    mount --bind "$R/shim-hostapd.conf" "$C" || exit 1
    # The chip doesn't always start the hotspot: wifimgr logs "BSS-START FAIL" or
    # "'BSS-START' command timed out" and unifi1 stays Managed, and a later try
    # can work with nothing changed (bench 2026-12-09: six tries failed, the
    # seventh worked in 2 s). So try again at once, off and on, rather than wait
    # for the phone to ask again a minute or two later.
    try=1
    while :; do
        t0=$(date +%s)
        $W.ApEnable > /dev/null 2>&1
        i=0
        while [ $i -lt 25 ] && ! { ap_master && ap_address; }; do
            [ $i -ge 3 ] && bss_failed "$t0" && break
            sleep 1
            i=$((i + 1))
        done
        if ap_master && ap_address; then
            msg="ap-on: $(ip -4 addr show unifi1 | grep -o 'inet [0-9.]*') (try $try, $(( $(date +%s) - t0 )) s$(ap_frequency))"
            echo "$msg"
            event "$msg"
            exit 0
        fi
        msg="ap-on: try $try: unifi1 got no address ($(( $(date +%s) - t0 )) s)"
        echo "$msg"
        event "$msg"
        wifimgr_lines $(( $(date +%s) - t0 + 2 )) | while IFS= read -r l; do event "  | $l"; done
        [ $try -ge $AP_TRIES ] && exit 1
        $W.ApDisable > /dev/null 2>&1
        sleep 3
        # CHANNEL or WIDTH may be what the chip refused: the last try goes without them
        # (into the same file: it is mounted)
        if [ $((try + 1)) -ge $AP_TRIES ] && ! cmp -s "$R/own-radio.conf" "$R/shim-hostapd.conf"; then
            cat "$R/own-radio.conf" > "$R/shim-hostapd.conf"
            event "ap-on: trying without CHANNEL and WIDTH"
        fi
        try=$((try + 1))
    done
    ;;
ap-off)
    $W.ApDisable > /dev/null 2>&1
    sleep 3
    mounted && umount "$C"
    rm -f "$R/shim-hostapd.conf" "$R/own-radio.conf"
    event "ap-off: hotspot off"
    exit 0
    ;;
ap-lost)
    # the hotspot went away without the daemon (wifimgr restarted, or the NAC's
    # own hotspot switch): only our config out of wifimgr's way, no ApDisable (a
    # hotspot there now is the NAC's own)
    mounted && umount "$C"
    rm -f "$R/shim-hostapd.conf" "$R/own-radio.conf"
    event "ap-lost: the hotspot was gone; our config taken out of wifimgr's way"
    exit 0
    ;;
event)
    shift
    event "$*"
    exit 0
    ;;
client-off)
    # A Disconnect alone lasts seconds: connman's AutoConnect brings the client
    # back, and it shares the radio with the hotspot again (2026-12-09: the
    # phone went quiet ~7 s into every session, "No PingResponse"). So the
    # saved networks lose AutoConnect until client-on (or client-restore).
    : > "$R/client.services"
    rm -f "$R/client.seen" "$R/client.offline"
    take_off client-off
    exit 0
    ;;
client-keep-off)
    [ -f "$R/client.services" ] || exit 0   # only between client-off and client-on
    take_off client-keep-off
    exit 0
    ;;
client-restore)
    # At boot: networks a client-off before the reboot left without AutoConnect
    # get it back (connman then joins them itself)
    give_back client-restore
    [ -f "$KEEP" ] && event "client-restore: not in range yet, client-check tries again: $(tr '\n' ' ' < "$KEEP")"
    exit 0
    ;;
client-on)
    [ -f "$R/client.services" ] || exit 0
    rc=0
    for s in $(cat "$R/client.services"); do
        autoconnect "$s" true
        i=0
        while [ $i -lt 6 ]; do
            $CM "$s" net.connman.Service.Connect > /dev/null 2>&1
            sleep 10
            case "$(service_state "$s")" in online|ready) break ;; esac
            i=$((i + 1))
        done
        st=$(service_state "$s")
        echo "client-on: $s $st"
        event "client-on: $s $st"
        case "$st" in online|ready) ;; *) rc=1 ;; esac
    done
    rm -f "$R/client.services" "$R/client.seen"
    give_back client-on   # again: a network connman hadn't listed above
    exit $rc
    ;;
client-check)
    # The NAC's own client with nothing to do for Android Auto (the daemon asks
    # every 5 minutes while idle): on a network, fine (0). Else a saved network
    # in range (connman lists only those in range, the best first): connect it
    # once; 0 when it came online, 1 when not. No saved network in range (the
    # usual case in a car): 2, nothing done. On the bench (2026-12-09) the
    # client stayed off its network for an hour without anyone noticing.
    # Someone may be changing the network on the NAC's screen (2026-12-29: a check
    # joined another one meanwhile). So the first check that finds the client off
    # only notes it in client.offline (2), and one that is connecting is left alone:
    # 2, or 1 when the check before found it off too, so a chip that never gets
    # through a join still counts for the reset.
    give_back client-check
    favorite=""
    connecting=0
    for s in $($CM / net.connman.Manager.GetServices 2>/dev/null |
               sed -n 's/.*object path "\(\/net\/connman\/service\/wifi_[^"]*\)".*/\1/p'); do
        case "$(service_state "$s")" in
        online|ready) rm -f "$R/client.offline"; exit 0 ;;
        association|configuration) connecting=1 ;;
        esac
        [ -z "$favorite" ] && $CM "$s" net.connman.Service.GetProperties 2>/dev/null |
            grep -A1 '"Favorite"' | grep -q 'boolean true' && favorite=$s
    done
    [ -f "$R/client.offline" ] || { : > "$R/client.offline"; exit 2; }
    [ $connecting = 0 ] || exit 1
    [ -n "$favorite" ] || exit 2
    $CM "$favorite" net.connman.Service.Connect > /dev/null 2>&1
    i=0
    while [ $i -lt 30 ]; do
        case "$(service_state "$favorite")" in online|ready) break ;; esac
        sleep 1; i=$((i + 1))
    done
    st=$(service_state "$favorite")
    event "client-check: not on a network; connected ${favorite##*/}: $st"
    # Off on a saved network: the next start would wait for this check again
    if autoconnect_is "$favorite" false && autoconnect "$favorite" true; then
        event "client-check: AutoConnect was off on ${favorite##*/}, back on"
    fi
    case "$st" in online|ready) rm -f "$R/client.offline"; exit 0 ;; esac
    exit 1
    ;;
*)
    echo "usage: $0 ap-on SSID KEYFILE [CHANNEL [WIDTH]] | ap-off | ap-lost | client-off | client-keep-off | client-on | client-restore | client-check | event TEXT"
    exit 2
    ;;
esac
