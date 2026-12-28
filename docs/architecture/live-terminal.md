# The live terminal: shell, language, clock and consoles

This describes the text terminal of the live medium ([SYS-010](https://github.com/Astraive/Ferox/issues/130), [SYS-011](https://github.com/Astraive/Ferox/issues/131)). The reviewed parts are in [live-terminal.json](../../image/live-terminal.json). All of them work without a network.

## Shell and commands

The shell is Bash. The policy lists the libraries and terminal types that it needs, and the files that a login shell reads. A build stops when one is absent, or when another start file appears. `debuginfod.sh` names a server of Arch Linux for debuggers; nothing contacts it by itself.

Essential commands are looked up inside the image, by the guest's search path. A tool that only the build machine has does not count, even behind a link.

## Defaults, and what happens without them

| Setting | Default | Otherwise |
| --- | --- | --- |
| Language | `C.UTF-8`: English messages, all characters | Other languages are not in the image. `locale` says which one is missing, and programs go on in English with all characters. Nothing is downloaded. |
| Keyboard | US | `sudo loadkeys de` changes it for this session |
| Time zone | UTC | `sudo timedatectl set-timezone Europe/Berlin` |
| Clock | The computer's own | It is not set from the network. `timedatectl` says `System clock synchronized: no`, which is the truth and not a fault. Turn it on with `sudo timedatectl set-ntp true`. |
| Terminal type | `linux` on the screen, `vt220` on the serial line | With an unknown type, the shell still reads and corrects lines. A full-screen program such as `nano` stops and names the type; choose a known one with `TERM=vt220`. |

Without `/etc/localtime`, and without the time zone data, the zone is UTC and `timedatectl` still answers. An unknown zone name in `TZ` counts as UTC.

## Tasks at the terminal

All of these work without a network and change nothing:

| Question | Command |
| --- | --- |
| Which kernel is running, and which package has it? | `uname -r`, `pacman -Qo /usr/lib/modules/$(uname -r)/pkgbase` |
| Which image is it? | `ferox.image=` in `/proc/cmdline`. The build receipt beside the ISO, and the ISO's own boot entry, tell which one it should be. The name in `/etc/os-release` is the same for many images. |
| Which package does a command come from? | `pacman -Qo /usr/bin/bash`. A file of no package gives `error: No package owns ...`. |
| Is a service running, and who wants it? | `systemctl status UNIT`, `systemctl list-dependencies --reverse UNIT`. Asking never starts it. |
| What can this command do? | `COMMAND --help`. Every essential command has it, also when the manual pages are absent. |

Leaving the shell brings a new login. When the shell of the live user cannot run, that would go on for ever, at one login in about two seconds. So systemd gives up on a terminal after ten logins in two minutes. This also counts ten quick logouts by hand. `systemctl status` says so on another one, and `sudo systemctl reset-failed serial-getty@ttyS0` followed by `sudo systemctl start serial-getty@ttyS0` tries again.

## Consoles

| | Declared console | Login |
| --- | --- | --- |
| Primary | `ttyS0`, 115200 baud, 8 bits, no parity | `serial-getty@ttyS0.service` |
| Alternative | the screen and keyboard, `tty1` | `getty@tty1.service` |

This is the choice for the [virtual test machines](target-contract/select-a-first-guest-architecture-using-available-evidence.md). Kernel messages go to both. The kernel's last `console=` is its main console, so the boot entries name `tty0` first and `ttyS0` last, and a build stops when that changes.

Both take input when both are there. The order in which devices are found does not matter. On a computer without a serial port, the screen is the only console. The kernel would still accept `ttyS0` there, so the serial login first [checks that the port is real](../../image/profile/airootfs/usr/lib/systemd/system/serial-getty@.service.d/10-ferox-real-port.conf). A machine with neither has no usable console, and a test must report it as blocked.

| Stage | Serial setting |
| --- | --- |
| BIOS boot menu | `SERIAL 0 115200` in [syslinux.cfg](../../image/profile/syslinux/syslinux.cfg) |
| UEFI boot menu | None of its own: systemd-boot writes where the firmware does |
| Kernel | `console=ttyS0,115200` |
| Login | The first speed of `agetty`, which keeps the kernel's |
| Capture | `ttyS0,115200n8` in [serial_vm.py](../../tests/boot/serial_vm.py) |

A build names the first two stages that do not connect. The tests compare the capture's setting before they start a guest, so that a wrong setting is not taken for a broken guest.

## Check it

```sh
python3 -B scripts/record-evidence.py --check OSB-178 OSB-179 OSB-180 OSB-182 OSB-184 OSB-185
python3 -B tests/boot/live_terminal_test.py --iso build/image/ferox-0.1.0-alpha.1-x86_64.iso --firmware uefi --accel kvm --out results/terminal-uefi
```

[live_use_test.py](../../tests/boot/live_use_test.py) does the tasks above in a running system. Its observed receipts are for [BIOS](../../tests/boot/observed/use-bios-receipts.json) and [UEFI](../../tests/boot/observed/use-uefi-receipts.json). The other virtual machine test puts a fresh question to each terminal. It types on the machine's keyboard for `tty1` and reads the answer from the memory of the screen. It also starts a machine without a serial port, and one with the capture on the wrong port, which must not count as a usable console.

## Limits

Seen only in QEMU with KVM. QEMU passes serial bytes on at any speed, so a real line with two different speeds has not been seen. On UEFI, the firmware of the test machine sometimes drops the last bytes of the boot menu's border. In 24 starts that happened in 6 of 18 on UEFI and in none of 6 on BIOS, always before the kernel's first line, so the test counts the firmware's text apart from the system's. No picture of a physical screen was compared; the text comes from the console's memory.
