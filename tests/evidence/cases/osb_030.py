"""OSB-030: a package for any architecture is data, and a native one runs on the target."""
import io
import struct
import tarfile

import evidence
from ferox_image import assets, targets
from ferox_image.documents import sha256
from ferox_image.lock import Package

ticket = evidence.Ticket(
    "OSB-030", "Asset classification sample",
    limits=("The packages are made up here, and their programs are ELF headers only.",
            "Programs are recognized by their ELF header. Scripts, Windows programs and members of static libraries "
            "are not examined.",
            "The workflow check-toolchain.yml runs the same check on every package that the lock names."))
POLICY = "image/targets.json"
INTEL, ARM = 62, 183


def program(machine: int) -> bytes:
    return b"\x7fELF" + bytes((2, 1, 1)) + bytes(9) + struct.pack("<HHI", 3, machine, 1) + bytes(40)


def offer(work, name: str, architecture: str, files: dict[str, bytes]) -> dict:
    """Pack the files as a pacman package that is locked with this architecture, and classify it."""
    path = work / f"{name}-1-1-{architecture}.pkg.tar"
    with tarfile.open(path, "w", format=tarfile.USTAR_FORMAT) as archive:
        for member, data in {".PKGINFO": f"pkgname = {name}\narch = {architecture}\n".encode(), **files}.items():
            entry = tarfile.TarInfo(member)
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    package = Package(target="image", repository="extra", name=name, version="1-1", architecture=architecture,
                      base=name, filename=path.name, size=path.stat().st_size, digest=sha256(path.read_bytes()),
                      licenses=(), requires=(), redistribution="unreviewed")
    policy, admitted = targets.decode((work / "targets.json").read_bytes()), []
    refused = evidence.refusals(lambda: admitted.append(assets.classify(policy, package, path)))
    return {"rule": admitted[0]["rule"] if admitted else None, "refused": refused}


@ticket.reference("Offer a package of time zone data for any architecture and a native x86_64 program.",
                  expected="Each is admitted under the rule for what it is.",
                  require={"data": {"rule": "portable-data", "refused": []},
                           "program": {"rule": "native-programs", "refused": []}}, inputs=(POLICY,))
def data_beside_a_program(work):
    return {"data": offer(work, "zones", "any", {"usr/share/zones/utc": b"UTC0\n"}),
            "program": offer(work, "tool", "x86_64", {"usr/bin/tool": program(INTEL)})}


@ticket.contrasting("Put an aarch64 program into a package for any architecture; then an x86_64 one.",
                    expected="The wrong program is named before anything is unpacked. The label does not admit a "
                             "matching one either.",
                    require={
                        "otherProcessor": {"rule": None, "refused": [
                            {"code": "mismatched-executable", "path": "/usr/share/zones/tool",
                             "subject": "image:extra/zones", "related": []}]},
                        "sameProcessor": {"rule": None, "refused": [
                            {"code": "executable-in-generic", "path": "/usr/share/zones/tool",
                             "subject": "image:extra/zones", "related": []}]},
                    }, inputs=(POLICY,))
def program_marked_as_data(work):
    return {name: offer(work, "zones", "any", {"usr/share/zones/tool": program(machine)})
            for name, machine in (("otherProcessor", ARM), ("sameProcessor", INTEL))}
