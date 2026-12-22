#!/usr/bin/env bash
# Temporary probe.
set -uo pipefail
mkdir -p "$2/iso" "$2/x"
mount -o ro,loop "$1" "$2/iso"
img="$2/iso/ferox/boot/x86_64/initramfs-linux.img"
unsquashfs -quiet -no-progress -d "$2/root" "$2/iso/ferox/x86_64/airootfs.sfs"
R="$2/root"
g() { echo "::group::$1"; }; e() { echo "::endgroup::"; }
rel=$(basename "$R"/usr/lib/modules/*)
export PYTHONPATH="$PWD/image"
cat >"$2/show.py" <<'P'
import sys
from pathlib import Path
from ferox_image.initramfs import *
a=[read_archive(Path(p).read_bytes()) for p in sys.argv[2:]]
if sys.argv[1]=="list":
    for e,ms in a[0].segments:
        print("SEGMENT",e,len(ms))
        for m in ms: print(m.permissions,m.uid,m.gid,m.mtime,m.kind,m.name,len(m.content) if m.kind!="link" else "-> "+m.target)
else:
    for (e,x),(f,y) in zip(a[0].segments,a[1].segments):
        d=compare(x,y); print("DIFF",e,f,len(x),len(y),len(d)); [print(i) for i in d[:15]]
        for n in ("buildconfig","config","VERSION"):
            for z in (x,y):
                for m in z:
                    if m.name==n: print("--",n); print(m.content.decode()[:3000])
P
g shipped; python3 "$2/show.py" list "$img" | grep -v '\.ko'; e
mount --bind "$R" "$R"; mount -t proc proc "$R/proc"; mount --rbind /dev "$R/dev"; mount -t tmpfs tmp "$R/tmp"
mkdir -p "$R/var/tmp/one" "$R/tmp/two"
run() { chroot "$R" /usr/bin/env -i PATH=/usr/bin LANG=C.UTF-8 SOURCE_DATE_EPOCH="$epoch" unshare --net "$@"; }
epoch=$(date -u -d 2026-12-15 +%s)
run mkinitcpio -k "$rel" -g /var/tmp/one.img -t /var/tmp/one -s >/dev/null 2>&1; run mkinitcpio -k "$rel" -g /var/tmp/two.img -t /tmp/two -s  >/dev/null 2>&1
run mkinitcpio -k "$rel" -g /var/tmp/three.img -t /var/tmp/one -s  >/dev/null 2>&1
cat >"$R/var/tmp/trim.conf" <<'C'
MODULES=(ata_piix sr_mod isofs loop squashfs overlay uas)
BINARIES=()
FILES=()
HOOKS=(base udev microcode archiso)
C
run mkinitcpio -k "$rel" -c /var/tmp/trim.conf -g /var/tmp/trim.img -t /tmp/two; run mkinitcpio -k "$rel" -c /var/tmp/trim.conf -g /var/tmp/trim2.img -t /var/tmp/one
sha256sum "$R"/var/tmp/*.img
g diff-ship-one; python3 "$2/show.py" diff "$img" "$R/var/tmp/one.img"; e
g diff-one-two; python3 "$2/show.py" diff "$R/var/tmp/one.img" "$R/var/tmp/two.img"; e
g diff-one-three; python3 "$2/show.py" diff "$R/var/tmp/one.img" "$R/var/tmp/three.img"; e
g diff-trim; python3 "$2/show.py" diff "$R/var/tmp/trim.img" "$R/var/tmp/trim2.img"; e
g trimmed; python3 "$2/show.py" list "$R/var/tmp/trim.img"; e
g functions; sed -n '230,330p' "$R/usr/bin/mkinitcpio"; grep -n "buildconfig\|VERSION" "$R/usr/bin/mkinitcpio"; e
for d in "$R"/var/tmp/one/*/ ; do ls -la "$d" "$d/root"; done
umount -R "$R" "$2/iso" || true
exit 0
