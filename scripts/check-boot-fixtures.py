#!/usr/bin/env python3
"""Compare the reusable parts of the boot tests with tests/boot/fixtures.json. See docs/project/management/delivery/boot-fixtures.md.

    check-boot-fixtures.py                 the files in this checkout, and the form of the register
    check-boot-fixtures.py --runner        also the virtual machine firmware that is installed on this computer
    check-boot-fixtures.py --receipts F..  also the subject and the firmware of these test receipts
    check-boot-fixtures.py --made F..      also what a script made for this run; it wrote these registers beside its media
"""
from pathlib import Path
import argparse
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT / "image"), str(ROOT / "tests/boot")]

import serial_vm  # noqa: E402
from ferox_image import fixtures  # noqa: E402
from ferox_image.documents import Refusal, sha256  # noqa: E402

REGISTER = ROOT / "tests/boot/fixtures.json"
FOLDERS = ("tests/toolchain/fixtures/small-medium", "tests/boot/traces")


def in_checkout(name: str) -> str | None:
    path = ROOT / name
    return sha256(path.read_bytes()) if path.is_file() else None


def on_runner(name: str) -> str | None:
    """The file of this name that a virtual machine test would take."""
    pair = next((pair for pair in serial_vm.OVMF if all(Path(path).exists() for path in pair)), ())
    bios = next((path for path in serial_vm.SEABIOS if Path(path).exists()), None)
    path = next((Path(path) for path in (*pair, bios) if path and Path(path).resolve().name == name), None)
    return sha256(path.read_bytes()) if path else None


def beside(directory: Path):
    def digest(name: str) -> str | None:
        path = directory / name
        return sha256(path.read_bytes()) if path.is_file() else None
    return digest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runner", action="store_true")
    parser.add_argument("--receipts", type=Path, nargs="*", default=[], metavar="FILE")
    parser.add_argument("--made", type=Path, nargs="*", default=[], metavar="FILE")
    args = parser.parse_args()
    try:
        register = dict(fixtures.decode(REGISTER.read_bytes()))
        found = fixtures.check(register, "repository", in_checkout) + fixtures.unregistered(register, ROOT, FOLDERS)
        found += fixtures.check(register, "runner", on_runner) if args.runner else []
        for path in args.made:
            made = fixtures.decode(path.read_bytes())
            found += fixtures.check(made, "beside", beside(path.parent))
            register |= made
        for path in args.receipts:
            read = json.loads(path.read_bytes())
            for receipt in read if isinstance(read, list) else [read]:
                found += fixtures.misused(register, receipt)
        if found:
            raise Refusal(found)
    except (Refusal, OSError) as error:
        print("\n".join(f"ERROR: {line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1
    print(f"{len(register)} fixtures are the registered ones" + (f", also behind {len(args.receipts)} files of receipts"
                                                              if args.receipts else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
