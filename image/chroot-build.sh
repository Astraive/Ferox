#!/usr/bin/env bash
# Runs inside the pinned Arch build root. Started by scripts/build-iso.sh; not useful by itself.
#   prepare  bring the root to the pinned snapshot
#   build    assemble the ISO
# Both run without any network. pacman's cache holds the locked packages and cannot be written.
set -euo pipefail

readonly base=/srv/ferox
readonly sync=/var/lib/pacman/sync

prepare() {
    install -m 0644 "$base/profile/pacman.conf" /etc/pacman.conf
    # The verified indexes are put in place by hand. "pacman -y" is never used here, so
    # nothing can replace them.
    install -d "$sync"
    install -m 0644 "$base"/index/*.db "$sync/"

    pacman-key --init
    pacman-key --populate archlinux
    # First the snapshot's own keyring: it may hold packagers the bootstrap does not know yet.
    pacman -S --noconfirm --needed archlinux-keyring
    pacman -Suu --noconfirm --needed archiso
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
