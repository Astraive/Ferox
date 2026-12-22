#!/usr/bin/env bash
# Runs inside the pinned Arch build root. Started by scripts/build-iso.sh; not useful by itself.
#   prepare  bring the root to the pinned snapshot and download the image's packages
#   build    assemble the ISO; started without any network
set -euo pipefail

readonly base=/srv/ferox
readonly sync=/var/lib/pacman/sync

# Only download, with pacman's usual checks. A long download from the archive may drop;
# finished files are kept, so try again.
download() {
    local attempt
    for attempt in 1 2 3; do
        pacman --noconfirm --downloadonly "$@" && return 0
        echo "download attempt $attempt failed" >&2
        sleep $((attempt * 5))
    done
    return 1
}

prepare() {
    local packages closure="$base/closure"

    install -m 0644 "$base/profile/pacman.conf" /etc/pacman.conf
    # The verified indexes are put in place by hand. "pacman -y" is never used here, so
    # nothing can replace them.
    install -d "$sync" "$closure/sync" "$closure/local"
    install -m 0644 "$base"/index/*.db "$sync/"
    install -m 0644 "$base"/index/*.db "$closure/sync/"

    pacman-key --init
    pacman-key --populate archlinux
    # First the snapshot's own keyring: it may hold packagers the bootstrap does not know yet.
    download -S --needed archlinux-keyring
    pacman -S --noconfirm --needed archlinux-keyring
    download -Suu --needed archiso
    pacman -Suu --noconfirm --needed archiso

    # Resolve the image against an empty system, as pacstrap will, and fetch all of it.
    mapfile -t packages < <(sed '/^[[:blank:]]*#.*/d;s/#.*//;/^[[:blank:]]*$/d' "$base/profile/packages.x86_64") # as mkarchiso does
    download -S --dbpath "$closure" "${packages[@]}"
}

build() {
    local initramfs

    # Same settings as the profile's pacman.conf, but the only server is the verified index.
    # Packages can come from nowhere but the cache, and their signatures are checked again.
    sed 's|^Server = .*|Server = file:///srv/ferox/index|' "$base/profile/pacman.conf" >"$base/build-pacman.conf"
    if grep -q '://[^/]' "$base/build-pacman.conf"; then
        echo "a network server is left in the build configuration" >&2
        return 1
    fi

    mkarchiso -v -C "$base/build-pacman.conf" -w "$base/work" -o "$base/out" "$base/profile" 2>&1 \
        | tee "$base/mkarchiso.log"
    # pacman reports a failed hook or install script, but still succeeds.
    if grep -q 'command failed to execute correctly' "$base/mkarchiso.log"; then
        echo "a package hook or script failed; see the output above" >&2
        return 1
    fi

    # An uncompressed archive in front of the initramfs holds the microcode. mkarchiso only
    # prints a note when it is absent.
    initramfs="$base/work/iso/ferox/boot/x86_64/initramfs-linux.img"
    bsdtar -tf "$initramfs" kernel/x86/microcode/GenuineIntel.bin

    pacman -Q >"$base/environment.txt"
}

case "${1-}" in
    prepare) prepare ;;
    build) build ;;
    *) echo "usage: $0 prepare|build" >&2; exit 2 ;;
esac
