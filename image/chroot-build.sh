#!/usr/bin/env bash
# Runs inside the pinned Arch build root. Started by scripts/build-iso.sh; not useful by itself.
#   prepare  bring the root to the pinned snapshot
#   build    assemble the ISO in /srv/ferox/build, the only directory that this stage can write
# Both run without any network. pacman's cache holds the locked packages and cannot be written.
set -euo pipefail
umask 022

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
    local initramfs out="$base/build"
    cd "$out"

    # Same settings as the profile's pacman.conf, but the only server is the verified index.
    # Packages can come from nowhere but the cache, and their signatures are checked again.
    sed 's|^Server = .*|Server = file:///srv/ferox/index|' "$base/profile/pacman.conf" >build-pacman.conf
    if grep -q '://[^/]' build-pacman.conf; then
        echo "a network server is left in the build configuration" >&2
        return 1
    fi

    # The medium records the times of its files, and mkarchiso makes those files now. mkarchiso calls this function
    # in place of the program, which then gives every file the time of the build's source.
    # shellcheck disable=SC2329
    xorriso() {
        [[ "$1" == -no_rc ]] || { echo "mkarchiso calls xorriso in another way than before" >&2; return 1; }
        command xorriso "$1" -volume_date all_file_dates "=${SOURCE_DATE_EPOCH:?}" "${@:2}"
    }
    export -f xorriso

    mkarchiso -v -C "$out/build-pacman.conf" -w "$out/work" -o "$out/out" "$base/profile" 2>&1 | tee mkarchiso.log
    # pacman reports a failed hook or install script, but still succeeds.
    if grep -q 'command failed to execute correctly' mkarchiso.log; then
        echo "a package hook or script failed; see the output above" >&2
        return 1
    fi

    # An uncompressed archive in front of the initramfs holds the microcode. mkarchiso only
    # prints a note when it is absent.
    initramfs="work/iso/ferox/boot/x86_64/initramfs-linux.img"
    bsdtar -tf "$initramfs" kernel/x86/microcode/GenuineIntel.bin

    # The packed root is unpacked again, so that it can be compared with the one it was made from.
    unsquashfs -quiet -no-progress -dest unpacked work/iso/ferox/x86_64/airootfs.sfs

    pacman -Q >environment.txt
}

case "${1-}" in
    prepare) prepare ;;
    build) build ;;
    *) echo "usage: $0 prepare|build" >&2; exit 2 ;;
esac
