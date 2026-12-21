#!/bin/sh
# One-time setup: installs the USB updater, the boot runner and the apps, then
# hands over to the updater, which does every later update. Called by the
# handoff loader from the extracted setup archive, not from the pen drive.
# Contract: docs/development/PC_FREE_SETUP.md. BusyBox 1.21.1 sh; LF only.

D=${0%/*}
[ "$D" = "$0" ] && D=.
CUSTOM=${CUSTOM:-/Data/mnt-wt/custom}
STATE=${STATE:-/tmp}
LOGDIR=${LOGDIR:-/tmp/nac-custom}
NAC_SETUP_DRIVE=${NAC_SETUP_DRIVE:-}
ROOTFS=${ROOTFS:-}
SELF=$CUSTOM/start.d/40-usbupdate.sh
PIDFILE=$STATE/nac-usbupdate.pid
LOG=$LOGDIR/40-usbupdate.log
UNIT=nac-custom.service
RESULT_NAME=nac-update-result.txt
if [ -z "${NAC_SETUP_VERSION:-}" ] && [ -f "$D/VERSION" ]; then
    NAC_SETUP_VERSION=$(tr -d '\r\n' < "$D/VERSION")
    export NAC_SETUP_VERSION
fi

mkdir -p "$CUSTOM/start.d" "$CUSTOM/apps" "$CUSTOM/var" "$LOGDIR" "$STATE" || exit 1

# The updater is the permanent owner of the drive format. Put it in place
# atomically (a running sh keeps reading the old open file), then hand over.
if [ ! -f "$D/updater.sh" ] || ! sh -n "$D/updater.sh" 2>/dev/null; then
    echo "setup: updater.sh is missing or damaged"
    exit 1
fi
if ! CUSTOM=$CUSTOM STATE=$STATE sh "$D/updater.sh" --selftest; then
    echo "setup: the updater failed its self-test"
    exit 1
fi
if [ -f "$SELF" ] && ! cmp -s "$SELF" "$D/updater.sh"; then
    cp "$SELF" "$SELF.old" 2>/dev/null || { echo "setup: cannot back up the old updater"; exit 1; }
fi
cp "$D/updater.sh" "$SELF.tmp" && chmod 755 "$SELF.tmp" && mv -f "$SELF.tmp" "$SELF" || {
    echo "setup: cannot install the updater"
    exit 1
}
mkdir -p "$CUSTOM/apps/usbupdate" || exit 1
printf '%s\n' start.d/40-usbupdate.sh > "$CUSTOM/apps/usbupdate/FILES" || exit 1
echo "${NAC_SETUP_VERSION:-manager}" > "$CUSTOM/apps/usbupdate/VERSION" || exit 1

# Install the custom boot runner without throwing away an existing custom one.
# The runner is shared by all custom start.d services, not only this updater.
if [ ! -f "$D/boot/start.sh" ]; then
    echo "setup: boot/start.sh is missing"
    exit 1
fi
if [ ! -f "$CUSTOM/start.sh" ]; then
    cp "$D/boot/start.sh" "$CUSTOM/start.sh.tmp" && chmod 755 "$CUSTOM/start.sh.tmp" &&
        mv -f "$CUSTOM/start.sh.tmp" "$CUSTOM/start.sh" || {
        echo "setup: cannot install the boot runner"
        exit 1
    }
elif ! grep -q '# nac-custom runner' "$CUSTOM/start.sh"; then
    # Same rule as the manager's permanent-SSH install: keep the old program
    # as an ordinary start.d script, then use the runner so it still starts.
    cp "$D/boot/start.sh" "$CUSTOM/start.sh.tmp" || exit 1
    chmod 755 "$CUSTOM/start.sh.tmp" || exit 1
    if [ -f "$CUSTOM/start.d/10-start.sh" ]; then
        echo "setup: both start.sh and start.d/10-start.sh exist; not replacing start.sh"
        rm -f "$CUSTOM/start.sh.tmp"
        exit 1
    fi
    mv "$CUSTOM/start.sh" "$CUSTOM/start.d/10-start.sh" || exit 1
    mv "$CUSTOM/start.sh.tmp" "$CUSTOM/start.sh" || exit 1
fi

# Install the boot hook. On the real NAC this is the one small write to the
# root filesystem: remount read-write only while replacing the unit, then put
# it back read-only. ROOTFS and MOUNT_ROOT are overridable for the bench tests.
if [ -n "$ROOTFS" ]; then
    UNIT_DIR=$ROOTFS/etc/systemd/system
    WANTS_DIR=$UNIT_DIR/lazy.target.wants
    UNIT=$UNIT_DIR/nac-custom.service
    WANTS=$WANTS_DIR/nac-custom.service
    mkdir -p "$UNIT_DIR" "$WANTS_DIR" || exit 1
    if ! cmp -s "$D/boot/nac-custom.service" "$UNIT" 2>/dev/null; then
        cp "$D/boot/nac-custom.service" "$UNIT.tmp" && chmod 644 "$UNIT.tmp" &&
            mv -f "$UNIT.tmp" "$UNIT" || exit 1
    fi
    ln -sf "$UNIT" "$WANTS" || exit 1
else
    UNIT_DIR=/etc/systemd/system
    WANTS_DIR=$UNIT_DIR/lazy.target.wants
    UNIT=$UNIT_DIR/nac-custom.service
    WANTS=$WANTS_DIR/nac-custom.service
    if ! cmp -s "$D/boot/nac-custom.service" "$UNIT" 2>/dev/null || [ ! -L "$WANTS" ]; then
        mount -o remount,rw / || { echo "setup: cannot remount / read-write for the boot hook"; exit 1; }
        if ! { cp "$D/boot/nac-custom.service" "$UNIT.tmp" && chmod 644 "$UNIT.tmp" &&
                mv -f "$UNIT.tmp" "$UNIT" && ln -sf "$UNIT" "$WANTS"; }; then
            sync
            mount -o remount,ro / 2>/dev/null
            echo "setup: cannot install the boot hook"
            exit 1
        fi
        sync
        mount -o remount,ro / 2>/dev/null || echo "setup: warning: / did not go back read-only"
    fi
    command -v systemctl >/dev/null 2>&1 && systemctl daemon-reload >/dev/null 2>&1
fi

# Start the permanent loop detached from both run.sh and the loader's shell.
start_updater() {
    ( setsid sh "$SELF" > "$LOG" 2>&1 < /dev/null & )
    sleep 1
    newpid=$(cat "$PIDFILE" 2>/dev/null)
    [ -n "$newpid" ] && grep -q 40-usbupdate "/proc/$newpid/cmdline" 2>/dev/null
}

# An updater from before this setup may be running. Stop only its loop (the
# pidfile and command line are checked).
was_running=
if [ -f "$PIDFILE" ]; then
    oldpid=$(cat "$PIDFILE" 2>/dev/null)
    if [ -n "$oldpid" ] && grep -q 40-usbupdate "/proc/$oldpid/cmdline" 2>/dev/null; then
        was_running=1
        kill "$oldpid" 2>/dev/null
        i=0
        while [ $i -lt 10 ] && kill -0 "$oldpid" 2>/dev/null; do sleep 0.2; i=$((i + 1)); done
    fi
    rm -f "$PIDFILE" "$STATE/nac-usbupdate-manager.pid" "$STATE/nac-usbupdate-release2.pid"
fi

# The installed updater owns package installation, app records, settings
# merging and service restarts. Run one explicit setup pass (not a media scan).
sh "$SELF" --apply-setup "$D" >> "$LOGDIR/setup.log" 2>&1
rc=$?
if [ -f "$D/nac-update-result.txt" ]; then
    cat "$D/nac-update-result.txt" >> "$LOGDIR/setup-result.log" 2>/dev/null
fi
if [ $rc -ne 0 ]; then
    echo "setup: applying the bundle failed (updater exit $rc)"
    # don't leave a NAC that had an updater without one until the next boot
    [ -n "$was_running" ] && start_updater
    exit $rc
fi
if ! start_updater; then
    echo "setup: the updater did not stay running"
    exit 1
fi

# The loader requires this second, explicit confirmation in addition to our
# exit status. Nothing is retired before the permanent updater is really up.
: > "$D/retire"

# Publish the report on the stick when possible. It is only a convenience:
# the same report is in CUSTOM/update.log, and a write-protected stick is not
# a reason to leave the loader running after a successful takeover.
if [ -n "$NAC_SETUP_DRIVE" ] && [ -f "$D/nac-update-result.txt" ]; then
    rw=
    mount -o remount,rw "$NAC_SETUP_DRIVE" 2>/dev/null && rw=1
    cp "$D/nac-update-result.txt" "$NAC_SETUP_DRIVE/$RESULT_NAME.tmp" 2>/dev/null &&
        mv -f "$NAC_SETUP_DRIVE/$RESULT_NAME.tmp" "$NAC_SETUP_DRIVE/$RESULT_NAME" 2>/dev/null
    sync
    [ -n "$rw" ] && mount -o remount,ro "$NAC_SETUP_DRIVE" 2>/dev/null
fi
exit 0
