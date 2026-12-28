# What a live session writes, and how long it lasts

This is the write policy of the live medium ([SYS-008](https://github.com/Astraive/Ferox/issues/129)). The reviewed places are in [live-state.json](../../image/live-state.json), each with an owner, a lifetime and what it holds. An installed system keeps its files on its disk and is not covered here.

## Layers

| Layer | Where | Changes |
| --- | --- | --- |
| The medium and the image on it | `/run/archiso/bootmnt`, `/run/archiso/airootfs` | Never. Both are mounted read-only. |
| This session's changes | A memory file system laid over the image, so any path can be changed | Gone at power-off |
| Files of one login | `/run/user/1000` | Gone at logout |

The live user owns `/home/live`, and shell history goes there. Services write to `/run`, `/var/lib` and `/var/cache`. With `sudo`, a person may change everything else too; it is still only memory.

There is no persistent storage. Ferox does not look for any, and it leaves other disks alone. The start reads the first blocks of each to [find its own medium](live-root.md), but a disk with a file system named `home` is neither mounted nor read for settings.

## Identity

The image holds the word `uninitialized` in place of a machine ID. systemd makes a new one at each start. A build with a fixed ID stops. pacman's keyring, which holds a private key, is also made at each start.

## The log

journald keeps the log in `/run/log/journal`, in memory, up to 32 MB. When it is full, the oldest messages go. It is never written to a disk, so save what you need before you power off:

```sh
journalctl -b >messages.txt     # as the live user: your own messages
sudo journalctl -b >messages.txt
```

## Packages

`pacman -Q` and the other queries read the image's own records, as any user and without a network. A download needs a network and `sudo`. Without them it is refused, and nothing is stored elsewhere.

## Check it

A build stops when a unit or a `tmpfiles.d` line names a place that the policy does not list, or when the log's limit differs. A `tmpfiles.d` line that only makes a directory on the way to a listed place, such as `/var`, is no finding, unless it would change that directory's mode or owner or empty it by age.

```sh
python3 -B scripts/record-evidence.py --check OSB-159 OSB-160
python3 -B tests/boot/live_state_test.py --iso build/image/ferox-0.1.0-alpha.1-x86_64.iso --firmware bios --accel kvm --out results/state-bios
```

[live_layer_test.py](../../tests/boot/live_layer_test.py) runs two machines from one ISO at the same time, and starts it twice more. One session edits a file of its home, removes a file of the image, fills the memory layer and leaves markers. The others must see none of it. It also checks from the guest's own list of mounts that the root is one read-only SquashFS below one memory file system. A list that says anything else, or leaves it open, proves nothing and is refused. The observed receipts for [BIOS](../../tests/boot/observed/layer-bios-receipts.json) and [UEFI](../../tests/boot/observed/layer-uefi-receipts.json) name the ISO and the workflow run.

The first virtual machine test starts the same ISO three times: it ends the first session in order and cuts the power of the second. It compares the IDs, looks for markers of the session before, and checks that the ISO and an attached `home` disk are byte-identical afterwards. The IDs themselves are not recorded.

[live_system_test.py](../../tests/boot/live_system_test.py) checks the whole promise with one marker ([SYS-015](https://github.com/Astraive/Ferox/issues/1052)): it is in the memory layer only, the medium refuses writes, the next start has nothing of it, and the ISO has the same digest. It also asks for a store with Archiso's options and gets none.

## Limits

Seen only in QEMU with KVM. The log's limit was reached with 48 MB of messages in one burst. Memory that keeps its content after the power is cut, and what a running system's memory gives away, are not covered.
