#!/usr/bin/env bash
# Make the pinned Arch build root the way scripts/build-iso.sh does, and add the pinned compilers.
#
#   sudo tests/toolchain/make-root.sh ROOT STORE COMPILERS
#
# ROOT must not exist; ROOT.inputs gets the admitted inputs. STORE is the cache of build-iso.sh, and COMPILERS keeps
# the compiler packages. Both may be empty. Needs gpg, python3, tar and zstd.
set -euo pipefail
umask 022

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
root="${1:?needs a directory for the root}"
store="${2:?needs a directory for the store}"
compilers="${3:?needs a directory for the compilers}"
[[ ! -e "$root" && ! -e "$root.inputs" ]] || { echo "$root or its inputs already exist" >&2; exit 1; }
mkdir -p -- "$root" "$compilers"
root="$(cd -- "$root" && pwd -P)"
compilers="$(cd -- "$compilers" && pwd -P)"

python3 -I -B "$repo/scripts/acquire-image-inputs.py" --store "$store"
python3 -I -B "$repo/scripts/admit-image-inputs.py" admit --store "$store" --output "$root.inputs"
tar --extract --zstd --file "$root.inputs"/artifacts/*.tar.zst --directory "$root" --strip-components 1 --numeric-owner \
    --xattrs --xattrs-include='*.*'
mkdir -p "$root/srv"/{ferox,repository,compilers}
cp -R -- "$root.inputs/index" "$repo/image/profile" "$repo/image/chroot-build.sh" "$root/srv/ferox/"

# arch-chroot is part of the bootstrap system and expects a mount point.
mount --bind "$root" "$root"
mount --bind -o ro "$root.inputs/packages" "$root/var/cache/pacman/pkg"
mount --bind "$compilers" "$root/srv/compilers"
mount --bind -o ro "$repo" "$root/srv/repository"
in_root() { "$root/usr/bin/arch-chroot" "$root" "$@"; }
in_root /bin/bash /srv/ferox/chroot-build.sh prepare

# Only the verified indexes are there, so these are the snapshot's versions too. The archive is often slow for a
# while; finished files are kept, so try again.
add() {
    in_root pacman -S --noconfirm --needed --cachedir /srv/compilers "$@" \
        gcc rust aarch64-linux-gnu-gcc python strace
}
for pause in 10 30 60 120; do
    add --downloadonly && break
    echo "the download failed; trying again in $pause seconds" >&2
    sleep "$pause"
done
add
