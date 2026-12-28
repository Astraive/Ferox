"""The inventory of disks: OSI-001 to OSI-010, on made-up records."""
import hashlib
import json

import evidence
from disk_records import (BASE, CONFIGURATION, Records, difference, ferox_plan, graph, inventory, known, unknown,
                          untouched)

DELIVERABLE = "Normalized graph difference with unknowns and source observations"
LIMITS = ("The records are made up. Only the way from records to an answer is shown, not the reading of a computer.",
          "Nothing is written, activated or repaired, so nothing is said about an installation.")
INPUTS = (BASE,)
SYSTEM, FREE = "8:0", "8:16"
ALL = "8:0 8:1 8:16 8:17".split()

# The graph of the two disks, drawn by hand from the records. The system runs from the first one.
GIB64, PART = 134217728, 134213632
ATA = "/sys/devices/pci0000:00/0000:00:1f.2/ata{0}/host{0}/target{0}:0:0/{0}:0:0:0/block/sd{1}"
TWO_DISKS = sorted([
    f"8:0 disk, {GIB64} x 512 = {GIB64 * 512} bytes, from {ATA.format(1, 'a')}/size",
    f"8:1 partition, {PART} x 512 = {PART * 512} bytes, from {ATA.format(1, 'a')}/sda1/size",
    f"8:16 disk, {GIB64} x 512 = {GIB64 * 512} bytes, from {ATA.format(2, 'b')}/size",
    f"8:17 partition, {PART} x 512 = {PART * 512} bytes, from {ATA.format(2, 'b')}/sdb1/size",
    "8:1 rests on 8:0", "8:17 rests on 8:16", "8:0 not usable: mounted (mount 20)",
    "8:0 not usable: claimed (8:0)", "8:0 not usable: claimed (8:1)",
    "ext4 00000000-0000-4000-8000-000000000012 on 8:1, needs 1, complete",
    "ext4 00000000-0000-4000-8000-000000000022 on 8:17, needs 1, complete",
    "mount 20 of / at / on 8:1",
    "mount 21 of / at /proc on unavailable: this kind of file system has no device",
])
tickets = ()


def ticket(name: str) -> evidence.Ticket:
    global tickets
    made = evidence.Ticket(name, DELIVERABLE, limits=LIMITS, configuration=CONFIGURATION)
    tickets += (made,)
    return made


def drawn(gone=(), new=()) -> list[str]:
    """The graph by hand after a change by hand. A line that was not there to go is a mistake in the drawing."""
    if missing := set(gone) - set(TWO_DISKS):
        raise ValueError(f"not in the drawing: {missing}")
    return sorted([line for line in TWO_DISKS if line not in gone] + list(new))


def seen(work, records, name) -> dict:
    status, answer = inventory(work, records, name)
    return {"status": status, "graph": graph(answer), "selectable": answer["selectable"], "untouched": untouched(work)}


def compared(work, reference, control) -> dict:
    _, before = inventory(work, reference, "reference.json")
    status, after = inventory(work, control, "control.json")
    return {"status": status, "difference": difference(before, after), "selectable": after["selectable"],
            "untouched": untouched(work)}


# --- OSI-001

epoch = ticket("OSI-001")


@epoch.reference("Two equal looks at the devices with the mounts in between.",
                 expected="One generation for all of it, the drawn graph, and the free disk can be selected.",
                 require={"state": "complete", "graph": TWO_DISKS, "selectable": [FREE], "repeated": True}, inputs=INPUTS)
def equal_looks(work):
    records = Records(work)
    answers = [inventory(work, records, "records.json")[1] for _ in range(2)]
    observation = answers[0]["observation"]
    return {**seen(work, records, "records.json"), "state": observation["state"], "generation": observation["generation"],
            "repeated": answers[0] == answers[1]}


@epoch.contrasting("Another disk takes the place and name of the free one between the two looks.",
                   expected="The observation is discarded with the first difference, and nothing can be selected.",
                   require={"status": 1, "selectable": [], "graph": [], "observation": {"state": "discarded", "differences": [
                       {"device": FREE, "field": "content/value/ID_SERIAL"}, {"device": FREE, "field": "diskSequence/value"}]}},
                   inputs=INPUTS)
def replaced_between(work):
    records = Records(work)
    records.change("sdb", "after", diskSequence=known(3))
    content = next(block for block in records.data["after"] if block["name"] == "sdb")["content"]
    content["value"]["ID_SERIAL"] = "Example_Disk_EXAMPLE-000003"
    observation = inventory(work, records, "changed.json")[1]["observation"]
    return {**seen(work, records, "changed.json"), "observation": observation}


@epoch.contrasting("A disk appears between the two looks, and in another run one goes away.",
                   expected="Both are discarded.", require={"appeared": ["discarded", ["8:32"], []],
                                                            "gone": ["discarded", [FREE, "8:17"], []]}, inputs=INPUTS)
def appeared_or_gone(work):
    def after(name, edit):
        records = Records(work)
        edit(records)
        answer = inventory(work, records, name)[1]
        differences = answer["observation"].get("differences", [])
        return [answer["observation"]["state"], [one["device"] for one in differences if one["field"] == "present"],
                answer["selectable"]]
    return {"appeared": after("appeared.json", lambda records: records.add("sdb", "sdc", "8:32", "after")),
            "gone": after("gone.json", lambda records: (records.remove("sdb", "after"), records.remove("sdb1", "after")))}


# --- OSI-002

capacity = ticket("OSI-002")
FREE_SIZE = f"8:16 disk, {GIB64} x 512 = {GIB64 * 512} bytes, from {ATA.format(2, 'b')}/size"
FREE_PART = f"8:17 partition, {PART} x 512 = {PART * 512} bytes, from {ATA.format(2, 'b')}/sdb1/size"
FREE_FS = "ext4 00000000-0000-4000-8000-000000000022 on 8:17, needs 1, complete"


def empty_drive(work):
    """The free disk with 64 GiB, beside a drive without a medium."""
    records = Records(work)
    records.add("sdb", "sdc", "8:32", sectors=known(0), content=known({}), aliases={}, wwid=None,
                place="/devices/pci0000:00/0000:00:14.0/usb1/block/sdc")
    return records


@capacity.reference("One drive without a medium, and one disk of 64 GiB.",
                    expected="0 and 68719476736 bytes, each with its unit and the file it is from.",
                    require={"graph": drawn(new=["8:32 disk, 0 x 512 = 0 bytes, from /sys/devices/pci0000:00/0000:00:14.0/usb1/block/sdc/size",
                                                 "8:32 not usable: noCapacity (8:32)"]), "selectable": [FREE]}, inputs=INPUTS)
def empty_and_64_gib(work):
    return seen(work, empty_drive(work), "records.json")


@capacity.contrasting("The size of the 64 GiB disk cannot be read.",
                      expected="Its size is unknown with the reason, not 0 and not endless, and it cannot be selected.",
                      require={"difference": {"gone": [FREE_SIZE], "new": ["8:16 disk, unknown: size: Input/output error (os error 5)",
                                                                           "8:16 not usable: capacityUnknown (8:16)"]},
                               "selectable": []}, inputs=INPUTS)
def unreadable_size(work):
    control = empty_drive(work)
    control.change("sdb", sectors=unknown("size: Input/output error (os error 5)"))
    return compared(work, empty_drive(work), control)


# --- OSI-003

parents = ticket("OSI-003")


@parents.reference("Two disks, each with a partition number 1.", expected="Each partition rests on its own disk.",
                   require={"graph": TWO_DISKS, "numbers": {"8:1": [1, SYSTEM], "8:17": [1, FREE]}}, inputs=INPUTS)
def two_first_partitions(work):
    answer = inventory(work, Records(work), "records.json")[1]
    return {**seen(work, Records(work), "records.json"),
            "numbers": {device["number"]: [device["partition"]["number"], *device["restsOn"]]
                        for device in answer["devices"] if device["partition"]}}


@parents.contrasting("The record of the disk of `sdb1` is missing, while `sdb` is the name of another disk.",
                     expected="The partition is not put on the disk that has the fitting name, and no disk can be selected.",
                     require={"difference": {
                         "gone": sorted(["8:17 rests on 8:16", FREE_SIZE]),
                         "new": sorted([f"8:48 disk, {GIB64} x 512 = {GIB64 * 512} bytes, from {ATA.format(2, 'b')}/size",
                                        "no disk usable: partitionWithoutDisk (8:17)"])}, "selectable": []}, inputs=INPUTS)
def missing_disk(work):
    control = Records(work)
    control.change("sdb", number="8:48", aliases={})
    return compared(work, Records(work), control)


# --- OSI-004

members = ticket("OSI-004")
BTRFS = {"ID_FS_TYPE": "btrfs", "ID_FS_UUID": "example-btrfs"}


def two_members(work, count):
    records = Records(work)
    records.add("sdb", "sdc", "8:32", content=known({**BTRFS, "ID_FS_UUID_SUB": "member-2"}), aliases={}, wwid=None,
                btrfsDevices=known(count), place="/devices/pci0000:00/block/sdc")
    records.change("sdb1", content=known({**BTRFS, "ID_FS_UUID_SUB": "member-1"}), btrfsDevices=known(count))
    return records


@members.reference("One Btrfs on a partition and on a whole disk, and it says that it has two devices.",
                   expected="One file system with both members. Neither disk can be selected without the other.",
                   require={"graph": drawn([FREE_FS], [
                       "btrfs example-btrfs on 8:17, 8:32, needs 2, complete",
                       f"8:32 disk, {GIB64} x 512 = {GIB64 * 512} bytes, from /sys/devices/pci0000:00/block/sdc/size",
                       "8:16 not usable: setMember (8:17)", "8:32 not usable: setMember (8:32)"]), "selectable": []}, inputs=INPUTS)
def both_members(work):
    return seen(work, two_members(work, 2), "records.json")


@members.contrasting("The same, but both say that there are three devices.",
                     expected="The file system is incomplete, and both disks are left out for that reason.",
                     require={"difference": {
                         "gone": ["8:16 not usable: setMember (8:17)", "8:32 not usable: setMember (8:32)",
                                  "btrfs example-btrfs on 8:17, 8:32, needs 2, complete"],
                         "new": ["8:16 not usable: setIncomplete (8:17)", "8:32 not usable: setIncomplete (8:32)",
                                 "btrfs example-btrfs on 8:17, 8:32, needs 3, incomplete"]}, "selectable": []}, inputs=INPUTS)
def third_is_absent(work):
    return compared(work, two_members(work, 2), two_members(work, 3))


@members.contrasting("The partition is a member of another kind of set, or the journal of a file system elsewhere.",
                     expected="Nothing on it says how many devices there are, so it is incomplete, whatever the kind.",
                     require={"reasons": {kind: ["8:16 not usable: setIncomplete (8:17)"] for kind in (
                         "LVM2_member", "linux_raid_member", "zfs_member", "bcache", "jbd", "xfs_external_log")},
                              "selectable": []}, inputs=INPUTS)
def other_sets(work):
    def member(kind):
        control = Records(work)
        control.content("sdb1", ID_FS_TYPE=kind)
        return compared(work, Records(work), control)
    found = {kind: member(kind) for kind in ("LVM2_member", "linux_raid_member", "zfs_member", "bcache", "jbd", "xfs_external_log")}
    return {"reasons": {kind: [line for line in one["difference"]["new"] if "usable" in line] for kind, one in found.items()},
            "selectable": sorted({disk for one in found.values() for disk in one["selectable"]})}


# --- OSI-005

aliases = ticket("OSI-005")


def bound_twice(work, second="8:17"):
    records = Records(work)
    records.mount("30 20 8:17 /photos /mnt/photos rw - ext4 /dev/sdb1 rw",
                  f"31 20 {second} /music /home/example/music rw - ext4 /dev/sdb1 rw")
    return records


@aliases.reference("One partition, mounted at two places, each time another directory of it.",
                   expected="Both mounts are on the same partition and keep their directory.",
                   require={"graph": drawn(new=["mount 30 of /photos at /mnt/photos on 8:17",
                                                "mount 31 of /music at /home/example/music on 8:17",
                                                "8:16 not usable: mounted (mount 30)", "8:16 not usable: mounted (mount 31)"]),
                            "selectable": []}, inputs=INPUTS)
def two_directories(work):
    return seen(work, bound_twice(work), "records.json")


@aliases.contrasting("The number of the device of the second mount is of no device that was seen.",
                     expected="The mount stays, without a device. As it could be on any disk, it keeps all of them from being used.",
                     require={"difference": {
                         "gone": ["8:16 not usable: mounted (mount 31)", "mount 31 of /music at /home/example/music on 8:17"],
                         "new": ["mount 31 of /music at /home/example/music on unknown: no device with this number or name was seen",
                                 "no disk usable: mountWithoutDevice (mount 31)"]}, "selectable": []}, inputs=INPUTS)
def one_without_a_device(work):
    return compared(work, bound_twice(work), bound_twice(work, "8:99"))


# --- OSI-006

labels = ticket("OSI-006")


def odd_names(work, source="/dev/disk/by-label/A\\040\\134B"):
    records = Records(work)
    records.mount(f"30 20 8:17 / /media/My\\040disk\\134\\0431 rw - ext4 {source} rw")
    return records


@labels.reference("A mount point with a space, a backslash and a `#` in its name.",
                  expected="The name as a person sees it, with the ID of its own line.",
                  require={"target": {30: "/media/My disk\\#1"}, "source": "/dev/disk/by-label/A \\B", "graph": drawn(new=[
                      "mount 30 of / at /media/My disk\\#1 on 8:17", "8:16 not usable: mounted (mount 30)"])}, inputs=INPUTS)
def space_and_backslash(work):
    mounts = [one["mount"] for one in inventory(work, odd_names(work), "records.json")[1]["mounts"]]
    return {**seen(work, odd_names(work), "records.json"), "source": mounts[-1]["source"],
            "target": {mount["id"]: mount["target"] for mount in mounts if mount["id"] == 30}}


@labels.contrasting("The same line with `\\04` and nothing after it in the source.",
                    expected="The line is reported as unreadable and keeps every disk from being used.",
                    require={"difference": {
                        "gone": ["8:16 not usable: mounted (mount 30)", "mount 30 of / at /media/My disk\\#1 on 8:17"],
                        "new": ["no disk usable: rowUnreadable (mounts, line 3)",
                                "unreadable: mounts, line 3: source: a `\\` without three octal digits after it"]},
                             "selectable": []}, inputs=INPUTS)
def broken_escape(work):
    return compared(work, odd_names(work), odd_names(work, "/dev/disk/by-label/A\\04"))


# --- OSI-007

holders = ticket("OSI-007")


def unlocked(work, circle=False):
    """An unlocked disk with a logical volume on it. The kernel would never make a circle."""
    records = Records(work)
    records.mapped("dm-0", "253:0", "8:17", place="/devices/virtual/block/dm-0")
    records.mapped("dm-1", "253:1", "253:0", place="/devices/virtual/block/dm-1")
    if circle:
        records.change("dm-0", slaves=known(["8:17", "253:1"]))
    return records


MAPPED = [f"253:{n} virtual, {PART} x 512 = {PART * 512} bytes, from /sys/devices/virtual/block/dm-{n}/size" for n in (0, 1)]


@holders.reference("A mapped device on a partition, and another one on the first.",
                   expected="Each device comes after the one it rests on: disk, partition, first, second.",
                   require={"order": [SYSTEM, "8:1", FREE, "8:17", "253:0", "253:1"], "selectable": [], "graph": drawn(new=[
                       *MAPPED, "253:0 rests on 8:17", "253:1 rests on 253:0", "8:16 not usable: inUse (253:0)"])}, inputs=INPUTS)
def nested(work):
    return {**seen(work, unlocked(work), "records.json"),
            "order": inventory(work, unlocked(work), "records.json")[1]["order"]}


@holders.contrasting("The first mapped device also says that it rests on the second.",
                     expected="It ends, and everything that is connected with the circle is indeterminate. The other disk is not.",
                     require={"order": [SYSTEM, "8:1"], "selectable": [], "difference": {"gone": [], "new": [
                         "253:0 indeterminate", "253:0 rests on 253:1", "253:1 indeterminate", "8:16 indeterminate",
                         "8:16 not usable: indeterminate (8:16)", "8:16 not usable: indeterminate (8:17)", "8:17 indeterminate"]}},
                     inputs=INPUTS)
def back_edge(work):
    control = unlocked(work, circle=True)
    return {**compared(work, unlocked(work), control), "order": inventory(work, control, "control.json")[1]["order"]}


LOOP = f"7:0 virtual, {PART} x 512 = {PART * 512} bytes, from /sys/devices/virtual/block/loop0/size"


def with_loop(work, shows):
    control = Records(work)
    control.loop(shows)
    return compared(work, Records(work), control)


@holders.contrasting("A loop device shows the second partition. As on a real kernel, neither of the two lists the other.",
                     expected="The loop device rests on the partition, so the disk is in use.",
                     require={"selectable": [], "difference": {"gone": [], "new": sorted([
                         LOOP, "7:0 rests on 8:17", "8:16 not usable: inUse (7:0)"])}}, inputs=INPUTS)
def loop_on_a_partition(work):
    return with_loop(work, known({"path": "/dev/sdb1", "device": "8:17"}))


@holders.contrasting("It is unknown what a loop device shows, or it is a device that was not seen. In a third run it is an ordinary file.",
                     expected="In the first two runs it could be any disk, so none can be used. The file is on a mounted file system.",
                     require={"gone": {"new": [LOOP, "no disk usable: relationUnknown (7:0)"], "selectable": []},
                              "notSeen": {"new": [LOOP, "no disk usable: relationUnknown (7:0)"], "selectable": []},
                              "file": {"new": [LOOP], "selectable": [FREE]}}, inputs=INPUTS)
def loop_on_something_else(work):
    found = {"gone": with_loop(work, unknown("backing_file: No such file or directory (os error 2)")),
             "notSeen": with_loop(work, known({"path": "/dev/sdz", "device": "65:144"})),
             "file": with_loop(work, known({"path": "/home/example/disk.img", "device": None}))}
    return {name: {"new": one["difference"]["new"], "selectable": one["selectable"]} for name, one in found.items()}


@holders.contrasting("The holders of the second partition cannot be read, and in another run what the mapped device rests on.",
                     expected="Nobody can say what rests on the partition. A device that could rest on any disk holds back all.",
                     require={"holders": {"new": ["8:16 not usable: relationUnknown (8:17)"], "selectable": []},
                              "slaves": {"new": ["no disk usable: relationUnknown (253:0)"], "selectable": []}}, inputs=INPUTS)
def unreadable_relations(work):
    def changed(reference, name, **fields):
        control = reference()
        control.change(name, **fields)
        found = compared(work, reference(), control)
        return {"new": found["difference"]["new"], "selectable": found["selectable"]}

    def apart():
        records = Records(work)
        records.mapped("dm-0", "253:0")
        return records
    denied = "Permission denied (os error 13)"
    return {"holders": changed(lambda: Records(work), "sdb1", holders=unknown(f"holders: {denied}")),
            "slaves": changed(apart, "dm-0", slaves=unknown(f"slaves: {denied}"))}


# --- OSI-008

media = ticket("OSI-008")


def protected(work):
    records = Records(work)
    records.change("sdb", readOnly=known(True))
    records.change("sdb1", readOnly=known(True))
    return records


@media.reference("One disk that is read-only, and one that can be written and has a mounted file system.",
                 expected="Two reasons with codes of their own.",
                 require={"codes": {SYSTEM: ["claimed", "mounted"], FREE: ["readOnly"]}, "selectable": [],
                          "graph": drawn(new=["8:16 not usable: readOnly (8:16)", "8:16 not usable: readOnly (8:17)"])}, inputs=INPUTS)
def read_only_and_mounted(work):
    devices = inventory(work, protected(work), "records.json")[1]["devices"]
    return {**seen(work, protected(work), "records.json"),
            "codes": {device["number"]: sorted({reason["code"] for reason in device["reasons"]})
                      for device in devices if device["class"] == "disk"}}


@media.contrasting("Nobody can say any more whether the read-only disk can be written.",
                   expected="It is unknown, which is no permission. The disk still cannot be selected.",
                   require={"difference": {"gone": ["8:16 not usable: readOnly (8:16)", "8:16 not usable: readOnly (8:17)"],
                                           "new": ["8:16 not usable: writeCapabilityUnknown (8:16)",
                                                   "8:16 not usable: writeCapabilityUnknown (8:17)"]}, "selectable": []}, inputs=INPUTS)
def flag_disappears(work):
    control = protected(work)
    for name in ("sdb", "sdb1"):
        control.change(name, readOnly=unknown("ro: No such file or directory (os error 2)"))
    return compared(work, protected(work), control)


@media.contrasting("The kernel refuses to give the second partition to one program alone, and nothing says why. In another run, it "
                   "cannot be asked.", expected="The disk is taken in the first run. In the second one that is unknown, which is no permission.",
                   require={"taken": {"gone": [], "new": ["8:16 not usable: claimed (8:17)"]},
                            "unknown": {"gone": [], "new": ["8:16 not usable: claimUnknown (8:17)"]}, "selectable": []}, inputs=INPUTS)
def mounted_elsewhere(work):
    def claim(fact):
        control = Records(work)
        control.change("sdb1", claimed=fact)
        return compared(work, Records(work), control)
    denied = unknown("the device could not be opened alone: Permission denied (os error 13)")
    found = {"taken": claim(known(True)), "unknown": claim(denied)}
    return {**{name: one["difference"] for name, one in found.items()},
            "selectable": sorted({disk for one in found.values() for disk in one["selectable"]})}


@media.contrasting("The second partition is used as swap. In other runs, the list of swap or of mounts cannot be read.",
                   expected="The disk is in use for swap. Without one of the lists any disk could be in use, so none can be used.",
                   require={"used": ["8:16 not usable: swap (8:17)"], "swaps": ["no disk usable: swapsUnknown (swaps)"],
                            "mounts": ["no disk usable: mountsUnknown (mounts)"], "selectable": []}, inputs=INPUTS)
def swap_and_lists(work):
    def changed(**lists):
        control = Records(work)
        control.data |= lists
        return compared(work, Records(work), control)
    denied = "Permission denied (os error 13)"
    used = Records(work).data["swaps"]["value"] + "/dev/sdb1 partition 1024 0 -2\n"
    found = {"used": changed(swaps=known(used)), "swaps": changed(swaps=unknown(f"/proc/swaps: {denied}")),
             "mounts": changed(mounts=unknown(f"/proc/self/mountinfo: {denied}"))}
    return {**{name: one["difference"]["new"] for name, one in found.items()},
            "selectable": sorted({disk for one in found.values() for disk in one["selectable"]})}


# --- OSI-009

schemes = ticket("OSI-009")


def tables(answer) -> dict:
    return next(device["table"]["value"] for device in answer["devices"] if device["number"] == FREE)


@schemes.reference("The two copies of the GPT say the same.", expected="One scheme that both agree on.",
                   require={"state": "agreed", "partitions": [[1, 2048, GIB64 - 2049]], "graph": TWO_DISKS}, inputs=INPUTS)
def equal_copies(work):
    table = tables(inventory(work, Records(work), "records.json")[1])
    return {**seen(work, Records(work), "records.json"), "state": table["state"],
            "partitions": [[part["number"], part["firstBlock"], part["lastBlock"]] for part in table["scheme"]["partitions"]]}


@schemes.contrasting("The backup says that the partition ends 2048 blocks earlier.",
                     expected="Both copies are kept, with the place where they differ. Nothing is repaired, so a second look says the same.",
                     require={"state": "conflict", "lastBlock": {"primary": GIB64 - 2049, "backup": GIB64 - 4097},
                              "differences": ["scheme/partitions/0/lastBlock"], "sameAgain": True, "recordsUnchanged": True}, inputs=INPUTS)
def other_last_block(work):
    control = Records(work)
    for blocks in control.looks():
        backup = next(block for block in blocks if block["name"] == "sdb")["table"]["value"]["backup"]
        backup["scheme"]["partitions"][0]["lastBlock"] -= 2048
    answers = [inventory(work, control, "control.json")[1] for _ in range(2)]
    table = tables(answers[0])
    return {"state": table["state"], "differences": table["differences"], "sameAgain": answers[0] == answers[1],
            "lastBlock": {name: copy["scheme"]["partitions"][0]["lastBlock"] for name, copy in table["copies"].items()},
            "recordsUnchanged": json.loads((work / "control.json").read_text(encoding="utf-8")) == control.data}


# --- OSI-010

redaction = ticket("OSI-010")
SEED = "evidence"
SECRETS = ("EXAMPLE-", "naa.", "wwn-", "-4000-8000-")  # a part of every serial number, name and ID in the records


def token(text: str, digits: int = 8) -> str:
    """The rule for a token, a second time: digits of the SHA-256 of the seed, a zero byte and the value."""
    return hashlib.sha256(f"{SEED}\0{text}".encode()).hexdigest()[:digits]


def shared(work, records) -> tuple[str, dict]:
    status, output, said = ferox_plan(work, "disks", "--shareable", "--seed", SEED, "--records", records.save(work, "records.json"))
    if status:
        raise RuntimeError(said)
    return output, {device["number"]: device for device in json.loads(output)["devices"]}


@redaction.reference("The first disk with two other names, and a second disk.",
                     expected="Two tokens stay together with the first disk, the second has others, and no serial number is left.",
                     require={"aliases": {SYSTEM: sorted(map(token, ("/dev/disk/by-id/ata-Example_Disk_EXAMPLE-000001",
                                                                     "/dev/disk/by-id/wwn-0x5000000000000001"))),
                                          FREE: sorted(map(token, ("/dev/disk/by-id/ata-Example_Disk_EXAMPLE-000002",
                                                                   "/dev/disk/by-id/wwn-0x5000000000000002")))},
                              "serials": {SYSTEM: token("Example_Disk_EXAMPLE-000001"), FREE: token("Example_Disk_EXAMPLE-000002")},
                              "secretsLeft": [], "sameEdges": True}, inputs=INPUTS)
def alias_group(work):
    output, devices = shared(work, Records(work))
    full = inventory(work, Records(work), "records.json")[1]["devices"]
    return {"aliases": {number: devices[number]["aliases"] for number in (SYSTEM, FREE)},
            "serials": {number: devices[number]["identity"]["serial"] for number in (SYSTEM, FREE)},
            "secretsLeft": [secret for secret in SECRETS if secret in output],
            "sameEdges": {device["number"]: device["restsOn"] for device in full}
            == {number: device["restsOn"] for number, device in devices.items()}}


# Found by trying: the first 8 digits of their tokens are equal with this seed.
TWINS = ("EXAMPLE-027772", "EXAMPLE-064050")


@redaction.contrasting("The tokens of two serial numbers are equal in their first eight digits.",
                       expected="Every token gets longer until these two differ.",
                       require={"shortTokens": ["efc7a908", "efc7a908"], "serials": [token(twin, 9) for twin in TWINS],
                                "lengths": [9], "secretsLeft": []}, inputs=INPUTS)
def equal_when_short(work):
    records = Records(work)
    for name, twin in zip(("sda", "sdb"), TWINS):
        records.content(name, ID_SERIAL=twin)
    output, devices = shared(work, records)
    tokens = {text for device in devices.values() for text in [*device["aliases"], *device["identity"].values()]}
    return {"shortTokens": [token(twin) for twin in TWINS], "serials": [devices[n]["identity"]["serial"] for n in (SYSTEM, FREE)],
            "lengths": sorted({len(text) for text in tokens}), "secretsLeft": [secret for secret in SECRETS if secret in output]}
