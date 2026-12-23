"""What is in a finished ISO: one packed root, the boot files, and the medium's own data. And how two ISOs differ."""
from collections.abc import Mapping
from fnmatch import fnmatchcase
from pathlib import Path
import gzip
import hashlib
import json
import re
import struct

from . import inventory, iso_layout
from .acquire import file_digest
from .documents import Diagnostic, Refusal, parse_json, refuse
from .lock import Fields
from .root_ledger import PROFILE_STATE

BLOCK = 1 << 20
SQUASHFS = b"hsqs"
COMPRESSION = {1: "gzip", 2: "lzma", 3: "lzo", 4: "xz", 5: "lz4", 6: "zstd"}
ROLES = ("root", "boot", "record")
# The layers of a comparison, from the cause to the result.
LAYERS = ("input-set", "root-entry", "loader-asset", "media-metadata", "output-bytes")


# --- The planned layout -----------------------------------------------------------


def read_layout(data: bytes) -> dict:
    """image/media-layout.json: which files a medium and its EFI partition have, what each is for, who makes and who reads it."""
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "schemaVersion kind root boot records partition")
    if top.value.get("schemaVersion") != 2:
        top.wrong("unknown-version", "schemaVersion", "only version 2 is defined")
    root = Fields(found, top.value.get("root"), ("root",), "path compression blockSize owner consumer notKept")
    for key in ("path", "compression", "owner", "consumer"):
        root.text(key)
    if not isinstance(root.value.get("notKept"), dict) or not all(
            isinstance(use, str) and use for use in root.value["notKept"].values()):
        root.wrong("wrong-type", "notKept", "must be an object of attributes with a reason each")
    for part in ("boot", "records", "partition"):
        rows = top.value.get(part)
        if not isinstance(rows, dict):
            top.wrong("wrong-type", part, "must be an object of path patterns")
            continue
        for pattern, row in rows.items():
            fields = Fields(found, row, (part, pattern), "use owner consumer")
            for key in ("use", "owner", "consumer"):
                fields.text(key)
    if found:
        raise Refusal(found)
    return top.value


def check_policy(layout: Mapping, rows: Mapping[str, dict]) -> dict:
    """One root without a profile is all that is approved: no second one in the layout, and no trace of a choice in the first."""
    first = layout["root"]["path"]
    ending = first[first.rindex("."):]
    roots = [first, *(name for part in ("boot", "records") for name in layout[part] if name.endswith(ending))]
    profiles = [path for path in rows if PROFILE_STATE.fullmatch(path)]
    if found := [
            *(Diagnostic("unapproved-edition", "/roots", "a second root would be another edition", subject=name,
                         related=(first,)) for name in roots[1:]),
            *(Diagnostic("unapproved-edition", f"/{path}", "is the state of an optional profile", subject=path)
              for path in profiles)
    ]:
        raise Refusal(found)
    return {"roots": roots, "profiles": profiles}


def check_layout(layout: Mapping, files: Mapping[str, Mapping[str, int]], iso: Path) -> dict[str, str]:
    """The role of every file. One root, every planned entry, and nothing that the plan does not name."""
    roles, found = {}, []
    with iso.open("rb") as stream:
        for name, place in files.items():
            stream.seek(place["start"])
            packed = stream.read(4) == SQUASHFS
            if name == layout["root"]["path"]:
                roles[name] = "root"
                if not packed:
                    found.append(Diagnostic("invalid-root", name, "is no squashfs file system", subject=name))
            elif packed:
                found.append(Diagnostic("second-root", name, "is another packed root", subject=name,
                                        related=(layout["root"]["path"],)))
            elif role := next((role for role, part in (("boot", "boot"), ("record", "records"))
                               if any(fnmatchcase(name, pattern) for pattern in layout[part])), None):
                roles[name] = role
            else:
                found.append(Diagnostic("unplanned-file", name, "image/media-layout.json does not name it", subject=name))
    if layout["root"]["path"] not in files:
        found.append(Diagnostic("missing-root", layout["root"]["path"], "the medium has no root", subject="root"))
    for part in ("boot", "records"):
        found += [Diagnostic("missing-entry", pattern, f"is not on the medium: {row['use']}", subject=pattern)
                  for pattern, row in layout[part].items() if not any(fnmatchcase(name, pattern) for name in files)]
    if found:
        raise Refusal(found)
    return roles


def read_extent(iso: Path, place: Mapping[str, int]) -> bytes:
    with iso.open("rb") as stream:
        stream.seek(place["start"])
        return stream.read(place["bytes"])


def identity_of(medium: Mapping[str, str]) -> str:
    """The identity of a medium, from its volume descriptor, as blkid and the boot entries spell it."""
    return "-".join(re.fullmatch(r"(\d{4})(\d\d)(\d\d)(\d\d)(\d\d)(\d\d)(\d\d).*", medium["modified"]).groups())


def check_search(iso: Path, files: Mapping[str, Mapping[str, int]], medium: Mapping[str, str]) -> str:
    """The boot entries must look for this very medium by its identity, never by the name of a device."""
    identity, found = identity_of(medium), []
    entries = {name: read_extent(iso, place).decode("utf-8", "replace") for name, place in files.items()
               if name.endswith((".cfg", ".conf"))}
    searches = {name: set(re.findall(r"archisosearchuuid=(\S+)", text)) for name, text in entries.items()}
    for name, wanted in searches.items():
        if wanted - {identity}:
            found.append(Diagnostic("other-medium", name, f"looks for {sorted(wanted)}, not {identity}", subject=name))
        if re.search(r"archiso(?:device|label)=|root=/dev/", entries[name]):
            found.append(Diagnostic("device-name", name, "looks for a device or a label, which can change", subject=name))
    if not any(searches.values()):
        found.append(Diagnostic("no-search", "/", "no boot entry says which medium it belongs to"))
    if f"/boot/{identity}.uuid" not in files:
        found.append(
            Diagnostic("missing-entry", f"/boot/{identity}.uuid", "the mark that the initramfs looks for", subject=identity))
    if found:
        raise Refusal(found)
    return identity


# --- A finished ISO ----------------------------------------------------------------


def volume(iso: Path) -> dict[str, str]:
    """The texts and dates of the primary volume descriptor."""
    with iso.open("rb") as stream:
        stream.seek(16 * iso_layout.SECTOR)
        data = stream.read(iso_layout.SECTOR)
    fields = {"system": (8, 40), "label": (40, 72), "set": (190, 318), "publisher": (318, 446), "preparer": (446, 574),
              "application": (574, 702), "created": (813, 830), "modified": (830, 847), "expires": (847, 864),
              "effective": (864, 881)}
    return {name: data[start:end].decode("latin-1").rstrip(" \0") for name, (start, end) in fields.items()}


def packed_root(iso: Path, place: Mapping[str, int]) -> dict[str, object]:
    """The header of a squashfs file system."""
    with iso.open("rb") as stream:
        stream.seek(place["start"])
        header = stream.read(96)
    inodes, made, block, _, compression = struct.unpack("<IIIIH", header[4:22])
    bits, = struct.unpack("<H", header[24:26])
    major, minor = struct.unpack("<HH", header[28:32])
    return {"format": f"squashfs {major}.{minor}", "compression": COMPRESSION.get(compression, str(compression)),
            "blockSize": block, "flags": bits, "inodes": inodes, "made": made, "bytes": place["bytes"],
            "digest": digest_of(iso, place)}


def digest_of(iso: Path, place: Mapping[str, int]) -> str:
    digest, left = hashlib.sha256(), place["bytes"]
    with iso.open("rb") as stream:
        stream.seek(place["start"])
        while left:
            data = stream.read(min(left, BLOCK))
            if not data:
                raise refuse("incomplete-iso", "/", f"{iso.name} ends inside one of its files", subject=iso.name)
            digest.update(data)
            left -= len(data)
    return "sha256:" + digest.hexdigest()


def reconcile(planned: Mapping[str, dict], packed: Mapping[str, dict]) -> list[Diagnostic]:
    """The packed root against the root it was made from: every path, byte, owner, mode, time and attribute."""
    codes = {"added": "unexpected-path", "removed": "dropped-path", "changed": "changed-path"}
    return [Diagnostic(codes[row["change"]], f"/{row['path']}", f"{row.get('fields', 'not in both')}", subject=row["path"])
            for row in inventory.differences(planned, packed)]


def check_unpacked(described: Mapping, packed: Path) -> None:
    """The root that was compared has to come from the very file that is on the medium."""
    wanted, digest = described["root"]["packing"]["digest"], file_digest(packed)
    if digest != wanted:
        raise refuse("other-root", "/root", f"the unpacked root is of {digest}, the medium has {wanted}", subject=packed.name)


def without_attributes(rows: Mapping[str, dict], names: Mapping[str, str]) -> tuple[inventory.Inventory, dict[str, list[str]]]:
    """Leave out attributes that the packing is known not to keep. Returns the rest, and which path loses which."""
    kept, lost = {}, {}
    for path, row in rows.items():
        if gone := sorted(row.get("attributes", {}).keys() & names.keys()):
            lost[path] = gone
            left = {name: value for name, value in row["attributes"].items() if name not in names}
            row = {key: value for key, value in row.items() if key != "attributes"} | ({"attributes": left} if left else {})
        kept[path] = row
    return kept, lost


def describe(iso: Path, layout: Mapping, built: Mapping[str, dict], packed: Mapping[str, dict], epoch: int) -> dict:
    """Everything that a comparison or a reviewer needs to know about a finished ISO, after checking it against its plan."""
    files, times = iso_layout.files(iso)
    roles = check_layout(layout, files, iso)
    medium = volume(iso)
    identity = check_search(iso, files, medium)
    root = packed_root(iso, files[layout["root"]["path"]])
    policy = layout["root"]
    if (root["compression"], root["blockSize"]) != (policy["compression"], policy["blockSize"]):
        raise refuse("other-packing", "/root", f"is {root['compression']} in blocks of {root['blockSize']}", subject="root")
    check_policy(layout, packed)
    planned, lost = without_attributes(inventory.normalized(built, epoch), policy["notKept"])
    if problems := reconcile(planned, packed):
        raise Refusal(problems)
    structure = iso_layout.inspect(iso)
    loader = {name: digest_of(iso, files[name]) for name, role in roles.items() if role == "boot"}
    for part in structure["partitions"]:
        if part["efiSystem"]:
            loader[f"partition {part['number']}, for UEFI"] = digest_of(iso, part)
    with iso.open("rb") as stream:
        start = stream.read(512)
        loader["boot code of the first sector"] = "sha256:" + hashlib.sha256(start[:440]).hexdigest()
        stream.seek(0)
        blocks = []
        while data := stream.read(BLOCK):
            blocks.append(hashlib.sha256(data).hexdigest()[:16])
    return {
        "kind": "ferox-image-contents", "schemaVersion": 1,
        "image": {"filename": iso.name, "digest": file_digest(iso), "bytes": iso.stat().st_size},
        "epoch": epoch,
        "root": {"identity": inventory.identity(packed), "packing": root, "notKept": lost, "paths": packed},
        "loader": loader,
        "media": {"identity": identity, "volume": medium, "diskSignature": start[440:444].hex(), **structure,
                  "files": {name: {**files[name], "role": roles[name]} for name in files}, "times": times,
                  "records": {name: digest_of(iso, files[name]) for name, role in roles.items() if role == "record"}},
        "blocks": {"bytes": BLOCK, "digests": blocks},
    }


def write(value: Mapping, path: Path) -> None:
    """Compressed, and the same bytes for the same contents. Only ASCII, so odd names survive as escapes."""
    text = {key: item for key, item in value.items() if key != "root"}
    root = {**value["root"], "paths": None}
    body = json.dumps({**text, "root": root}, sort_keys=True, indent=1)
    assert body.count('"paths": null') == 1
    body = body.replace('"paths": null', '"paths": ' + inventory.encode(value["root"]["paths"]).decode("ascii").strip())
    path.write_bytes(gzip.compress(body.encode("ascii") + b"\n", 9, mtime=0))


def read(path: Path) -> dict:
    value = json.loads(gzip.decompress(path.read_bytes()))
    if not isinstance(value, dict) or value.get("kind") != "ferox-image-contents" or value.get("schemaVersion") != 1:
        raise refuse("unreadable-contents", "/", f"{path} is no description of an image")
    return value


# --- Two builds ---------------------------------------------------------------------


def plain(before: Mapping, after: Mapping) -> list[dict]:
    return [{"path": key, "values": [before.get(key), after.get(key)]} for key in sorted(before.keys() | after.keys())
            if before.get(key) != after.get(key)]


LISTS = ("build/components", "tools/buildRoot", "tools/host")
COUNTS = ("sourceDateEpoch", "inputs/objects/fromStore")


def input_tuple(receipt: Mapping) -> dict:
    """What decides the bytes of an image. Two builds are only comparable when all of it is equal."""
    return {"job": receipt["build"]["components"], "lock": receipt["inputs"]["lock"]["identity"],
            "tools": receipt["tools"]["buildRoot"], "epoch": receipt["sourceDateEpoch"]}


def lacking(receipt: Mapping) -> list[str]:
    """Where a build receipt does not say what a pair is judged by."""
    def there(place: str) -> bool:
        value: object = receipt
        for part in place.split("/"):
            value = value.get(part) if isinstance(value, Mapping) else None
        return isinstance(value, bool) if place == "build/resumed" else type(value) is int if place in COUNTS else (
            isinstance(value, Mapping) if place in LISTS else isinstance(value, str)) and bool(value)
    return [place for place in ("build/id", "build/resumed", "inputs/lock/identity", "image/sha256", *LISTS, *COUNTS)
            if not there(place)]


def pairing(first: Mapping, second: Mapping) -> dict:
    """May two build receipts stand for two independent clean builds of the same inputs?

    "blocked": a receipt lacks something that the answer needs, so there is none yet. "duplicate": one run of a build, so
    nothing was repeated. "incomparable": other inputs, or a run that did not start from nothing. Else "eligible". The digests
    of the images have to be there, and decide nothing here. What may differ is listed, not judged: whether inputs came from an
    earlier download, and the tools of the two computers.
    """
    receipts = (first, second)
    if gaps := [(number, place) for number, receipt in enumerate(receipts) for place in lacking(receipt)]:
        return {"status": "blocked", "reasons": [{
            "code": "missing-evidence", "at": f"/{number}/{place}", "why": "the receipt does not say it"} for number, place in gaps]}
    same = first["build"]["id"] == second["build"]["id"]
    reasons = [{"code": "same-build", "at": "/build/id", "why": "both receipts are of one build"}] if same else []
    reasons += [{
        "code": "resumed-build", "at": f"/{number}/build/resumed", "why": "a build that went on after a stop is no clean one"
    } for number, receipt in enumerate(receipts) if receipt["build"]["resumed"]]
    reasons += [{"code": "other-inputs", "at": f"/{row['path']}", "why": f"{row['values'][0]} and {row['values'][1]}"}
                for row in plain(*map(input_tuple, receipts))]
    return {
        "status": "duplicate" if same else "incomparable" if reasons else "eligible", "reasons": reasons,
        "runs": [receipt["build"]["id"] for receipt in receipts],
        "coldOrigin": [not receipt["build"]["resumed"] for receipt in receipts], "variance": {
            "inputsFromEarlierDownload": [receipt["inputs"]["objects"]["fromStore"] for receipt in receipts],
            "hostTools": plain(*(receipt["tools"]["host"] for receipt in receipts))
        }
    }


def compare(first: Mapping, second: Mapping, receipts: tuple[Mapping, Mapping]) -> dict:
    """Compare two builds, the digests first. Only equal bytes of independent builds are a match.

    A difference is put into the layer where it starts, but naming a cause never turns it into a match.
    """
    pair = pairing(*receipts)
    problems = [Diagnostic(row["code"], row["at"], row["why"]) for row in pair["reasons"] if row["code"] != "other-inputs"]
    if pair["status"] == "blocked":
        raise Refusal(problems)
    problems += [Diagnostic("other-image", f"/{number}/image", "the receipt is not of this image")
                 for number, (receipt, side) in enumerate(zip(receipts, (first, second)))
                 if f"sha256:{receipt['image']['sha256']}" != side["image"]["digest"]]
    if problems:
        raise Refusal(problems)
    inputs = [input_tuple(receipt) for receipt in receipts]
    layers = {
        "input-set": plain(*inputs),
        "root-entry": inventory.differences(first["root"]["paths"], second["root"]["paths"]),
        "loader-asset": plain(first["loader"], second["loader"]),
        "media-metadata": plain(first["root"]["packing"], second["root"]["packing"])
        + [row for part in ("volume", "times", "files", "records") for row in plain(first["media"][part], second["media"][part])]
        + plain({key: first["media"][key] for key in ("identity", "diskSignature", "catalog", "partitions", "mbrBootCode")},
                {key: second["media"][key] for key in ("identity", "diskSignature", "catalog", "partitions", "mbrBootCode")}),
        "output-bytes": [],
    }
    same = first["image"]["digest"] == second["image"]["digest"] and first["image"]["bytes"] == second["image"]["bytes"]
    if not same:
        blocks = [side["blocks"]["digests"] for side in (first, second)]
        wrong = [number for number in range(max(map(len, blocks)))
                 if [side[number:number + 1] for side in blocks][0] != [side[number:number + 1] for side in blocks][1]]
        layers["output-bytes"] = [{
            "path": first["image"]["filename"], "values": [first["image"]["digest"], second["image"]["digest"]],
            "blocksOfBytes": first["blocks"]["bytes"], "blocks": ranges(wrong)
        }]
    matched = same and not layers["input-set"]
    return {
        "kind": "ferox-build-comparison", "schemaVersion": 1,
        "builds": [{"id": receipt["build"]["id"], "root": receipt["build"]["root"], "revision": receipt["source"]["revision"],
                    "image": receipt["image"]["sha256"]} for receipt in receipts],
        "pair": pair,
        "identicalBytes": same,
        "status": "reproduced" if matched else "unresolved",
        "gate": "none" if matched else "the two builds are no evidence for reproducibility until the bytes are equal",
        "firstLayer": next((name for name in LAYERS if layers[name]), None),
        "layers": layers,
    }


def ranges(numbers: list[int]) -> list[list[int]]:
    result: list[list[int]] = []
    for number in numbers:
        if result and result[-1][1] == number - 1:
            result[-1][1] = number
        else:
            result.append([number, number])
    return result
