# shellcheck shell=sh
# Says after the login when the boot menu has started a snapshot.
case "$-" in
    *i*)
        ferox_snapshot="$(tr ' ' '\n' </proc/cmdline | sed -n 's/^ferox\.snapshot=//p')"
        if [ -n "$ferox_snapshot" ]; then
            echo "This is the snapshot $ferox_snapshot, started for this time only. Changes outside /home and /var/log are"
            echo "gone after the restart. To make it the current system: sudo ferox-restore --snapshot $ferox_snapshot --restore"
        fi
        unset ferox_snapshot ;;
esac
