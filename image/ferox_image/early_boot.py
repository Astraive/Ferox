"""What has to work before the live root is mounted: image/early-boot.json against a kernel and an initramfs.

See docs/architecture/early-boot.md. Whatever the start needs has to be built into the kernel or lie in the initramfs.
A file that is only in the packed root comes too late to help with opening it.
"""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
import struct

from . import modules
from .documents import Diagnostic, Refusal, pointer, refuse
from .initramfs import ENCODINGS, Rule
from .kernel import OPTION, KernelReview, envelope
from .lock import NAME, RELATIVE_PATH, Fields, check_unique

POLICY = "ferox-early-boot"
KERNEL, INITRAMFS, ROOT = "kernel", "initramfs", "root"
# The compressions that mksquashfs can write, by their number in the superblock. Linux has no decoder for lzma.
SQUASHFS = {1: ("gzip", "CONFIG_SQUASHFS_ZLIB"), 2: ("lzma", None), 3: ("lzo", "CONFIG_SQUASHFS_LZO"),
            4: ("xz", "CONFIG_SQUASHFS_XZ"), 5: ("lz4", "CONFIG_SQUASHFS_LZ4"), 6: ("zstd", "CONFIG_SQUASHFS_ZSTD")}


@dataclass(frozen=True)
class Stage:
    id: str
    does: str
    needs: tuple[str, ...]  # facilities of the kernel review, or single options
    opens: str | None  # the place whose files can be used from the next stage on


@dataclass(frozen=True)
class Device:
    device: str
    alias: str
    driver: str


@dataclass(frozen=True)
class Transport:
    id: str
    status: str
    targets: tuple[str, ...]
    path: tuple[Device, ...]


@dataclass(frozen=True)
class EarlyFirmware:
    name: str
    consumer: str
    package: str
    source: str


@dataclass(frozen=True)
class Policy:
    archive: str
    payload: tuple[str, str]
    stages: tuple[Stage, ...]
    consoles: Mapping[str, str]  # the facility of each console device
    backing: tuple[str, ...]
    layer: tuple[str, ...]
    persistent: tuple[str, ...]
    transports: tuple[Transport, ...]
    unused: Mapping[str, str]
    early_firmware: tuple[EarlyFirmware, ...]
    late_firmware: Mapping[str, str]
    absent_firmware: Mapping[tuple[str, str], str]  # why a driver is packed without the file it asks for
    entry: str
    commands: tuple[str, ...]  # what the kernel, /init and the hooks start by name
    directories: tuple[str, ...]
    contents: tuple[Rule, ...]


def decode(data: bytes) -> Policy:
    value = envelope(data, POLICY)
    found: list[Diagnostic] = []
    top = Fields(found, value, (), "kind schemaVersion archive payload stages consoles volatile transports unusedModules "
                 "firmware entry commands directories contents")

    def rows(of: Fields, name: str, required: str, optional: str = "") -> list[Fields]:
        return [Fields(found, item, (*of.path, name, number), required, optional)
                for number, item in enumerate(of.items(name))]

    payload = Fields(found, value.get("payload"), ("payload",), "format compression")
    volatile = Fields(found, value.get("volatile"), ("volatile",), "backing layer persistent")
    firmware = Fields(found, value.get("firmware"), ("firmware",), "early late absent")
    needs = rf"{OPTION}|{NAME}"
    policy = Policy(
        archive=top.text("archive", choices=tuple(ENCODINGS)),
        payload=(payload.text("format", choices=("squashfs",)), payload.text("compression")),
        stages=tuple(Stage(row.text("id", NAME), row.text("does"), row.strings("needs", needs), row.optional_text("opens"))
                     for row in rows(top, "stages", "id does needs", "opens")),
        consoles={row.text("device"): row.text("needs", NAME) for row in rows(top, "consoles", "device needs use")},
        backing=volatile.strings("backing", OPTION), layer=volatile.strings("layer", OPTION),
        persistent=volatile.strings("persistent"),
        transports=tuple(Transport(row.text("id", NAME), row.text("status", choices=("required", "proposed")),
                                   row.names("targets"),
                                   tuple(Device(item.text("device"), item.text("alias"), item.text("driver"))
                                         for item in rows(row, "path", "device alias driver")))
                         for row in rows(top, "transports", "id status targets path")),
        unused={row.text("module"): row.text("reason") for row in rows(top, "unusedModules", "module reason")},
        early_firmware=tuple(EarlyFirmware(*map(row.text, ("name", "consumer", "package", "source")))
                             for row in rows(firmware, "early", "name consumer package source")),
        late_firmware={row.text("package", NAME): row.text("reason") for row in rows(firmware, "late", "package reason")},
        absent_firmware={(row.text("driver"), row.text("name")): row.text("reason")
                         for row in rows(firmware, "absent", "driver name reason")},
        entry=top.text("entry", RELATIVE_PATH), commands=top.strings("commands", RELATIVE_PATH),
        directories=top.strings("directories", RELATIVE_PATH),
        contents=tuple(Rule(row.strings("paths"), row.text("consumer"), row.optional_text("source"),
                            row.optional_text("generated"))
                       for row in rows(top, "contents", "paths consumer", "source generated")))
    check_unique(found, "stages", [(stage.id, "") for stage in policy.stages])
    if [stage.opens for stage in policy.stages if stage.opens] != [INITRAMFS, ROOT]:
        top.wrong("invalid-value", "stages", "one stage has to open the initramfs, and a later one the root")
    if found:
        raise Refusal(found)
    return policy


# Capabilities, and where they come from.

@dataclass(frozen=True)
class Places:
    """What each place holds: the options of the kernel, and the module files of the initramfs and the root."""
    options: Mapping[str, str]
    initramfs: frozenset[str]
    root: frozenset[str] = frozenset()

    def of(self, option: str, value: str, module: str | None) -> tuple[str, str] | None:
        """The place that provides an option and what does it there; None when nothing does."""
        built = self.options.get(option, "n")
        if built not in ("n", "m"):
            return (KERNEL, "built in") if built == value or value == "m" else None
        if built == "m" and module:
            return next(((name, module) for name, files in ((INITRAMFS, self.initramfs), (ROOT, self.root))
                         if module in files), None)
        return None


def requirements(review: KernelReview, target: str) -> dict[str, tuple[str, str, str | None]]:
    """Each option that a target needs, with its value, facility and module file."""
    row = next((row for row in review.targets if row.id == target), None)
    if row is None:
        raise refuse("unsupported-target", "/targets", "no reviewed target row has this name", subject=target)
    facilities = {item.id: item for item in review.facilities}
    return {option: (value, name, facilities[name].modules.get(option))
            for name in row.needs for option, value in facilities[name].options.items()}


def opened(policy: Policy) -> dict[str, int]:
    """The number of the stage that opens each place. The kernel is there before the first one."""
    return {KERNEL: -1} | {stage.opens: number for number, stage in enumerate(policy.stages) if stage.opens}


def sequence(policy: Policy, review: KernelReview, target: str, places: Places) -> dict:
    """Place every need of a target in the start sequence. Each has to be there before its first use."""
    needed = requirements(review, target)
    found, rows, covered = [], [], set()
    for number, stage in enumerate(policy.stages):
        provided = {}
        for option, (value, facility, module) in needed.items():
            if option not in stage.needs and facility not in stage.needs:
                continue
            covered.add(option)
            place = places.of(option, value, module)
            if place is None:
                found.append(Diagnostic("missing-capability", pointer("stages", stage.id), f"needs {option}={value}"
                                        + (f" as {module}" if module else "") + ", and neither the kernel nor the "
                                        "initramfs has it", subject=option, related=(target, facility)))
                continue
            opens = opened(policy)[place[0]]
            if opens >= number:
                found.append(Diagnostic("unsatisfied-cycle", pointer("stages", stage.id), f"{stage.id} needs {place[1]}, "
                                        f"which is only in the {place[0]}, and {policy.stages[opens].id} opens that "
                                        f"after {stage.id}", subject=option,
                                        related=(f"stage {stage.id}", place[1], f"place {place[0]}",
                                                 f"stage {policy.stages[opens].id}",
                                                 *((f"stage {stage.id}",) if opens > number else ()))))
            provided[option] = {"place": place[0], "provider": place[1]}
        rows.append({"stage": stage.id, "needs": provided})
    for option, (_, facility, _) in needed.items():
        if option not in covered:
            found.append(Diagnostic("unplaced-need", "/stages", "no stage uses it, so its order is unknown",
                                    subject=option, related=(target, facility)))
    if found:
        raise Refusal(found)
    return {"target": target, "stages": rows}


def live_targets(policy: Policy) -> tuple[str, ...]:
    return tuple(sorted({target for transport in policy.transports for target in transport.targets}))


def early_modules(policy: Policy, review: KernelReview) -> dict[str, str]:
    """The drivers that have to be in the initramfs as modules, each with its first consumer."""
    result: dict[str, str] = {}
    for target in live_targets(policy):
        for option, (value, facility, module) in requirements(review, target).items():
            if value == "m" and module and (stage := next(
                    (stage for stage in policy.stages if option in stage.needs or facility in stage.needs), None)):
                result.setdefault(modules.canonical(module.rsplit("/", 1)[-1].partition(".")[0]), f"stage {stage.id}")
    for transport in policy.transports:
        for item in transport.path:
            result.setdefault(item.driver, f"transport {transport.id}: {item.device}")
    return result | {name: f"unused: {reason}" for name, reason in policy.unused.items()}


def controller_graph(transport: Transport, tree: modules.Tree) -> dict:
    """Follow one transport from its controller to the file system. The drivers themselves say which devices they take."""
    found, links = [], []
    for item in transport.path:
        try:
            place = modules.provider(tree, item.driver)
        except Refusal:
            found.append(Diagnostic("missing-capability", pointer("transports", transport.id), f"{item.device} needs "
                                    f"{item.driver}, which is neither built in nor in the initramfs", subject=item.driver,
                                    related=(item.alias,)))
            continue
        if not any(fnmatchcase(item.alias, pattern) for pattern in tree.aliases(item.driver)):
            found.append(Diagnostic("unmatched-device", pointer("transports", transport.id), f"{item.driver} does not take "
                                    f"{item.device}", subject=item.driver, related=(item.alias,)))
        links.append({"device": item.device, "alias": item.alias, "driver": item.driver, "provider": place,
                      "needs": [name for name in modules.closure(tree, [item.driver]).names if name != item.driver]})
    if found:
        raise Refusal(found)
    return {"transport": transport.id, "status": transport.status, "path": links}


# The payload, the volatile layer and the consoles.

def payload_matrix(options: Mapping[str, str]) -> list[dict]:
    return [{"format": "squashfs", "compression": name, "option": option,
             "readable": options.get("CONFIG_SQUASHFS", "n") != "n" and option is not None and options.get(option) == "y"}
            for name, option in SQUASHFS.values()]


def check_payload(format_name: str, compression: str, options: Mapping[str, str]) -> dict:
    row = next((row for row in payload_matrix(options)
                if (row["format"], row["compression"]) == (format_name, compression)), None)
    if row is None or not row["readable"]:
        decoder = row["option"] if row else None
        raise refuse("missing-decoder", "/payload/compression", f"the early kernel cannot read {format_name} with "
                     f"{compression}: " + (f"{decoder} is not set" if decoder else "Linux has no such decoder"),
                     subject=decoder or f"{format_name}/{compression}")
    return row


def read_payload(head: bytes) -> tuple[str, str]:
    """The format and compression that a packed root names in its first bytes."""
    if head[:4] != b"hsqs" or len(head) < 22:
        raise refuse("unknown-payload", "/payload/format", f"starts with {head[:4].hex()}, which is not SquashFS")
    number, = struct.unpack_from("<H", head, 20)
    return "squashfs", SQUASHFS.get(number, (f"compression {number}", None))[0]


def volatile_backend(policy: Policy, review: KernelReview, target: str, places: Places, commands: Iterable[str]) -> dict:
    """The memory layer for changes. If it cannot be made, the start has to stop: a disk never takes its place."""
    needed = requirements(review, target)
    found, parts = [], {}
    for role, options in (("backing", policy.backing), ("layer", policy.layer)):
        for option in options:
            value, _, module = needed.get(option, ("y", "", None))
            place = places.of(option, value, module)
            if place is None or place[0] == ROOT:
                found.append(Diagnostic("missing-temporary-storage", pointer("volatile", role), "is not there before the "
                                        "first write; the start stops, and no persistent store is chosen", subject=option,
                                        related=(target,)))
            else:
                parts[option] = {"role": role, "place": place[0], "provider": place[1]}
    for command in commands:
        for word in command.split():
            if word.partition("=")[0] in policy.persistent:
                found.append(Diagnostic("persistent-store", "/volatile/persistent", "a boot entry asks for a store on a disk",
                                        subject=word))
    if found:
        raise Refusal(found)
    return {"parts": parts, "persistentStore": None}


def console_record(policy: Policy, review: KernelReview, device: str, places: Places) -> dict:
    """From which stage on a console can show anything. A gap at the start holds the row."""
    facility = next((item for item in review.facilities if item.id == policy.consoles.get(device)), None)
    if facility is None:
        raise refuse("unknown-console", "/consoles", "the policy names no facility for it", subject=device)
    provided = {option: places.of(option, value, facility.modules.get(option))
                for option, value in facility.options.items()}
    missing = sorted(option for option, place in provided.items() if place is None)
    first = len(policy.stages) if missing else max(opened(policy)[place[0]] for place in provided.values()) + 1
    return {"console": device, "facility": facility.id, "missing": missing,
            "providers": {option: place[1] for option, place in provided.items() if place},
            "unobservable": [stage.id for stage in policy.stages[:first]],
            "decision": "hold" if first else "approved"}

