#!/usr/bin/env bash
# Build the Ferox live ISO from exactly the files that image/inputs.lock.json names.
#
#   sudo scripts/build-iso.sh --output DIR [--work DIR] [--offline] [--resume]
#
# DIR must not exist. It appears when every check has passed, with the ISO, SHA256SUMS, packages.lock.json,
# licenses.txt, contents.json.gz and build-receipt.json in it. Nothing falls back to another version, mirror or an
# unsigned file.
#
# The build runs in a chroot of Arch's own signed bootstrap system, so any x86_64 Linux host will do.
# The network is used only to fill WORK/cache; --offline needs all of it there from an earlier run.
# --resume keeps the work of a build that stops, and goes on after its last whole stage when nothing has changed.
set -euo pipefail
umask 022

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
readonly repo
readonly iso=ferox-0.1.0-alpha.1-x86_64.iso
readonly label=FEROX_010A1

output='' work='' offline=0 resume=0 temporary_work='' job='' part=''

die() { printf 'build-iso: %s\n' "$*" >&2; exit 1; }
step() { printf '\n==> %s\n' "$*"; }
usage() { sed -n '2,13s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"; }
records() { python3 -I -B "$repo/image/build_records.py" "$@"; }
tool() { python3 -I -B "$repo/scripts/$1.py" "${@:2}"; }

# Start again with only the settings of image/build-environment.json. The process keeps its number.
if [[ "${FEROX_BUILD-}" != "$$" ]]; then
    mapfile -d '' -t settings < <(tool build-job environment host)
    wait "$!" || die "there is no declared environment"
    exec env -i "${settings[@]}" FEROX_BUILD="$$" bash -- "${BASH_SOURCE[0]}" "$@"
fi
unset FEROX_BUILD

# Everything is mounted in a private namespace (see stage), so nothing can still be mounted
# here. Check it all the same: deleting through a leftover bind mount would reach the host.
remove_tree() {
    local tree="$1"
    [[ -n "$tree" && -d "$tree" && ! -L "$tree" ]] || return 0
    # The kernel writes blanks and backslashes of a path as octal numbers.
    local place="${tree//\\/\\134}"
    place="${place// /\\040}" place="${place//$'\t'/\\011}" place="${place//$'\n'/\\012}"
    if place="$place" awk '$5 == ENVIRON["place"] || index($5, ENVIRON["place"] "/") == 1 { found = 1 }
        END { exit !found }' /proc/self/mountinfo; then
        echo "build-iso: something is still mounted in $tree; leaving it alone" >&2
        return 0
    fi
    rm -rf --one-file-system -- "$tree"
}

# shellcheck disable=SC2329  # called by the trap
cleanup() {
    ((resume)) || remove_tree "$job"
    remove_tree "$part"
    remove_tree "$temporary_work"
}

# stage NAME: check the inputs once more, then run one stage of image/chroot-build.sh in the build
# root, without network. The mounts and processes live in their own namespaces and vanish with the
# stage. The packages are read-only there, because they can be the very files of WORK/cache. After
# prepare, a stage gets the prepared root read-only as well, and a directory of its own to write in.
stage() {
    local settings
    tool admit-image-inputs check "$inputs"
    mapfile -d '' -t settings < <(tool build-job environment stage)
    wait "$!" || die "there is no declared environment for the $1 stage"
    # shellcheck disable=SC2016  # expanded by the inner shell
    unshare --mount --pid --fork --kill-child --uts --ipc --net -- bash -euo pipefail -c '
        root=$1 packages=$2 build=$3 stage=$4
        shift 4
        mount --bind "$root" "$root"
        mount -t proc -o nosuid,nodev,noexec proc "$root/proc"
        mount -t sysfs -o nosuid,nodev,noexec,ro sysfs "$root/sys"
        mount --rbind /dev "$root/dev"
        mount -t tmpfs -o nosuid,nodev,mode=0755 run "$root/run"
        mount -t tmpfs -o nosuid,nodev,mode=1777 tmp "$root/tmp"
        mount --bind "$packages" "$root/var/cache/pacman/pkg"
        mount -o remount,bind,ro "$root/var/cache/pacman/pkg"
        if [[ "$stage" != prepare ]]; then
            mount --bind "$build" "$root/srv/ferox/build"
            mount -o remount,bind,ro "$root"
        fi
        exec chroot "$root" /usr/bin/env -i "$@" /bin/bash /srv/ferox/chroot-build.sh "$stage"
    ' stage "$root" "$inputs/packages" "$job/build" "$1" "${settings[@]}"
}

# whole NAME: a stopped build got past this stage, and what it made is unchanged.
whole() { [[ " $completed " == *" $1 "* ]]; }

while (($#)); do
    case "$1" in
        --output) output="${2:?--output needs a directory}"; shift 2 ;;
        --work) work="${2:?--work needs a directory}"; shift 2 ;;
        --offline) offline=1; shift ;;
        --resume) resume=1; shift ;;
        -h | --help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done
[[ -n "$output" ]] || { usage >&2; exit 2; }
((EUID == 0)) || die "needs root, for chroot and file ownership"
[[ "$(uname -m)" == x86_64 ]] || die "needs an x86_64 host"
((!offline)) || [[ -n "$work" ]] || die "--offline needs --work with the cache of an earlier build"
((!resume)) || [[ -n "$work" ]] || die "--resume needs --work with what the stopped build left"
for name in awk blkid flock gpg python3 sha256sum tar unshare zstd; do
    command -v "$name" >/dev/null || die "$name is missing"
done
[[ -f "$repo/image/profile/airootfs/usr/local/bin/ferox-install" ]] || die "the profile has no installer"

trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ -z "$work" ]]; then
    work="$(mktemp -d /var/tmp/ferox-build.XXXXXXXX)"
    temporary_work="$work"
fi

step "Planning the image"
plan="$(tool check-image plan)"
records check-recipe
echo "the recipe is the locked one, and every boot mode is an approved target"

step "Checking the workspace"
options=()
((!resume)) || options=(--resume)
tool build-job preflight --work "$work" --output "$output" "${options[@]}"
work="$(cd -- "$work" && pwd -P)"
cache="$work/cache"
if ((resume)); then
    exec {turn}>"$work/resume.lock"
    flock --nonblock "$turn" || die "another build with --resume uses $work"
fi
opened="$(tool build-job open --work "$work" --output "$output" "${options[@]}")"  # the directory, then the stages that are whole
job="${opened%%$'\n'*}"
completed=''
[[ "$opened" != *$'\n'* ]] || completed="${opened#*$'\n'}"
printf '%s\n' "$plan" >"$job/plan.json"
epoch="$(tool build-job environment stage | sed -z -n 's/^SOURCE_DATE_EPOCH=//p' | tr -d '\0')"
snapshot="$(records get snapshot.date)"
inputs="$job/inputs"
root="$job/root"
result="$job/build"

if ! whole inputs; then
    step "Acquiring the locked inputs of $snapshot"
    acquire=(--store "$cache" --report "$job/acquisition.json")
    ((!offline)) || acquire+=(--offline)
    tool acquire-image-inputs "${acquire[@]}"

    step "Verifying the inputs"
    tool admit-image-inputs admit --store "$cache" --output "$inputs" 2>"$job/admission.log" \
        || { grep -v '^verified: ' "$job/admission.log" >&2; exit 1; }
    # No program for another processor, before anything is unpacked or assembled.
    for target in build image; do
        tool check-image packages --target "$target" --cache "$inputs/packages"
    done
    tool check-early-boot plan --packages "$inputs/packages" >"$job/early-boot-plan.json"
    echo "the kernel and its early modules can open the medium and the root"
    tool image-root plan --packages "$inputs/packages" --output "$job/root-plan.json"
    tool build-job complete "$job" inputs
fi

if ! whole prepare; then
    step "Preparing the build system"
    bootstrap="$(records get bootstrap.url)"
    mkdir "$root"
    tar --extract --zstd --file "$inputs/artifacts/${bootstrap##*/}" --directory "$root" --strip-components 1 \
        --numeric-owner --xattrs --xattrs-include='*.*' root.x86_64
    mkdir -p "$root/srv/ferox/build" "$root/var/cache/pacman/pkg"
    tool build-job place "$inputs/index" "$root/srv/ferox/index"
    tool build-job place "$repo/image/profile" "$root/srv/ferox/profile"
    tool build-job place "$repo/image/chroot-build.sh" "$root/srv/ferox/chroot-build.sh"
    tool image-medium identify --job "$job" --epoch "$epoch" --profile "$root/srv/ferox/profile" >"$root/srv/ferox/medium-identity"
    stage prepare
    tool check-image root --root "$root"
    # The bootstrap system was brought to the snapshot too, so this covers its packages as well.
    records check-environment "$root"
    echo "the build system has exactly the locked packages"
    tool check-image tools --use image --root "$root" | tee "$job/tools.json"
    tool build-job complete "$job" prepare
fi

iso_tree="$result/work/iso"
airootfs="$result/work/x86_64/airootfs"
if ! whole build; then
    step "Building the root"
    mkdir "$result"
    stage root

    step "Reviewing the root"
    records check-root "$airootfs"
    tool image-root review "$airootfs" --plan "$job/root-plan.json" --log "$result/root.log" --epoch "$epoch" \
        --ledger "$result/root-ledger.json" --frozen "$result/frozen.json.gz"
    tool image-root start "$airootfs"

    step "Packing the root"
    stage payload
    tool image-root packed "$airootfs" --frozen "$result/frozen.json.gz" --unpacked "$result/unpacked" \
        --packed "$iso_tree/ferox/x86_64/airootfs.sfs" --options "$result/mksquashfs-options.txt" \
        --arguments "$result/mksquashfs.arguments" --output "$result/payload.json"
    tool check-early-boot image --root "$airootfs" --payload "$iso_tree/ferox/x86_64/airootfs.sfs" \
        --initramfs "$iso_tree/ferox/boot/x86_64/initramfs-linux.img" >"$job/early-boot.json"
    echo "the initramfs has all that the start needs, and nothing without a reason"

    step "Writing the medium"
    tool image-medium plan "$iso_tree" --partition "$result/partition" --image "$result/work/efiboot.img" \
        --blocks "$(<"$result/blocks.txt")" --job "$job"
    tool image-medium ready "$iso_tree" --partition "$result/partition" --job "$job"
    stage medium
    tool build-job complete "$job" build
fi

step "Checking the result"
echo "used: $(du --summarize --block-size=M "$inputs" "$root" "$result"/{work,out,unpacked} | awk '{ n = split($2, part, "/"); printf "%s %s, ", part[n], $1 }')"
[[ -f "$result/out/$iso" ]] || die "the medium stage did not write $iso"
[[ "$(blkid --probe --match-tag LABEL --output value "$result/out/$iso")" == "$label" ]] || die "the ISO label is not $label"
tool image-medium finished "$result/out/$iso" "$iso_tree" --image "$result/work/efiboot.img" --job "$job"
tool check-image iso "$result/out/$iso" >"$job/boot-paths.json"
echo "both boot loaders lead to the same kernel, initramfs and root"
part="$(tool build-job staged "$output")"
# It is beside the output, so on the same disk. A full disk or a stop here leaves no result.
tool image-contents describe --iso "$result/out/$iso" --frozen "$result/frozen.json.gz" --ledger "$result/root-ledger.json" \
    --packed "$iso_tree/ferox/x86_64/airootfs.sfs" --unpacked "$result/unpacked" --epoch "$epoch" --output "$part/contents.json.gz"
cp --reflink=auto -- "$result/out/$iso" "$part/"
records lock --indexes "$inputs/index" --cache "$inputs/packages" \
    --image-list "$iso_tree/ferox/pkglist.x86_64.txt" --environment-list "$result/environment.txt" \
    --output "$part/packages.lock.json"
records licenses "$airootfs" --lock "$part/packages.lock.json" --output "$part/licenses.txt"
# The checkout usually belongs to another user than root, which git refuses by default.
git_repo=(git -c "safe.directory=$repo" -C "$repo")
revision="$("${git_repo[@]}" rev-parse HEAD 2>/dev/null || true)"
modified=no
[[ -n "$revision" && -z "$("${git_repo[@]}" status --porcelain -- image scripts)" ]] || modified=yes
records receipt --iso "$part/$iso" --lock "$part/packages.lock.json" --contents "$part/contents.json.gz" \
    --label "$label" --epoch "$epoch" --job "$job" --revision "$revision" --modified "$modified" \
    --output "$part/build-receipt.json"
(cd -- "$part" && sha256sum -- "$iso" packages.lock.json licenses.txt contents.json.gz build-receipt.json >SHA256SUMS)
tool build-job promote "$part" "$output"
part=''
((!resume)) || remove_tree "$job"

step "Done"
cat -- "$output/SHA256SUMS"
