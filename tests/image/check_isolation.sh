#!/usr/bin/env bash
# Show that builds do not depend on each other, and that a build which fails leaves nothing behind.
#
#   tests/image/check_isolation.sh STORE IMAGE WORK
#
# STORE is the cache of a build that made IMAGE. WORK must not exist. Runs scripts/build-iso.sh with sudo and without
# network: to the end with another user's settings; without one input; with a command that fails; without a boot
# loader's entry; and killed while it assembles the image, then continued.
set -euo pipefail

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
store="${1:?store}" image="${2:?finished image}" work="${3:?work directory}"
mkdir -- "$work"

host_packages() { { dpkg-query --show; stat --format '%Y %s' /var/lib/dpkg/status; find /var/lib/pacman || true; } 2>/dev/null | sha256sum; }

# build NAME REPOSITORY: a fresh work directory with nothing but the acquired inputs in it.
settings=() options=()
build() {
    mkdir --parents -- "$work/$1"
    [[ -d "$work/$1/cache" ]] || sudo cp --archive --link -- "$store" "$work/$1/cache"
    [[ ! -v without ]] || sudo rm -- "$work/$1/cache/objects/$without"
    # shellcheck disable=SC2024  # the log belongs to the caller
    sudo unshare --net env "${settings[@]}" "$2/scripts/build-iso.sh" --offline "${options[@]}" --work "$work/$1" \
        --output "$work/$1-output" >>"$work/$1/log" 2>&1
}

no_result() {
    [[ -z "$(find "$work" -maxdepth 1 \( -name "$1-output" -o -name ".$1-output.part-*" \))" ]] \
        || { ls -A "$work" >&2; echo "a stopped build left a result, or a part of one" >&2; exit 1; }
}

stopped() {
    echo "$1: stopped with"
    grep -E '^(ERROR|build-iso): ' "$work/$1/log" || tail -n 5 "$work/$1/log"
    [[ "$(ls -A "$work/$1")" == $'cache\nlog' ]] || { ls -A "$work/$1" >&2; echo "a failed build left something" >&2; exit 1; }
    no_result "$1"
}

before="$(host_packages)"

# Another user's preferences must not reach the image. SOURCE_DATE_EPOCH would change every time in it.
# The clock is nine days ahead for the length of this build, so a date that is read from it shows, too. This computer is
# thrown away after the job; its services for the time would set the clock back too early.
readonly ahead=$((9 * 24 * 3600))
services=()
for name in chrony systemd-timesyncd; do
    if systemctl is-active --quiet "$name"; then sudo systemctl stop "$name"; services+=("$name"); fi
done
move_clock() { sudo date --set "@$(($(date +%s) + $1))" >/dev/null; }
clock_back() {
    move_clock "-$ahead"
    ((!${#services[@]})) || sudo systemctl start "${services[@]}"
}
trap clock_back EXIT
move_clock "$ahead"
settings=(HOME=/nonexistent LANG=tr_TR.UTF-8 LC_ALL=tr_TR.UTF-8 TZ=Asia/Tokyo TAR_OPTIONS=--mode=0777 SOURCE_DATE_EPOCH=1)
umask 077
build again "$repo" || { tail -n 30 "$work/again/log"; exit 1; }
umask 022
settings=()
trap - EXIT
clock_back
sudo chmod -R a+rX "$work/again-output"
python3 -B "$repo/scripts/image-contents.py" review "$work/again-output"
finished() { date --date "$(jq -r .finishedAt "$1/build-receipt.json")" +%s; }
(($(finished "$work/again-output") - $(finished "$image") > ahead)) || { echo "the clock was not ahead" >&2; exit 1; }
python3 -B "$repo/scripts/image-contents.py" compare "$image" "$work/again-output" --receipt "$work/ambient.json" \
    --clock-ahead "$ahead" \
    --criterion OSB-251/whole-image --situation "two job directories of one computer, the second with a clock nine days ahead, \
the time zone Asia/Tokyo, the language tr_TR, the umask 077 and other options for tar"
echo "two fresh directories, two users and two clocks: the same image"
sudo rm -r -- "$work/again" "$work/again-output"

without="$(jq -r '.packages[] | select(.target == "image" and .name == "zlib").digest | sub("^sha256:"; "")' \
    "$repo/image/inputs.lock.json")"
if build missing-input "$repo"; then echo "built without zlib" >&2; exit 1; fi
stopped missing-input
grep -q 'unavailable-object: zlib-.*image:core/zlib' "$work/missing-input/log"
unset without

# The first thing that mkarchiso does with a profile is to run this file.
cp --recursive -- "$repo" "$work/repository"
echo 'echo "ERROR: an injected failure"; false' >>"$work/repository/image/profile/profiledef.sh"
if build failing-command "$work/repository"; then echo "built with a command that fails" >&2; exit 1; fi
stopped failing-command
grep -q '==> Building the root' "$work/failing-command/log"

cp --recursive -- "$repo" "$work/without-entry"
rm -- "$work/without-entry/image/profile/syslinux/syslinux.cfg"
if build missing-loader-entry "$work/without-entry"; then echo "built without the BIOS loader's entry" >&2; exit 1; fi
stopped missing-loader-entry

# Killed while mkarchiso runs, the build has no chance to clean up. Its next run goes on after the prepared build system.
options=(--resume)
(sleep 5; until grep -qs 'Installing packages to' "$work/resumed/log"; do sleep 1; done
    sudo pkill --signal KILL --full "$work/resume[d]") &
if build resumed "$repo"; then echo "the build was not stopped" >&2; exit 1; fi
wait
no_result resumed
build resumed "$repo" || { tail -n 30 "$work/resumed/log"; exit 1; }
grep --fixed-strings 'going on after: inputs, prepare; not reused: build; next: build' "$work/resumed/log"
[[ "$(grep -c '^==> Preparing the build system' "$work/resumed/log")" == 1 ]]
if python3 -B "$repo/scripts/image-contents.py" compare "$image" "$work/resumed-output"; then
    echo "a continued build passed as a clean one" >&2; exit 1
fi
echo "a stopped build went on after its last whole stage, and does not count as a clean build"

[[ "$(host_packages)" == "$before" ]] || { echo "a build changed the packages of this computer" >&2; exit 1; }
echo "the packages of this computer are unchanged"
