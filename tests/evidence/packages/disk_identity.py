"""Finding the reviewed disk again: OSI-011 to OSI-020, on made-up records."""
import json

import evidence
from disk_records import BASE, CONFIGURATION, Records, ferox_plan, inventory, known, untouched

DELIVERABLE = "Alias table with the reason for retaining or rejecting the reviewed disk"
LIMITS = ("The records are made up. No disk was renamed, copied or replaced for this.",
          "Whether a disk is found again is shown, not whether something may write to it: nothing writes yet.")
INPUTS = (BASE,)
SECOND, THIRD = "8:16", "8:32"
SERIAL = "Example_Disk_EXAMPLE-00000{}"
tickets = ()


def ticket(name: str) -> evidence.Ticket:
    global tickets
    made = evidence.Ticket(name, DELIVERABLE, limits=LIMITS, configuration=CONFIGURATION)
    tickets += (made,)
    return made


def third_disk(records, name="sdc", number=THIRD, serial=3, sequence=3, **fields):
    """A disk without partitions of its own, like the second one but with other IDs."""
    records.add("sdb", name, number, **{
        "place": f"/devices/pci0000:00/block/{name}", "aliases": {f"/dev/disk/by-id/ata-{SERIAL.format(serial)}": number},
        "wwid": f"naa.500000000000000{serial}", "diskSequence": known(sequence),
        "content": known({"ID_MODEL": "Example_Disk", "ID_SERIAL": SERIAL.format(serial)})} | fields)


def choose(work, records, key, name="review.json", *more) -> dict:
    """What the program notes about a choice, or why it does not."""
    file = records.save(work, f"records-{name}")
    status, output, said = ferox_plan(work, "choose", key, *more, "--records", file)
    if status:
        return {"status": status, "note": output, "refused": said.strip().splitlines()[0]}
    (work / name).write_text(output, encoding="utf-8")
    return {"status": status, "note": json.loads(output), "refused": None}


def check(work, records, name="review.json") -> dict:
    """What became of the reviewed disk, with each of its names."""
    file = records.save(work, f"now-{name}")
    status, output, said = ferox_plan(work, "check", name, "--records", file)
    if not output:
        raise RuntimeError(said)
    found = json.loads(output)
    return {"writerMayHaveIt": status == 0, "answer": found["answer"], "aliases": {
        alias["path"]: f"{alias['device']} {'reviewed' if alias['isReviewed'] else 'another device'}" for alias in found["aliases"]}}


def cleared(reason: str) -> dict:
    return {"state": "cleared", "reason": reason}


def reason_codes(answer, number) -> list[str]:
    return sorted({reason["code"] for one in answer["devices"] if one["number"] == number for reason in one["reasons"]})


# --- OSI-011

namespaces = ticket("OSI-011")


def same_characters(work):
    records = Records(work)
    records.content("sdb", ID_SERIAL="SAME-CHARACTERS")
    records.content("sdb1", ID_PART_ENTRY_UUID="SAME-CHARACTERS")
    return records


@namespaces.reference("A disk whose serial number has the same characters as the ID of a partition.",
                      expected="With its kind, each value leads to its own device.",
                      require={"serial": ["sdb", None], "partition": ["sdb1", "SAME-CHARACTERS"]}, inputs=INPUTS)
def two_kinds(work):
    notes = {kind: choose(work, same_characters(work), f"{kind}:SAME-CHARACTERS")["note"] for kind in ("serial", "partition")}
    return {**{kind: [note["name"], note["partition"]] for kind, note in notes.items()}, "untouched": untouched(work)}


@namespaces.contrasting("The same value without its kind.", expected="It names nothing, and no choice is noted.",
                        require={"status": 2, "note": "", "saidWhy": True}, inputs=INPUTS)
def without_a_kind(work):
    answer = choose(work, same_characters(work), "SAME-CHARACTERS")
    return {**answer, "saidWhy": "does not say what kind of identity it is" in answer["refused"]}


# --- OSI-012

names = ticket("OSI-012")
ALIASES = {f"/dev/disk/by-id/ata-{SERIAL.format(2)}": SECOND, "/dev/disk/by-id/wwn-0x5000000000000002": SECOND}


@names.reference("The second disk, with its name and two aliases that lead to it.",
                 expected="It is one choice with three paths, and each of them leads to the same note.",
                 require={"choices": 1, "paths": sorted(["/dev/sdb", *ALIASES]), "differentNotes": 1}, inputs=INPUTS)
def three_paths(work):
    status, output, _ = ferox_plan(work, "choices", "--records", Records(work).save(work, "records.json"))
    rows = [choice for choice in json.loads(output)["choices"] if choice["device"] == SECOND]
    notes = [choose(work, Records(work), path)["note"] for path in rows[0]["paths"]]
    return {"choices": len(rows), "paths": sorted(rows[0]["paths"]), "differentNotes": len({json.dumps(note) for note in notes})}


@names.contrasting("One of the aliases leads to the first disk at the second look.",
                   expected="The whole observation is discarded, so nothing can be chosen and the earlier choice is void.",
                   require={"observation": {"state": "discarded", "differences": [
                       {"device": SECOND, "field": "aliases//dev/disk/by-id/wwn-0x5000000000000002"}]},
                            "refused": "ferox-plan: the disks changed during the look",
                            "answer": cleared("observationDiscarded"), "writerMayHaveIt": False}, inputs=INPUTS)
def alias_moves(work):
    choose(work, Records(work), "/dev/sdb")
    moved = Records(work)
    moved.change("sdb", "after", aliases=ALIASES | {"/dev/disk/by-id/wwn-0x5000000000000002": "8:0"})
    answer = check(work, moved)
    return {**answer, "refused": choose(work, moved, "/dev/sdb", "again.json")["refused"],
            "observation": inventory(work, moved, "moved.json")[1]["observation"]}


# --- OSI-013

renumbered = ticket("OSI-013")


def two_free_disks(work, exchanged=False, second_gone=False):
    """Serial number 2 is sdb and 3 is sdc, or the other way round after both were connected again."""
    records = Records(work)
    records.remove("sdb1")
    if exchanged or second_gone:
        third_disk(records, "new", SECOND, serial=3, sequence=11)
        records.remove("sdb")
        records.change("new", name="sdb")
        if not second_gone:
            third_disk(records, "sdc", THIRD, serial=2, sequence=12)
    else:
        third_disk(records)
        records.content("sdb", ID_PART_TABLE_UUID="")
    return records


@renumbered.reference("Choose the disk with serial number 2 while it is `sdb`. Then two disks exchange their names.",
                      expected="The disk is found as `sdc` by its IDs, and has to be looked at again before it may be written.",
                      require={"answer": {"state": "reviewAgain", "device": THIRD, "changes": ["observation", "name", "reconnected"]},
                               "nameNow": "sdc", "serialNow": SERIAL.format(2), "writerMayHaveIt": False,
                               "aliases": {"/dev/sdb": "8:16 another device", "/dev/sdc": "8:32 reviewed",
                                           f"/dev/disk/by-id/ata-{SERIAL.format(2)}": "8:32 reviewed"}}, inputs=INPUTS)
def exchanged_names(work):
    chosen = choose(work, two_free_disks(work), "/dev/sdb")["note"]
    after = two_free_disks(work, exchanged=True)
    found = check(work, after)
    now = next(one for one in inventory(work, after, "now.json")[1]["devices"] if one["number"] == found["answer"]["device"])
    return {**found, "chosen": chosen["name"], "nameNow": now["name"], "serialNow": now["identity"]["serial"]}


@renumbered.contrasting("The disk with serial number 2 is gone, and number 3 now has the name `sdb`.",
                        expected="The choice is void. The name does not carry it over to the other disk.",
                        require={"answer": cleared("nameOfAnother"), "aliases": {"/dev/sdb": "8:16 another device"},
                                 "writerMayHaveIt": False}, inputs=INPUTS)
def only_the_name_is_left(work):
    choose(work, two_free_disks(work), "/dev/sdb")
    return check(work, two_free_disks(work, second_gone=True))


# --- OSI-014

clones = ticket("OSI-014")
PARTITION = "00000000-0000-4000-8000-000000000021"


def cloned(work, same_disk_ids=False):
    """The second disk and a copy of it, block for block."""
    records = Records(work)
    second = next(block for block in records.data["after"] if block["name"] == "sdb")
    content = second["content"]["value"] | ({} if same_disk_ids else {"ID_SERIAL": SERIAL.format(3)})
    third_disk(records, content=known(content), **({"wwid": second["wwid"]} if same_disk_ids else {}))
    records.add("sdb1", "sdc1", "8:33", aliases={}, partition={"disk": THIRD, "number": 1, "firstSector": 2048})
    return records


@clones.reference("Two disks that were copied from one image, each with its own serial number. Choose the partition of each.",
                  expected="Each note has the disk and the partition, and finds that one again. The ID of the partition alone names both.",
                  require={"sdb1": ["8:17", SERIAL.format(2), PARTITION], "sdc1": ["8:33", SERIAL.format(3), PARTITION],
                           "idAlone": "ferox-plan: several devices have this identity: "
                                      f"/dev/sdb1 on disk {SERIAL.format(2)}, /dev/sdc1 on disk {SERIAL.format(3)}"}, inputs=INPUTS)
def own_serial_numbers(work):
    seen = {}
    for name in ("sdb1", "sdc1"):
        note = choose(work, cloned(work), f"/dev/{name}", f"{name}.json")["note"]
        found = check(work, cloned(work), f"{name}.json")
        seen[name] = [found["answer"].get("device"), note["keys"]["serial"], note["partition"]]
    return {**seen, "idAlone": choose(work, cloned(work), f"partition:{PARTITION}", "both.json")["refused"]}


@clones.contrasting("The copies also have the same serial number and world wide ID.",
                    expected="Neither can be chosen, by no name. A note from before the copy appeared leads to neither.",
                    require={"refused": ["ferox-plan: /dev/sdb1 cannot be used: another disk has the same identity",
                                         "ferox-plan: /dev/sdc1 cannot be used: another disk has the same identity"],
                             "selectable": [], "answer": cleared("ambiguous"), "writerMayHaveIt": False}, inputs=INPUTS)
def same_serial_number(work):
    choose(work, Records(work), "/dev/sdb1")
    twins = cloned(work, same_disk_ids=True)
    return {**check(work, twins), "refused": [choose(work, twins, f"/dev/{name}", "twin.json")["refused"] for name in ("sdb1", "sdc1")],
            "selectable": inventory(work, twins, "twins.json")[1]["selectable"]}


# --- OSI-015

controller = ticket("OSI-015")


def two_namespaces(work, second="eui.0000000000000002", sequence=5):
    records = Records(work)
    for number, wwid in ((1, "eui.0000000000000001"), (2, second)):
        third_disk(records, f"nvme0n{number}", f"259:{number}", wwid=wwid, sequence=sequence, aliases={},
                   place=f"/devices/virtual/nvme-subsystem/nvme-subsys0/nvme0n{number}",
                   content=known({"ID_SERIAL": "Example_NVMe_CONTROLLER-1"}))
    return records


@controller.reference("Two NVMe disks behind one controller, both with its serial number. Choose the second.",
                      expected="Its own ID is in the note, and only the second is found.",
                      require={"keys": {"serial": "Example_NVMe_CONTROLLER-1", "wwid": "eui.0000000000000002"},
                               "answer": {"state": "same", "device": "259:2"}, "writerMayHaveIt": True}, inputs=INPUTS)
def one_controller(work):
    note = choose(work, two_namespaces(work), "/dev/nvme0n2")["note"]
    return {"keys": note["keys"], **check(work, two_namespaces(work))}


@controller.contrasting("Another disk with an ID of its own has the place and name of the second.",
                        expected="The note does not fit it, although controller, place and name are the same.",
                        require={"answer": cleared("otherIdentity"), "writerMayHaveIt": False,
                                 "aliases": {"/dev/nvme0n2": "259:2 another device"}}, inputs=INPUTS)
def reused_place(work):
    choose(work, two_namespaces(work), "/dev/nvme0n2")
    return check(work, two_namespaces(work, "eui.0000000000000009"))


PLACE = "nvme.1234-4558414d504c45-4558414d504c45-0000000{}"


def without_ids(work, *namespaces):
    """Disks behind one controller that has given them no IDs. The kernel names each by its place."""
    records = Records(work)
    for name, place, sequence in namespaces:
        third_disk(records, f"nvme0n{name}", f"259:{name}", wwid=place and PLACE.format(place), sequence=sequence, aliases={},
                   place=f"/devices/virtual/nvme-subsystem/nvme-subsys0/nvme0n{name}",
                   content=known({"ID_SERIAL": "Example_NVMe_CONTROLLER-1"}))
    return records


@controller.contrasting("Neither disk behind the controller has an ID of its own. Choose the first. Later it is gone, or its place, its "
                        "name or both are used again.",
                        expected="The serial number is the one of the controller, so it is not noted. The first disk is found only as long "
                                 "as it stays, and no other one is taken for it.",
                        require={"keys": {}, "scope": {"state": "thisStart", "reasons": ["noIdentity"]}, "answers": {
                            "stays": {"state": "same", "device": "259:1"}, "gone": cleared("gone"),
                            "placeAgain": cleared("nameOfAnother"), "nameAgain": cleared("nameOfAnother"),
                            "placeAgainElsewhere": cleared("gone")}, "writerMayHaveIt": ["stays"]}, inputs=INPUTS)
def no_ids_of_their_own(work):
    first, second = (1, 1, 5), (2, 2, 6)
    note = choose(work, without_ids(work, first, second), "/dev/nvme0n1", "review.json", "--details-shown")["note"]
    found = {name: check(work, without_ids(work, *now)) for name, now in {
        "stays": (first, second), "gone": (second,), "placeAgain": ((1, 1, 9), second), "nameAgain": ((1, 2, 6),),
        "placeAgainElsewhere": (second, (3, 1, 9))}.items()}
    return {"keys": note["keys"], "scope": note["scope"], "answers": {name: one["answer"] for name, one in found.items()},
            "writerMayHaveIt": [name for name, one in found.items() if one["writerMayHaveIt"]]}


@controller.contrasting("The kernel says nothing at all about the ID of the first disk. In another run there are two ways to it, put "
                        "together by the kernel.", expected="It is the same: nothing is noted that another disk could have.",
                        require={run: {"keys": {}, "scope": {"state": "thisStart", "reasons": ["noIdentity"]},
                                       "answer": cleared("gone")} for run in ("unread", "twoWays")}, inputs=INPUTS)
def no_id_seen(work):
    def two_ways_to_it():
        records = without_ids(work, (1, 1, 5), (3, 1, 7))
        records.mapped("dm-0", "253:0", "259:1", "259:3", **{"class": "multipath", "claimed": known(False),
                                                             "removable": known(False), "diskSequence": known(8)})
        return records

    def seen(records, path):
        note = choose(work, records, path)["note"]
        return {"keys": note["keys"], "scope": note["scope"], "answer": check(work, without_ids(work, (2, 2, 6)))["answer"]}
    return {"unread": seen(without_ids(work, (1, None, 5)), "/dev/nvme0n1"), "twoWays": seen(two_ways_to_it(), "/dev/dm-0")}


# --- OSI-016

ways = ticket("OSI-016")


def two_ways(work, both=True):
    """One disk that is seen as sdb and sdc, and the device that puts them together."""
    records = Records(work)
    records.remove("sdb1")
    third_disk(records, serial=2)
    lower = [SECOND, THIRD] if both else [SECOND]
    records.mapped("dm-0", "253:0", *lower, **{"class": "multipath", "claimed": known(False), "content": known({"ID_SERIAL": SERIAL.format(2)})})
    return records


def write_domains(work, records) -> dict:
    status, output, _ = ferox_plan(work, "choices", "--records", records.save(work, "records.json"))
    answer = inventory(work, records, "records.json")[1]
    return {"choices": [choice["device"] for choice in json.loads(output)["choices"]], "selectable": answer["selectable"],
            "restsOn": next(one["restsOn"] for one in answer["devices"] if one["number"] == "253:0"),
            "reasons": {number: reason_codes(answer, number) for number in (SECOND, THIRD, "253:0")}}


@ways.reference("Two ways to one disk, and a multipath device that has both. Both sides say so.",
                expected="The multipath device is the one choice for the disk, and neither way can be chosen.",
                require={"choices": ["8:0", "253:0"], "selectable": ["253:0"], "restsOn": [SECOND, THIRD],
                         "reasons": {SECOND: ["inUse"], THIRD: ["inUse"], "253:0": []},
                         "keys": {"serial": SERIAL.format(2), "wwid": "naa.5000000000000002"}}, inputs=INPUTS)
def one_disk(work):
    return {**write_domains(work, two_ways(work)), "keys": choose(work, two_ways(work), "/dev/dm-0")["note"]["keys"]}


@ways.contrasting("The multipath device has only the first way, though the second leads to the same disk.",
                  expected="Neither way nor the multipath device can be chosen.",
                  require={"selectable": [], "reasons": {SECOND: ["inUse", "pathsNotReconciled"], THIRD: ["pathsNotReconciled"],
                                                         "253:0": ["pathsNotReconciled"]}}, inputs=INPUTS)
def one_way_is_missing(work):
    return write_domains(work, two_ways(work, both=False))


# --- OSI-017

insertion = ticket("OSI-017")


def in_a_slot(work, sequence=2):
    records = Records(work)
    records.change("sdb", removable=known(True), diskSequence=known(sequence))
    return records


@insertion.reference("Choose a removable disk, and look again while it stays where it is.",
                     expected="It is the same insertion, by the number that the kernel gave it.",
                     require={"scope": {"state": "thisStart", "reasons": ["removable"]}, "sequence": known(2),
                              "answer": {"state": "same", "device": SECOND}, "writerMayHaveIt": True}, inputs=INPUTS)
def stays_in(work):
    note = choose(work, in_a_slot(work), "/dev/sdb")["note"]
    return {"scope": note["scope"], "sequence": note["diskSequence"], **check(work, in_a_slot(work))}


@insertion.contrasting("Another disk with the same IDs is in the same slot, with the next number of the kernel.",
                       expected="The choice is void, although everything on the disk reads the same.",
                       require={"answer": cleared("insertedAgain"), "writerMayHaveIt": False}, inputs=INPUTS)
def equal_spare(work):
    choose(work, in_a_slot(work), "/dev/sdb")
    return check(work, in_a_slot(work, sequence=7))


# --- OSI-018

virtual = ticket("OSI-018")


def in_a_guest(work, start=1):
    records = Records(work)
    records.data |= {"virtualMachine": known(True), "boot": known(f"00000000-0000-4000-8000-00000000b00{start}")}
    return records


@virtual.reference("Choose a disk in a virtual machine, where whoever made the machine typed its serial number.",
                   expected="The note says that it holds for this start only, and why. In this start the disk is found.",
                   require={"scope": {"state": "thisStart", "reasons": ["virtualMachine"]},
                            "answer": {"state": "same", "device": SECOND}, "writerMayHaveIt": True}, inputs=INPUTS)
def this_guest(work):
    note = choose(work, in_a_guest(work), "/dev/sdb")["note"]
    return {"scope": note["scope"], **check(work, in_a_guest(work))}


@virtual.contrasting("A second virtual machine has a disk with the same serial number.",
                     expected="The note does not fit there.",
                     require={"answer": cleared("otherStart"), "writerMayHaveIt": False}, inputs=INPUTS)
def second_guest(work):
    choose(work, in_a_guest(work), "/dev/sdb")
    return check(work, in_a_guest(work, start=2))


# --- OSI-019

hints = ticket("OSI-019")


def labels(work, records, width) -> dict:
    status, output, _ = ferox_plan(work, "choices", "--width", str(width), "--records", records.save(work, "records.json"))
    rows = json.loads(output)["choices"]
    return {"labels": [row["label"] for row in rows], "detailsRequired": [row["detailsRequired"] for row in rows],
            "longest": max(len(row["label"]) for row in rows)}


@hints.reference("Two disks of the same size and model with serial numbers of their own, on a screen of 80 columns.",
                 expected="Each line ends with another end of the serial number, and the whole one is not needed.",
                 require={"labels": ["/dev/sda           64.0 GiB  Example Disk …0001", "/dev/sdb           64.0 GiB  Example Disk …0002"],
                          "detailsRequired": [False, False], "status": 0}, inputs=INPUTS)
def two_equal_models(work):
    return {**labels(work, Records(work), 80), "status": choose(work, Records(work), "/dev/sdb")["status"]}


def differ_at_the_start(work):
    records = Records(work)
    records.content("sda", ID_SERIAL="A" + "0" * 40)
    records.content("sdb", ID_SERIAL="B" + "0" * 40)
    return records


@hints.contrasting("The serial numbers differ only in the first of 41 characters, on a screen of 60 columns.",
                   expected="The lines are marked, and a disk cannot be chosen by its name until the whole IDs were shown.",
                   require={"detailsRequired": [True, True], "byName": "ferox-plan: /dev/sdb looks like another disk but for its name; "
                                                                      "show the whole IDs first, or name it by one",
                            "afterDetails": "sdb", "byId": "sdb", "wideScreen": [False, False], "wholeIdsShown": True}, inputs=INPUTS)
def too_narrow(work):
    records = differ_at_the_start(work)
    narrow = ("--width", "60")
    details = ferox_plan(work, "disks", "--details", *narrow, "--records", records.save(work, "records.json"))[1]
    return {**labels(work, records, 60), "byName": choose(work, records, "/dev/sdb", "a.json", *narrow)["refused"],
            "afterDetails": choose(work, records, "/dev/sdb", "b.json", *narrow, "--details-shown")["note"]["name"],
            "byId": choose(work, records, "serial:B" + "0" * 40, "c.json", *narrow)["note"]["name"],
            "wholeIdsShown": all(f"serial: {letter}{'0' * 40}\n" in details for letter in "AB"),
            "wideScreen": labels(work, records, 100)["detailsRequired"]}


# --- OSI-020

stale = ticket("OSI-020")


@stale.reference("Choose a disk, and look for it when nothing has changed.",
                 expected="The note names the last observation, and a writer may have the disk.",
                 require={"sameGeneration": True, "answer": {"state": "same", "device": SECOND}, "writerMayHaveIt": True}, inputs=INPUTS)
def last_observation(work):
    note = choose(work, Records(work), "/dev/sdb")["note"]
    last = inventory(work, Records(work), "last.json")[1]["observation"]
    return {"sameGeneration": note["generation"] == last["generation"], **check(work, Records(work))}


@stale.contrasting("Before the lookup, the inventory is renewed: a file system was mounted that has nothing to do with the disk.",
                   expected="The disk is found, but the note is about an older observation, so no writer may have it.",
                   require={"sameGeneration": False, "writerMayHaveIt": False,
                            "answer": {"state": "reviewAgain", "device": SECOND, "changes": ["observation"]}}, inputs=INPUTS)
def renewed_inventory(work):
    note = choose(work, Records(work), "/dev/sdb")["note"]
    newer = Records(work)
    newer.mount("40 20 0:40 / /run/example rw - tmpfs tmpfs rw")
    last = inventory(work, newer, "newer.json")[1]["observation"]
    return {"sameGeneration": note["generation"] == last["generation"], **check(work, newer)}
