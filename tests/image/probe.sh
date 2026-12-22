#!/usr/bin/env bash
# Temporary probe.
set -uo pipefail
mkdir -p "$2/iso" "$2/x"
mount -o ro,loop "$1" "$2/iso"
img="$2/iso/ferox/boot/x86_64/initramfs-linux.img"
unsquashfs -quiet -no-progress -d "$2/root" "$2/iso/ferox/x86_64/airootfs.sfs"
R="$2/root"
g() { echo "::group::$1"; }; e() { echo "::endgroup::"; }
g sizes; ls -l "$img" "$2"/iso/ferox/boot/x86_64/; ls -l "$R"/usr/lib/modules/*/; ls -l "$R/boot" "$R/usr/lib/firmware/intel-ucode" | head; xxd "$img" | head -5; e
g early; bsdtar -tvf "$img"; e
python3 - "$img" "$2/x/main.cpio.zst" <<'P'
import sys
d=open(sys.argv[1],'rb').read(); i=d.find(b"\x28\xb5\x2f\xfd"); print("zstd at",i, "of",len(d)); open(sys.argv[2],'wb').write(d[i:])
P
zstd -dcq "$2/x/main.cpio.zst" >"$2/x/main.cpio"; ls -l "$2/x"
g listing; bsdtar -tvf "$2/x/main.cpio" --numeric-owner | grep -v '\.ko' | awk '{print $1,$3,$4,$5,$9,$10,$11}'; e
g modules; bsdtar -tf "$2/x/main.cpio" | grep '\.ko' | sed 's|.*/modules/[^/]*/||' | paste -sd' ' | fold -w 4000; e
mkdir "$2/x/t"; (cd "$2/x/t" && bsdtar -xf ../main.cpio)
g packed-firmware; find "$2/x/t" -name '*.ko*' | while read -r f; do modinfo -F firmware "$f" | sed "s|^|$(basename "$f") |"; done; e
g scripts; for f in usr/bin/mkinitcpio usr/lib/initcpio/functions usr/lib/initcpio/init usr/lib/initcpio/init_functions usr/lib/initcpio/install/{base,udev,microcode,modconf,archiso,block,filesystems,keyboard} usr/lib/initcpio/hooks/{archiso,udev} etc/mkinitcpio.conf etc/mkinitcpio.d/linux.preset; do echo "=== $f"; cat "$R/$f"; done; e
rel=$(basename "$R"/usr/lib/modules/*)
g indexes; for f in softdep weakdep; do echo "== $f"; cat "$R/usr/lib/modules/$rel/modules.$f"; done; grep -E '/(ata_piix|sr_mod|cdrom|isofs|loop|squashfs|overlay|sd_mod|usb-storage|uas|xhci-pci|ahci|vfat|virtio[a-z_]*|sdhci[-a-z]*|mmc_block|rtsx[-_a-z]*|nvme[a-z-]*|hid-generic|usbhid|vmd|ehci-pci|uhci-hcd|ohci-pci|virtio_scsi)\.ko' "$R/usr/lib/modules/$rel/modules.dep"; echo == builtin; grep -E 'ahci|virtio|sd_mod|usb|xhci|ehci|hid|i8042|atkbd|serio|8250|tmpfs|nvme|scsi|mmc' "$R/usr/lib/modules/$rel/modules.builtin"; e
g alias; grep -E 'fs-|devname|scsi:t|sr_mod|ata_piix|cdrom' "$R/usr/lib/modules/$rel/modules.alias" | head -80; tr '\0' '\n' <"$R/usr/lib/modules/$rel/modules.builtin.modinfo" | grep -E '^(ahci|sd_mod|xhci_pci|virtio_pci|virtio_blk|usb_storage)\.' | head -60; e
g elf-modinfo; modinfo "$R/usr/lib/modules/$rel/kernel/drivers/ata/ata_piix.ko.zst"; zstd -dcq "$R/usr/lib/modules/$rel/kernel/drivers/ata/ata_piix.ko.zst" | readelf -SW /dev/stdin | head -60; e
# Make it again, twice, in the image's own root.
mount --bind "$R" "$R"; mount -t proc proc "$R/proc"; mount --rbind /dev "$R/dev"; mount -t tmpfs tmp "$R/tmp"
cp "$R/usr/share/ferox/live/boot/intel-ucode.img" "$R/boot/"
mkdir -p "$R/var/tmp/one" "$R/tmp/two"
run() { chroot "$R" /usr/bin/env -i PATH=/usr/bin LANG=C.UTF-8 SOURCE_DATE_EPOCH="$epoch" unshare --net "$@"; }
epoch=$(date -u -d 2026-12-15 +%s)
g regenerate; run mkinitcpio -k "$rel" -g /var/tmp/one.img -t /var/tmp/one -s 2>&1 | tail -40; run mkinitcpio -k "$rel" -g /var/tmp/two.img -t /tmp/two -s 2>&1 | tail -5; sha256sum "$img" "$R/var/tmp/one.img" "$R/var/tmp/two.img"; ls -l "$R/var/tmp" "$R/var/tmp/one" "$R/tmp/two"; for d in "$R"/var/tmp/one/*/root "$R"/tmp/two/*/root; do (cd "$d" && find . | sha256sum; find . | sort | sha256sum); done; e
cat >"$R/var/tmp/trim.conf" <<'C'
MODULES=(ata_piix ahci cdrom sr_mod isofs loop squashfs overlay sd_mod usb-storage uas xhci-pci ehci-pci uhci-hcd ohci-pci virtio_pci virtio_blk virtio_scsi sdhci-pci rtsx_pci_sdmmc mmc_block usbhid hid-generic atkbd i8042)
BINARIES=()
FILES=()
HOOKS=(base udev microcode archiso)
C
g trimmed; run mkinitcpio -k "$rel" -c /var/tmp/trim.conf -g /var/tmp/trim.img; ls -l "$R/var/tmp"; chroot "$R" lsinitcpio /var/tmp/trim.img; chroot "$R" lsinitcpio -a /var/tmp/trim.img; e
umount -R "$R" "$2/iso" || true
exit 0
