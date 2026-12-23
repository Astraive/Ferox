#!/usr/bin/env bash
# Make the live initramfs again, with the tools and files of the image's own root.
#
#   sudo tests/image/remake_initramfs.sh ROOT DIR
#
# ROOT is an unpacked root of the live ISO that nobody needs afterwards. DIR receives:
#   first.img, first/   one more run, and the tree that mkinitcpio packed
#   second.img          the modules, the microcode and the work directory lie on another file system, in another order
#   changed.img         one program of the root has another mode
#   orders.txt          digests of the directory orders of the first and the second run
set -euo pipefail

root="$(cd -- "${1:?root}" && pwd -P)" out="${2:?output directory}"
mkdir -- "$out"
out="$(cd -- "$out" && pwd -P)"

# Everything is mounted in a private namespace and is gone when it ends.
# shellcheck disable=SC2016  # expanded by the inner shell
exec unshare --mount --pid --fork --kill-child --net -- bash -euo pipefail -c '
    root=$1 out=$2
    release="$(basename -- "$root"/usr/lib/modules/*)"
    mount --bind "$root" "$root"
    mount -t proc -o nosuid,nodev,noexec proc "$root/proc"
    mount --rbind /dev "$root/dev"
    mount -t tmpfs -o nosuid,nodev,mode=1777 tmp "$root/tmp"
    mount --bind "$out" "$root/mnt"
    # mkarchiso adds the ISO version to this file after the initramfs was made.
    mount --bind "$root/usr/share/ferox/os-release" "$root/usr/lib/os-release"

    # make NAME WORK...: one run of mkinitcpio with its work directory in WORK
    make() {
        local name=$1 work=$2; shift 2
        mkdir -p "$root$work"
        chroot "$root" /usr/bin/env -i PATH=/usr/bin LANG=C.UTF-8 mkinitcpio -k "$release" -g "/mnt/$name.img" -t "$work" "$@"
    }
    order() {
        echo "$1 $(cd "$root/usr/lib" && find firmware/intel-ucode "modules/$release" | sha256sum | cut -d" " -f1)"
    }

    order first >"$out/orders.txt"
    make first /mnt/first -s
    chmod 0700 "$root/usr/bin/losetup"
    make changed /mnt/changed
    chmod 0755 "$root/usr/bin/losetup"
    for folder in firmware/intel-ucode "modules/$release"; do
        mkdir "$root/tmp/copy"
        mount -t tmpfs copy "$root/tmp/copy"
        (cd "$root/usr/lib/$folder" && find . -mindepth 1 | LC_ALL=C sort | cpio --quiet -pdm "$root/tmp/copy")
        mount --move "$root/tmp/copy" "$root/usr/lib/$folder"
        rmdir "$root/tmp/copy"
    done
    order second >>"$out/orders.txt"
    make second /tmp/second
' remake "$root" "$out"
