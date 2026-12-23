#!/usr/bin/env bash
# Runs inside the pinned Arch build root. Started by scripts/build-iso.sh; not useful by itself.
#   prepare  bring the build root to the pinned snapshot
#   root     install the packages and the profile into an empty root
#   payload  pack that root, and collect the files of the medium
#   medium   write the medium
# The last three write only to /srv/ferox/build. scripts/build-iso.sh checks what each one made before the next begins.
# None has a network. pacman's cache holds the locked packages and cannot be written.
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

# in_order -s -i IMAGE SOURCE... ::/: what mcopy does with these arguments, but by name. mcopy itself takes the entries of a
# directory in the order in which the file system of the build computer gives them, and the partition keeps that order.
in_order() {
    local image source path
    [[ "${1-} ${2-} ${!#}" == "-s -i ::/" ]] || { echo "mkarchiso calls mcopy in another way than before" >&2; return 1; }
    image="$3"
    for source in "${@:4:$#-4}"; do
        while IFS= read -r -d '' path; do
            if [[ -d "$path" ]]; then
                command mmd -i "$image" "::/${path#"${source%/*}/"}" </dev/null || return 1
            else
                command mcopy -i "$image" "$path" "::/${path#"${source%/*}/"}" </dev/null || return 1
            fi
        done < <(find "$source" -print0 | LC_ALL=C sort --zero-terminated)
    done
}

# by_name: refuse an EFI partition whose directories are not in the order of their names.
by_name() {
    local directory
    while IFS= read -r directory; do
        if ! command mdir -b -i work/efiboot.img "::/$directory" | sed 's|/$||' | LC_ALL=C sort --check; then
            echo "the EFI partition does not list /$directory by name" >&2
            return 1
        fi
    done < <(cd work/iso && find EFI loader -type d)
}

# mkarchiso does everything in one run: the root, its packing and the medium. It remembers in its work directory which
# steps are done, and does not repeat them. So each stage below runs it again, with a function in the place of the program
# that would begin the next one. bash takes an exported function first, and "exit" there ends mkarchiso as if it were done.
archiso() {
    # shellcheck disable=SC2317,SC2329  # mkarchiso calls it
    mcopy() { if [[ "$1" == -s ]]; then in_order "$@"; else command mcopy "$@"; fi; }
    export -f mcopy in_order
    mkarchiso -v -C "$out/build-pacman.conf" -w "$out/work" -o "$out/out" "$base/profile" 2>&1 | tee "$1"
    # pacman reports a failed hook or install script, but still succeeds.
    if grep -q 'command failed to execute correctly' "$1"; then
        echo "a package hook or script failed; see the output above" >&2
        return 1
    fi
}

root() {
    # Same settings as the profile's pacman.conf, but the only server is the verified index.
    # Packages can come from nowhere but the cache, and their signatures are checked again.
    sed 's|^Server = .*|Server = file:///srv/ferox/index|' "$base/profile/pacman.conf" >build-pacman.conf
    if grep -q '://[^/]' build-pacman.conf; then
        echo "a network server is left in the build configuration" >&2
        return 1
    fi
    # What the writer can be told, so that no setting of it stays unknown. It ends with status 1 after its help.
    command mksquashfs -help-all >mksquashfs-options.txt 2>&1 || true
    # shellcheck disable=SC2317,SC2329  # mkarchiso calls it
    mksquashfs() { : >"$out/root.whole"; exit 0; }
    export -f mksquashfs
    export out
    archiso root.log
    [[ -e root.whole ]] || { echo "mkarchiso did not come to the packing of the root" >&2; return 1; }
    by_name
    pacman -Q >environment.txt
}

payload() {
    local initramfs identity image
    read -r identity image <"$base/medium-identity"
    # xorriso would begin the medium. Its arguments are kept for the next stage. `command` below gets the program itself.
    # shellcheck disable=SC2317,SC2329
    xorriso() { printf '%s\0' "$@" >"$out/xorriso.arguments"; exit 0; }
    # The root is packed as mkarchiso says. What it says is kept, so that the review is of the very call.
    # shellcheck disable=SC2317,SC2329
    mksquashfs() { printf '%s\0' "$@" >"$out/mksquashfs.arguments"; command mksquashfs "$@"; }
    export -f xorriso mksquashfs
    export out
    archiso payload.log
    [[ -s xorriso.arguments ]] || { echo "mkarchiso did not come to the medium" >&2; return 1; }

    [[ -s mksquashfs.arguments ]] || { echo "mkarchiso packed the root in another way than before" >&2; return 1; }

    # An uncompressed archive in front of the initramfs holds the microcode. mkarchiso only
    # prints a note when it is absent.
    initramfs="work/iso/ferox/boot/x86_64/initramfs-linux.img"
    bsdtar -tf "$initramfs" kernel/x86/microcode/GenuineIntel.bin

    # mkarchiso names this mark after the date. The medium has an identity of its own, which the boot entries have already.
    mv --no-target-directory -- work/iso/boot/*.uuid "work/iso/boot/$identity.uuid"
    # sha512sum passes over a comment. The start compares it with what the boot entry asks for.
    echo "# image $image" >>work/iso/ferox/x86_64/airootfs.sha512

    # The packed root and the EFI partition are unpacked again, so that they can be compared with what they were made from.
    unsquashfs -quiet -no-progress -dest unpacked work/iso/ferox/x86_64/airootfs.sfs
    # The list names the order, the times and the serial number of the partition, should two builds ever differ there.
    command mdir -/ -a -i work/efiboot.img ::/
    mkdir partition
    command mcopy -s -Q -i work/efiboot.img '::*' partition/
    author -print-size | grep --only-matching --extended-regexp '^[0-9]+$' >blocks.txt
}

# author [OPTION]: write the medium with mkarchiso's own arguments, and with the times and the identity that it does not set.
author() {
    local -a given
    local identity
    mapfile -d '' -t given <xorriso.arguments
    [[ "${given[0]}" == -no_rc ]] || { echo "mkarchiso calls xorriso in another way than before" >&2; return 1; }
    read -r identity _ <"$base/medium-identity"
    command xorriso -no_rc -volume_date all_file_dates "=${SOURCE_DATE_EPOCH:?}" \
        -volume_date uuid "${identity//-/}" "${given[@]:1}" "$@"
}

medium() {
    author
}

readonly out="$base/build"
case "${1-}" in
    prepare) prepare ;;
    root | payload | medium) cd "$out" && "$1" ;;
    *) echo "usage: $0 prepare|root|payload|medium" >&2; exit 2 ;;
esac
