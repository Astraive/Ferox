#!/usr/bin/env bash
# Build the Ferox live ISO from exactly the files that image/inputs.lock.json names.
#
#   sudo scripts/build-iso.sh --output DIR [--work DIR] [--offline]
#
# DIR receives the ISO, SHA256SUMS, packages.lock.json, licenses.txt and build-receipt.json, and only when
# every check has passed. Nothing falls back to another version, mirror or an unsigned file.
#
# The build runs in a chroot of Arch's own signed bootstrap system, so any x86_64 Linux host will do.
# The network is used only to fill WORK/cache; --offline needs all of it there from an earlier run.
set -euo pipefail
umask 022

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
readonly repo
readonly iso=ferox-0.1.0-alpha.1-x86_64.iso
readonly label=FEROX_010A1

output='' work='' offline=0 temporary_work='' run='' inputs=''

die() { printf 'build-iso: %s\n' "$*" >&2; exit 1; }
step() { printf '\n==> %s\n' "$*"; }
usage() { sed -n '2,10s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"; }
records() { python3 -I -B "$repo/image/build_records.py" "$@"; }
tool() { python3 -I -B "$repo/scripts/$1.py" "${@:2}"; }

# Everything is mounted in a private namespace (see stage), so nothing can still be mounted
# here. Check it all the same: deleting through a leftover bind mount would reach the host.
remove_tree() {
    local tree="$1"
    [[ -n "$tree" && -d "$tree" && ! -L "$tree" ]] || return 0
    if awk -v tree="$tree" '$5 == tree || index($5, tree "/") == 1 { found = 1 } END { exit !found }' \
        /proc/self/mountinfo; then
        echo "build-iso: something is still mounted in $tree; leaving it alone" >&2
        return 0
    fi
    rm -rf --one-file-system -- "$tree"
}

# shellcheck disable=SC2329  # called by the trap
cleanup() {
    remove_tree "$run"
    remove_tree "$temporary_work"
}

# stage NAME: check the inputs once more, then run one stage of image/chroot-build.sh in the build
# root, without network. The mounts and processes live in their own namespaces and vanish with the
# stage. The packages are read-only there, because they can be the very files of WORK/cache.
stage() {
    tool admit-image-inputs check "$inputs"
    # shellcheck disable=SC2016  # expanded by the inner shell
    unshare --mount --pid --fork --kill-child --uts --ipc --net -- bash -euo pipefail -c '
        root=$1 packages=$2 epoch=$3 stage=$4
        mount --bind "$root" "$root"
        mount -t proc -o nosuid,nodev,noexec proc "$root/proc"
        mount -t sysfs -o nosuid,nodev,noexec,ro sysfs "$root/sys"
        mount --rbind /dev "$root/dev"
        mount -t tmpfs -o nosuid,nodev,mode=0755 run "$root/run"
        mount -t tmpfs -o nosuid,nodev,mode=1777 tmp "$root/tmp"
        mkdir -p "$root/var/cache/pacman/pkg"
        mount --bind "$packages" "$root/var/cache/pacman/pkg"
        mount -o remount,bind,ro "$root/var/cache/pacman/pkg"
        exec chroot "$root" /usr/bin/env -i PATH=/usr/bin HOME=/root LANG=C.UTF-8 TERM=dumb \
            SOURCE_DATE_EPOCH="$epoch" /bin/bash /srv/ferox/chroot-build.sh "$stage"
    ' stage "$root" "$inputs/packages" "$epoch" "$1"
}

while (($#)); do
    case "$1" in
        --output) output="${2:?--output needs a directory}"; shift 2 ;;
        --work) work="${2:?--work needs a directory}"; shift 2 ;;
        --offline) offline=1; shift ;;
        -h | --help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done
[[ -n "$output" ]] || { usage >&2; exit 2; }
((EUID == 0)) || die "needs root, for chroot and file ownership"
[[ "$(uname -m)" == x86_64 ]] || die "needs an x86_64 host"
((!offline)) || [[ -n "$work" ]] || die "--offline needs --work with the cache of an earlier build"
for name in awk blkid gpg python3 sha256sum tar unshare zstd; do
    command -v "$name" >/dev/null || die "$name is missing"
done
[[ -f "$repo/image/profile/airootfs/usr/local/bin/ferox-install" ]] || die "the profile has no installer"

trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir -p -- "$output"
output="$(cd -- "$output" && pwd -P)"
for file in "$iso" SHA256SUMS packages.lock.json licenses.txt build-receipt.json; do
    [[ ! -e "$output/$file" ]] || die "$output/$file already exists; an old result must not pass for a new one"
done
if [[ -z "$work" ]]; then
    work="$(mktemp -d /var/tmp/ferox-build.XXXXXXXX)"
    temporary_work="$work"
fi
mkdir -p -- "$work"
work="$(cd -- "$work" && pwd -P)"
cache="$work/cache"
run="$(mktemp -d "$work/run.XXXXXXXX")"

snapshot="$(records get snapshot.date)"
epoch="$(date --utc --date="$snapshot" +%s)"
export SOURCE_DATE_EPOCH="$epoch"

step "Planning the image"
tool check-image plan >"$run/plan.json"
records check-recipe
echo "the recipe is the locked one, and every boot mode is an approved target"

step "Acquiring the locked inputs of $snapshot"
acquire=(--store "$cache" --report "$run/acquisition.json")
((!offline)) || acquire+=(--offline)
tool acquire-image-inputs "${acquire[@]}"

step "Verifying the inputs"
inputs="$run/inputs"
tool admit-image-inputs admit --store "$cache" --output "$inputs" 2>"$run/admission.log" \
    || { grep -v '^verified: ' "$run/admission.log" >&2; exit 1; }
# No program for another processor, before anything is unpacked or assembled.
for target in build image; do
    tool check-image packages --target "$target" --cache "$inputs/packages"
done
tool check-early-boot plan --packages "$inputs/packages" >"$run/early-boot-plan.json"
echo "the kernel and its early modules can open the medium and the root"

step "Preparing the build system"
bootstrap="$(records get bootstrap.url)"
bootstrap="$inputs/artifacts/${bootstrap##*/}"
tar --extract --zstd --file "$bootstrap" --directory "$run" --numeric-owner --xattrs --xattrs-include='*.*' root.x86_64
root="$run/root.x86_64"
mkdir -p "$root/srv/ferox"
cp -R -- "$inputs/index" "$root/srv/ferox/index"
cp -a -- "$repo/image/profile" "$root/srv/ferox/profile"
cp -- "$repo/image/chroot-build.sh" "$root/srv/ferox/"
chown -R root:root "$root/srv/ferox"
stage prepare
tool check-image root --root "$root"
# The bootstrap system was brought to the snapshot too, so this covers its packages as well.
records check-environment "$root"
echo "the build system has exactly the locked packages"
tool check-image tools --use image --root "$root" | tee "$run/tools.json"

step "Building the image"
stage build

step "Checking the result"
result="$root/srv/ferox"
[[ -f "$result/out/$iso" ]] || die "mkarchiso did not produce $iso"
[[ "$(blkid --probe --match-tag LABEL --output value "$result/out/$iso")" == "$label" ]] || die "the ISO label is not $label"
records check-root "$result/work/x86_64/airootfs"
tool check-early-boot image --root "$result/work/x86_64/airootfs" --payload "$result/work/iso/ferox/x86_64/airootfs.sfs" \
    --initramfs "$result/work/iso/ferox/boot/x86_64/initramfs-linux.img" >"$run/early-boot.json"
echo "the initramfs has all that the start needs, and nothing without a reason"
publish="$run/publish"
mkdir "$publish"
mv -- "$result/out/$iso" "$publish/"
records lock --indexes "$inputs/index" --cache "$inputs/packages" \
    --image-list "$result/work/iso/ferox/pkglist.x86_64.txt" --environment-list "$result/environment.txt" \
    --output "$publish/packages.lock.json"
records licenses "$result/work/x86_64/airootfs" --lock "$publish/packages.lock.json" --output "$publish/licenses.txt"
# The checkout usually belongs to another user than root, which git refuses by default.
git_repo=(git -c "safe.directory=$repo" -C "$repo")
revision="$("${git_repo[@]}" rev-parse HEAD 2>/dev/null || true)"
modified=no
[[ -n "$revision" && -z "$("${git_repo[@]}" status --porcelain -- image scripts)" ]] || modified=yes
records receipt --iso "$publish/$iso" --lock "$publish/packages.lock.json" --label "$label" --epoch "$epoch" \
    --admission "$inputs/admission.json" --plan "$run/plan.json" --tools "$run/tools.json" \
    --revision "$revision" --modified "$modified" --output "$publish/build-receipt.json"
(cd -- "$publish" && sha256sum -- "$iso" packages.lock.json licenses.txt build-receipt.json >SHA256SUMS)
mv -- "$publish"/* "$output/"

step "Done"
cat -- "$output/SHA256SUMS"
