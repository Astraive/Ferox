#!/usr/bin/env bash
# Show that builds do not depend on each other, and that a build which fails leaves nothing behind.
#
#   tests/image/check_isolation.sh STORE IMAGE WORK
#
# STORE is the cache of a build that made IMAGE. WORK must not exist. Runs scripts/build-iso.sh with sudo, three times
# and without network: once to the end, once without one input, and once with a command that fails.
set -euo pipefail

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
store="${1:?store}" image="${2:?finished image}" work="${3:?work directory}"
mkdir -- "$work"

host_packages() { { dpkg-query --show; stat --format '%Y %s' /var/lib/dpkg/status; find /var/lib/pacman || true; } 2>/dev/null | sha256sum; }

# build NAME REPOSITORY: a fresh work directory with nothing but the acquired inputs in it.
build() {
    mkdir -- "$work/$1"
    sudo cp --archive --link -- "$store" "$work/$1/cache"
    [[ ! -v without ]] || sudo rm -- "$work/$1/cache/objects/$without"
    # shellcheck disable=SC2024  # the log belongs to the caller
    sudo unshare --net "$2/scripts/build-iso.sh" --offline --work "$work/$1" --output "$work/$1/output" >"$work/$1/log" 2>&1
}

stopped() {
    echo "$1: stopped with"
    grep -E '^(ERROR|build-iso): ' "$work/$1/log" || tail -n 5 "$work/$1/log"
    [[ -z "$(ls -A "$work/$1/output")" ]] || { echo "a failed build left a result" >&2; exit 1; }
    [[ "$(ls -A "$work/$1")" == $'cache\nlog\noutput' ]] || { echo "a failed build left its work" >&2; exit 1; }
}

before="$(host_packages)"

build again "$repo" || { tail -n 30 "$work/again/log"; exit 1; }
for file in packages.lock.json licenses.txt; do
    cmp -- "$image/$file" "$work/again/output/$file"
done
diff <(jq '{inputs, targets, tools, kernel}' "$image/build-receipt.json") \
    <(jq '{inputs, targets, tools, kernel}' "$work/again/output/build-receipt.json")
echo "two fresh directories: the same inputs, tools and packages"
jq -r '"image \(.image.sha256)"' "$image/build-receipt.json" "$work/again/output/build-receipt.json"
sudo rm -r -- "$work/again"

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
grep -q '==> Building the image' "$work/failing-command/log"

[[ "$(host_packages)" == "$before" ]] || { echo "a build changed the packages of this computer" >&2; exit 1; }
echo "the packages of this computer are unchanged"
