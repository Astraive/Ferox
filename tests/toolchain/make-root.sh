#!/usr/bin/env bash
# Make the pinned Arch build root the way scripts/build-iso.sh does, and add the pinned compilers.
#
#   sudo tests/toolchain/make-root.sh ROOT CACHE
#
# ROOT must not exist. CACHE is the cache directory of build-iso.sh and may be empty. Needs curl, jq, tar and zstd.
set -euo pipefail
umask 022

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
root="${1:?needs a directory for the root}"
cache="${2:?needs a cache directory}"
inputs="$repo/image/inputs.json"
[[ ! -e "$root" ]] || { echo "$root already exists" >&2; exit 1; }
mkdir -p -- "$root" "$cache"/{index,bootstrap,packages,compilers}
cache="$(cd -- "$cache" && pwd -P)"

# fetch URL SHA256 FILE: the digest is checked for a file from the cache as well.
fetch() {
    [[ -f "$3" ]] || curl --fail --silent --show-error --location --proto '=https' --retry 5 --retry-all-errors \
        --output "$3" -- "$1"
    sha256sum --check --quiet <<<"$2  $3"
}

url="$(jq -r .bootstrap.url "$inputs")"
fetch "$url" "$(jq -r .bootstrap.sha256 "$inputs")" "$cache/bootstrap/${url##*/}"
tar --extract --zstd --file "$cache/bootstrap/${url##*/}" --directory "$root" --strip-components 1 --numeric-owner \
    --xattrs --xattrs-include='*.*'

mkdir -p "$root/srv/ferox/index"
while IFS=$'\t' read -r repository url sha256; do
    fetch "$url" "$sha256" "$cache/index/$repository-$sha256.db"
    cp -- "$cache/index/$repository-$sha256.db" "$root/srv/ferox/index/$repository.db"
done < <(jq -r '.snapshot.indexes[] | [.repository, .url, .sha256] | @tsv' "$inputs")
cp -R -- "$repo/image/profile" "$repo/image/chroot-build.sh" "$root/srv/ferox/"
mkdir "$root/srv/repository" "$root/srv/compilers"

# arch-chroot is part of the bootstrap system and expects a mount point.
mount --bind "$root" "$root"
mount --bind "$cache/packages" "$root/var/cache/pacman/pkg"
mount --bind "$cache/compilers" "$root/srv/compilers"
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
