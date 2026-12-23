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
- a boot entry names a kernel or an initramfs that its loader would not find;
- two names are one for a reader of plain ISO 9660, Joliet, Rock Ridge or FAT, or a name is too long for one of them; or
- the files would reach into the EFI partition. The places are planned from the sizes of the files and from the size that xorriso announces.

It also makes an index: the digest of every file that a start reads. Directly before the writing, `image-medium.py ready` compares it with the files again.

## The finished ISO

`image-medium.py finished` reads the ISO with a reader of its own, not with xorriso, and stops the build when

- an entry for BIOS or UEFI is missing, in the boot catalog or in the partition table;
- the partition is not where it was planned, two regions overlap, or a region ends after the end of the file, as in a copy that was cut off;
- one of the three trees shows a file under another name or at another place than planned; or
- a file or the EFI partition is not the staged one. In `isolinux.bin`, xorriso writes a table with the loader's own place; those 56 bytes are not compared.

Only then does the result get its name. The build receipt has the identity with its record, the entries, the digests of the payload and the texts of the volume.

## Evidence

On stand-ins with the image's own layout: [OSB-219](../../tests/evidence/records/osb-219.json), [OSB-220](../../tests/evidence/records/osb-220.json), [OSB-221](../../tests/evidence/records/osb-221.json), [OSB-222](../../tests/evidence/records/osb-222.json), [OSB-223](../../tests/evidence/records/osb-223.json).

With the pinned build tools, on a small medium: [OSB-224](../../tests/toolchain/records/osb-224.json), [OSB-225](../../tests/toolchain/records/osb-225.json), [OSB-227](../../tests/toolchain/records/osb-227.json).

## Limits

Nothing here shows that a computer starts the medium. The boot tests do that, in virtual machines.
