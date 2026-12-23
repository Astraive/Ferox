#!/usr/bin/env bash
# Build a small bootable stand-in for testing the boot harness on Ubuntu. It is a FIXTURE, never Ferox.
#
#   make-fixture.sh OUTPUT.iso [shell|noisy|imposter|login|banner|echo|stall|panic]
#
# shell   bash on ttyS0 with the prompt that the harness expects
# noisy   the same, among kernel messages, status lines and terminal queries
# imposter  the same shell with the prompt of a Ferox live system, but its files say that it is none
# login   getty; user root, password "fixture"
# The others must never pass: a greeting and a prompt without a shell, a prompt that echoes but
# never executes, a boot that stops talking, and a kernel panic. The imposter fails only as an image.
#
# Needs: apt (for the distribution's signed kernel package, unpacked but not installed), bash,
# busybox-static, cpio, grub-mkrescue with the i386-pc and x86_64-efi modules, xorriso, mtools.
# OUTPUT.iso.lineage.json then says where it comes from. FEROX_FIXTURE_CACHE keeps the kernel between runs.
set -euo pipefail

output=${1:?usage: make-fixture.sh OUTPUT.iso [variant]}
variant=${2:-shell}
case $variant in
  shell | noisy | imposter | login | banner | echo | stall | panic) ;;
  *) echo "unknown variant: $variant" >&2; exit 2 ;;
esac

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cache=${FEROX_FIXTURE_CACHE:-$work/cache}
mkdir -p "$cache"

if [[ ! -s $cache/vmlinuz || ! -s $cache/kernel-package ]]; then
  package=$(apt-cache depends linux-image-generic | sed -n 's/^ *Depends: \(linux-image-[0-9].*\)/\1/p')
  mkdir "$work/deb"
  (cd "$work/deb" && apt-get -qq -o APT::Sandbox::User=root download "$package")
  dpkg-deb -x "$work"/deb/*.deb "$work/kernel"
  # shellcheck disable=SC2016  # dpkg-deb's own words
  dpkg-deb --show --showformat '${Package} ${Version}' "$work"/deb/*.deb > "$cache/kernel-package"
  install -m 644 "$work"/kernel/boot/vmlinuz-* "$cache/vmlinuz"
fi

root=$work/root
mkdir -p "$root"/{bin,dev,etc,proc,root,sys,tmp}
install -m 755 "$(command -v busybox)" "$root/bin/busybox"
for applet in sh cat mount sleep hostname getty login setsid dmesg od uname ip timeout poweroff reboot; do
  ln -s busybox "$root/bin/$applet"
done
# Real bash, because its line editor and bracketed paste are part of what the harness meets.
install -m 755 /bin/bash "$root/bin/bash"
ldd /bin/bash | grep -o '/[^ ]*' | while read -r library; do
  install -D -m 755 "$library" "$root$library"
done
mkdir -p "$root/usr/share/terminfo"
infocmp vt220 | tic -o "$root/usr/share/terminfo" -

cat > "$root/etc/os-release" <<'END'
NAME="Boot harness FIXTURE"
PRETTY_NAME="Boot harness FIXTURE (not Ferox)"
ID=fixture
END
echo "root:$(openssl passwd -6 fixture):0:0:root:/root:/bin/bash" > "$root/etc/passwd"
echo "root:x:0:" > "$root/etc/group"
echo ttyS0 > "$root/etc/securetty"
cat > "$root/root/.bashrc" <<'END'
export PATH=/bin
PS1='[\u@\h \W]\$ '
END
cp "$root/root/.bashrc" "$root/root/.bash_profile"

cat > "$root/init" <<'END'
#!/bin/busybox sh
export PATH=/bin HOME=/root TERM=vt220
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs dev /dev
hostname ferox
read -r cmdline < /proc/cmdline
variant=${cmdline##*fixture=}
variant=${variant%% *}
cd /root

shell() { setsid sh -c 'exec bash -l </dev/ttyS0 >/dev/ttyS0 2>&1' ; }

[ "$variant" = imposter ] && echo "PS1='[live@ferox \\W]\\$ '" >> /root/.bash_profile
[ "$variant" = stall ] && { echo "FIXTURE stops here"; while :; do sleep 60; done; }
[ "$variant" = panic ] && exit 1
printf '\r\nWelcome to \033[1;33mBoot harness FIXTURE (not Ferox)\033[0m!\r\n\r\n'

case $variant in
  shell | imposter) while :; do shell; done ;;
  noisy)
    dmesg -n 8
    (while :; do echo "<3>fixture: kernel message in the way" > /dev/kmsg; sleep 0.3; done) &
    # What systemd asks a terminal, and its status lines
    printf '[\033[0;32m  OK  \033[0m] Started \033[0;1;39mSomething\033[0m.\r\n' > /dev/ttyS0
    printf '\033[6n\033[32766;32766H\033[6n\033P+q544e\033\\\033]11;?\033\\\033]3008;start=1;type=boot\033\\' > /dev/ttyS0
    # The OSC context marks and bracketed paste that surround prompts on current Arch
    echo "PROMPT_COMMAND='printf \"\\033]3008;start=2;type=shell\\033\\\\\\\\\"'" >> /root/.bash_profile
    while :; do shell; done ;;
  login) while :; do getty -L 115200 ttyS0 vt220; done ;;
  banner)
    printf '\r\n[root@ferox ~]# ' > /dev/ttyS0
    while :; do sleep 60; done ;;
  echo)  # the terminal driver echoes every line and this loop repeats it, but nothing runs
    exec < /dev/ttyS0 > /dev/ttyS0 2>&1
    while printf '[root@ferox ~]# '; do read -r line; echo "$line"; done ;;
esac
END
chmod 755 "$root/init"

mkdir -p "$work/iso/boot/grub"
cp "$cache/vmlinuz" "$work/iso/boot/vmlinuz"
(cd "$root" && find . | cpio --quiet -o -H newc | gzip -1) > "$work/iso/boot/initramfs.gz"
cat > "$work/iso/boot/grub/grub.cfg" <<END
# The menu appears on the serial console too, as archiso's does.
serial --unit=0 --speed=115200
terminal_input --append serial
terminal_output --append serial
set timeout=3
menuentry "FIXTURE $variant (not Ferox)" {
  linux /boot/vmlinuz fixture=$variant panic=5 console=tty0 console=ttyS0,115200
  initrd /boot/initramfs.gz
}
END
grub-mkrescue --quiet -o "$output" "$work/iso" -- -volid FEROX_FIXTURE
# Where it comes from, for scripts/check-boot-fixtures.py.
python3 - "$output" "$variant" "$cache" "${BASH_SOURCE[0]}" <<'END'
import hashlib, json, pathlib, sys
output, variant, cache, script = sys.argv[1], sys.argv[2], pathlib.Path(sys.argv[3]), sys.argv[4]
digest = lambda path: "sha256:" + hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
pathlib.Path(output + ".lineage.json").write_text(json.dumps({"schemaVersion": 1, "kind": "ferox-boot-fixtures", "fixtures": {
    f"stand-in {variant}": {
        "class": "reference-distribution", "place": "beside", "files": {pathlib.Path(output).name: digest(output)},
        "source": f"make-fixture.sh {digest(script)} with the Ubuntu package {(cache / 'kernel-package').read_text()}, whose "
                  f"kernel is {digest(cache / 'vmlinuz')}",
        "scope": "Calibrates the boot harness. It is not Ferox.", "disposition": "Deleted with the runner.",
        "redistribute": False, "consumer": "tests/boot/check-harness.sh"}}}, indent=2) + "\n")
END
echo "$output: FIXTURE $variant"
