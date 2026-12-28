# The medium

`scripts/build-iso.sh` collects the files of the ISO, checks them as a plan, writes the ISO once, and reads it back. mkarchiso prepares the files and the arguments of xorriso; it does not write the medium itself.

## Identity

A start finds its medium by an identity, not by the name of a device or a label. `image-medium.py identify` makes it from the record of the build job: the digests of the lock, the recipe, the toolchain, the profile and the builder. The same record gives the same identity. Another package, setting or line of the build gives another one.

- It has the form `YYYY-MM-DD-hh-mm-ss-cc`, because it is stored as the modification date of the volume, where `blkid` shows it as the UUID. The day is that of the package snapshot. The time of day is made of the record's digest and is no time.
- It is in three places: that date, `archisosearchuuid=` in every boot entry, and the name of the file `/boot/IDENTITY.uuid`.
- The whole digest of that record is the identity of the image. It is in every boot entry, as `ferox.image=`, and in the record beside the packed root. [The start](live-root.md) compares the two.
- The digest of the finished ISO cannot be a part of it, because the ISO contains it. A record with that digest, or with one of the index, the partition or the receipt, is refused. The digest stays outside, in the build receipt and `SHA256SUMS`.

There are 8,640,000 identities for one snapshot. Two different builds can have the same one, rarely, and only a computer with both media attached would notice: the start then sees two media.

## The plan

Before the medium is written, `image-medium.py plan` stops the build when

- a file of [media-layout.json](../../image/media-layout.json) is absent, on the medium or in its EFI partition, or another file is there. Each has an owner, who makes it, and a consumer, who reads it;
- the EFI partition, opened with a reader of its own, does not hold exactly the staged files, each whole and in a place of its own, or its serial number or one of its times is not the fixed time of the build;
- a boot entry names a kernel or an initramfs that its loader would not find;
- two names are one for a reader of plain ISO 9660, Joliet, Rock Ridge or FAT, or a name is too long for one of them; or
- the files would reach into the EFI partition. The places are planned from the sizes of the files and from the size that xorriso announces.

It also makes an index: the digest of every file that a start reads. Directly before the writing, `image-medium.py ready` compares it with the files again.

## The finished ISO

`image-medium.py finished` reads the ISO with a reader of its own, not with xorriso, and stops the build when

- an entry for BIOS or UEFI is missing, in the boot catalog or in the partition table;
- the partition is not where it was planned, two regions overlap, or a region ends after the end of the file, as in a copy that was cut off;
- one of the three trees shows a file under another name or at another place than planned; or
- a file or the EFI partition is not the staged one. In `isolinux.bin`, xorriso writes a table with the loader's own place; those 56 bytes are not compared. A difference in the partition is reported with the name of the file in it.

## The ways in

`check-image.py iso` then follows each firmware to what it would start, and compares that with [boot-routes.json](../../image/boot-routes.json). The build stops when

- a loader setting or a kernel parameter is not in that map. Every line of a loader's configuration counts, also one after or inside an entry. A parameter has to be the same for every firmware; a setting that only one loader has is listed with its reason;
- the medium or its EFI partition holds a second packed root. It names the root, its digest and the entries that lead to it, also when the content is the same;
- the EFI partition has no loader under the one name that UEFI looks for on a medium it has never seen. A loader elsewhere starts only on a computer with a saved boot variable for it; or
- the same file on a USB drive would not start. For BIOS, the first sector has to hold the packaged boot code and the place of `isolinux.bin`. For UEFI, the partition table has to lead to the same loader as the boot catalog.

| Transport | Status |
| --- | --- |
| Optical disc, USB drive | included, for both firmwares |
| Network, floppy emulation, anything else | excluded; the map says why |

`image-medium.py partitions IMG IMG` compares two EFI partitions and names the first field that differs, such as the volume serial number or the time of a file. `mkfs.fat` and `mcopy` take both from `SOURCE_DATE_EPOCH`.

## The result

Only then does the result get its name. The build receipt has the identity with its record, the entries, the digests of the payload and the texts of the volume.

## Evidence

On stand-ins with the image's own layout: [OSB-219](../../tests/evidence/records/osb-219.json), [OSB-220](../../tests/evidence/records/osb-220.json), [OSB-221](../../tests/evidence/records/osb-221.json), [OSB-222](../../tests/evidence/records/osb-222.json), [OSB-223](../../tests/evidence/records/osb-223.json).

With the pinned build tools, on a small medium: [OSB-224](../../tests/toolchain/records/osb-224.json), [OSB-225](../../tests/toolchain/records/osb-225.json), [OSB-227](../../tests/toolchain/records/osb-227.json).

With the packaged boot loaders on a small medium, OSB-226 and OSB-232 to OSB-242: [media-boot-paths.json](../../tests/toolchain/packages/media-boot-paths.json).

## Limits

Nothing here shows that a computer starts the medium. The boot tests do that, in virtual machines.
