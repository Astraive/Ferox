#!/usr/bin/env bash
# Build the Ferox live ISO from the inputs pinned in image/inputs.json.
#
#   sudo scripts/build-iso.sh --output DIR [--work DIR] [--offline]
#
# DIR receives the ISO, SHA256SUMS, packages.lock.json, licenses.txt and build-receipt.json, and only when
# every check has passed. Nothing falls back to another version, mirror or an unsigned file.
#
# The build runs in a chroot of Arch's own signed bootstrap system, so any x86_64 Linux host
# will do. Downloads stay in WORK/cache; --offline needs them there from an earlier run.
set -euo pipefail
umask 022

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
readonly repo
readonly iso=ferox-0.1.0-alpha.1-x86_64.iso
readonly label=FEROX_010A1

output='' work='' offline=0 temporary_work='' run=''

die() { printf 'build-iso: %s\n' "$*" >&2; exit 1; }
step() { printf '\n==> %s\n' "$*"; }
usage() { sed -n '2,10s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"; }
records() { python3 -I -B "$repo/image/build_records.py" "$@"; }
digest() { sha256sum -- "$1" | cut -d' ' -f1; }

# Everything is mounted in a private namespace (see in_root), so nothing can still be mounted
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

# fetch URL FILE: keep an existing file, since each caller verifies it either way.
fetch() {
    [[ ! -f "$2" ]] || return 0
    ((!offline)) || die "--offline, but ${2##*/} is not in $work/cache"
    echo "fetching $1"
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
        --connect-timeout 30 --retry 5 --retry-all-errors --output "$2.part" -- "$1"
    mv -- "$2.part" "$2"
}

# in_root host|none STAGE: run one stage of image/chroot-build.sh in the build root. The
# mounts and processes live in their own namespaces and vanish with the stage.
in_root() {
    local -a namespaces=(--mount --pid --fork --kill-child --uts --ipc)
    [[ "$1" == host ]] || namespaces+=(--net)
    # shellcheck disable=SC2016  # expanded by the inner shell
    unshare "${namespaces[@]}" -- bash -euo pipefail -c '
        root=$1 cache=$2 epoch=$3 stage=$4
        mount --bind "$root" "$root"
        mount -t proc -o nosuid,nodev,noexec proc "$root/proc"
        mount -t sysfs -o nosuid,nodev,noexec,ro sysfs "$root/sys"
        mount --rbind /dev "$root/dev"
        mount -t tmpfs -o nosuid,nodev,mode=0755 run "$root/run"
        mount -t tmpfs -o nosuid,nodev,mode=1777 tmp "$root/tmp"
        mkdir -p "$root/var/cache/pacman/pkg"
        mount --bind "$cache" "$root/var/cache/pacman/pkg"
        exec chroot "$root" /usr/bin/env -i PATH=/usr/bin HOME=/root LANG=C.UTF-8 TERM=dumb \
            SOURCE_DATE_EPOCH="$epoch" /bin/bash /srv/ferox/chroot-build.sh "$stage"
    ' in-root "$root" "$cache/packages" "$epoch" "$2"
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
for tool in awk blkid curl gpg python3 sha256sum tar unshare zstd; do
    command -v "$tool" >/dev/null || die "$tool is missing"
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
mkdir -p -- "$cache/index" "$cache/bootstrap" "$cache/packages"
run="$(mktemp -d "$work/run.XXXXXXXX")"

snapshot="$(records get snapshot.date)"
epoch="$(date --utc --date="$snapshot" +%s)"
export SOURCE_DATE_EPOCH="$epoch"

step "Verifying the package indexes of $snapshot"
mkdir "$run/index"
for number in 0 1; do
    repository="$(records get "snapshot.indexes.$number.repository")"
    expected="$(records get "snapshot.indexes.$number.sha256")"
    # The digest in the name keeps the cache usable across a change of snapshot.
    file="$cache/index/$repository-$expected.db"
    fetch "$(records get "snapshot.indexes.$number.url")" "$file"
    [[ "$(digest "$file")" == "$expected" ]] || die "$repository index does not match its pin; delete $file to retry"
    cp -- "$file" "$run/index/$repository.db"
    echo "$repository.db  $expected"
done

step "Verifying the Arch bootstrap system"
bootstrap_url="$(records get bootstrap.url)"
fingerprint="$(records get bootstrap.signingKeyFingerprint)"
bootstrap="$cache/bootstrap/${bootstrap_url##*/}"
fetch "$bootstrap_url" "$bootstrap"
fetch "$(records get bootstrap.signatureUrl)" "$bootstrap.sig"
keyring=''
# Debian and Ubuntu's archlinux-keyring package, then Arch's own.
for candidate in /usr/share/keyrings/archlinux.gpg /usr/share/pacman/keyrings/archlinux.gpg; do
    [[ ! -f "$candidate" ]] || { keyring="$candidate"; break; }
done
[[ -n "$keyring" ]] || die "Arch's public keys are missing: install the archlinux-keyring package"
mkdir -m 0700 "$run/gnupg"
gpg --homedir "$run/gnupg" --batch --quiet --import "$keyring" 2>/dev/null || true # prints one line per key
status="$(gpg --homedir "$run/gnupg" --batch --status-fd 1 --verify "$bootstrap.sig" "$bootstrap" 2>/dev/null || true)"
# GOODSIG excludes expired and revoked keys. The last field of VALIDSIG is the primary key.
if ! grep -q '^\[GNUPG:\] GOODSIG ' <<<"$status" || ! grep -Eq "^\[GNUPG:\] VALIDSIG .* $fingerprint\$" <<<"$status"; then
    die "the bootstrap signature is not good, or not by $fingerprint; delete $bootstrap* to retry"
fi
gpgconf --homedir "$run/gnupg" --kill all
bootstrap_sha256="$(digest "$bootstrap")"
expected="$(records get bootstrap.sha256)"
[[ -z "$expected" || "$bootstrap_sha256" == "$expected" ]] || die "the bootstrap does not match its pinned SHA-256"
echo "signature by $fingerprint is good"
echo "sha256 $bootstrap_sha256${expected:+ (pinned)}"

step "Preparing the build system"
tar --extract --zstd --file "$bootstrap" --directory "$run" --numeric-owner --xattrs --xattrs-include='*.*' root.x86_64
root="$run/root.x86_64"
cp --dereference --remove-destination /etc/resolv.conf "$root/etc/resolv.conf"
mkdir -p "$root/srv/ferox"
cp -r -- "$run/index" "$root/srv/ferox/index"
cp -a -- "$repo/image/profile" "$root/srv/ferox/profile"
cp -- "$repo/image/chroot-build.sh" "$root/srv/ferox/"
chown -R root:root "$root/srv/ferox"
if ((offline)); then in_root none prepare; else in_root host prepare; fi
# The bootstrap system was brought to the snapshot too, so this covers its packages as well.
records check-environment "$root"
echo "the build system has exactly the locked packages"
archiso_sha256="$(digest "$cache/packages/$(records get archiso.filename)")"
[[ "$archiso_sha256" == "$(records get archiso.sha256)" ]] || die "the archiso package does not match its pin"

step "Building the image, without network"
in_root none build

step "Checking the result"
result="$root/srv/ferox"
[[ -f "$result/out/$iso" ]] || die "mkarchiso did not produce $iso"
[[ "$(blkid --probe --match-tag LABEL --output value "$result/out/$iso")" == "$label" ]] || die "the ISO label is not $label"
records check-root "$result/work/x86_64/airootfs"
publish="$run/publish"
mkdir "$publish"
mv -- "$result/out/$iso" "$publish/"
records lock --indexes "$run/index" --cache "$cache/packages" \
    --image-list "$result/work/iso/ferox/pkglist.x86_64.txt" --environment-list "$result/environment.txt" \
    --output "$publish/packages.lock.json"
records licenses "$result/work/x86_64/airootfs" --lock "$publish/packages.lock.json" --output "$publish/licenses.txt"
# The checkout usually belongs to another user than root, which git refuses by default.
git_repo=(git -c "safe.directory=$repo" -C "$repo")
revision="$("${git_repo[@]}" rev-parse HEAD 2>/dev/null || true)"
modified=no
[[ -n "$revision" && -z "$("${git_repo[@]}" status --porcelain -- image scripts/build-iso.sh)" ]] || modified=yes
records receipt --iso "$publish/$iso" --lock "$publish/packages.lock.json" --label "$label" --epoch "$epoch" \
    --bootstrap-sha256 "$bootstrap_sha256" --archiso-sha256 "$archiso_sha256" \
    --revision "$revision" --modified "$modified" --output "$publish/build-receipt.json"
(cd -- "$publish" && sha256sum -- "$iso" packages.lock.json licenses.txt build-receipt.json >SHA256SUMS)
mv -- "$publish"/* "$output/"

step "Done"
cat -- "$output/SHA256SUMS"
