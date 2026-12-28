"""Read synthetic PE metadata, without creating an image or running a loader."""
from pathlib import Path
import json
import struct
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import boot_path, targets  # noqa: E402
from ferox_image.documents import Refusal, sha256  # noqa: E402

PE = 64
OPTIONAL = PE + 24
ASSET = "/efi/boot/bootx64.efi"


def header(machine=0x8664, magic=0x20B, *, directory_count=16, subsystem=10):
    """Metadata-only fixture with a complete declared optional header."""
    fixed = 96 if magic == 0x10B else 112
    size = fixed + directory_count * 8
    data = bytearray(OPTIONAL + size)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, PE)
    data[PE:PE + 4] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", data, PE + 4, machine, 0, 0, 0, 0, size, 2)
    struct.pack_into("<H", data, OPTIONAL, magic)
    struct.pack_into("<H", data, OPTIONAL + 68, subsystem)
    struct.pack_into("<I", data, OPTIONAL + fixed - 4, directory_count)
    return bytes(data)


def field(data, offset, format, value):
    changed = bytearray(data)
    struct.pack_into(format, changed, offset, value)
    return bytes(changed)


class FirmwareIdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.row = next(row for row in targets.decode((ROOT / "image/targets.json").read_bytes()).rows
                       if row.id == "x86_64-uefi")

    def assert_refused(self, image, machine="unknown", firmware="unknown"):
        with self.assertRaises(Refusal) as caught:
            boot_path.check_asset(self.row, image, ASSET)
        error, = caught.exception.diagnostics
        self.assertEqual((error.code, error.path, error.subject, error.related),
                         ("mismatched-loader", ASSET, "x86_64-uefi", (firmware, machine)))

    def test_valid_machine_and_magic_report_actual_metadata(self):
        for machine, magic, name in ((0x8664, 0x20B, "x86_64"), (0xAA64, 0x20B, "aarch64"),
                                     (0x014C, 0x10B, "i386")):
            with self.subTest(machine=machine, magic=magic):
                self.assertEqual(boot_path.identify(header(machine, magic)), ("uefi", name))
        image = header()
        self.assertEqual(boot_path.check_asset(self.row, image, ASSET),
                         {"row": "x86_64-uefi", "loader": "systemd-boot", "asset": ASSET,
                          "firmware": "uefi", "machine": "x86_64", "digest": sha256(image)})
        self.assert_refused(header(0xAA64), "aarch64", "uefi")
        self.assert_refused(header(0x014C, 0x10B), "i386", "uefi")

    def test_missing_or_incompatible_optional_magic_is_not_an_efi_image(self):
        for machine, magic in ((0x8664, 0), (0x8664, 0x107), (0x8664, 0x10B),
                               (0xAA64, 0x10B), (0x014C, 0x20B)):
            with self.subTest(machine=machine, magic=magic):
                image = header(machine, magic)
                self.assertEqual(boot_path.identify(image), ("unknown", "unknown"))
                self.assert_refused(image)

    def test_declared_optional_header_must_include_its_fixed_fields_and_fit(self):
        image = header()
        for size in (0, 2, 69, 70, 111, 241, 65535):
            with self.subTest(declared=size):
                self.assert_refused(field(image, PE + 20, "<H", size))
        for length in (OPTIONAL - 1, OPTIONAL + 69, OPTIONAL + 70, OPTIONAL + 111, len(image) - 1):
            with self.subTest(truncated=length):
                self.assert_refused(image[:length])
        self.assertEqual(boot_path.identify(header(directory_count=0)), ("uefi", "x86_64"))
        pe32 = header(0x014C, 0x10B, directory_count=0)
        self.assertEqual(boot_path.identify(pe32), ("uefi", "i386"))
        self.assertEqual(boot_path.identify(field(pe32, PE + 20, "<H", 95)), ("unknown", "unknown"))

    def test_directory_count_cannot_exceed_declared_optional_header(self):
        image = header(directory_count=0)
        for count in (1, 16, 0xFFFFFFFF):
            with self.subTest(count=count):
                self.assert_refused(field(image, OPTIONAL + 108, "<I", count))

    def test_invalid_pe_pointer_or_subsystem_is_refused(self):
        image = header()
        for offset in (0, 63, len(image), 0xFFFFFFFF):
            with self.subTest(offset=offset):
                self.assert_refused(field(image, 60, "<I", offset))
        overlapping = bytearray(image)
        struct.pack_into("<I", overlapping, 60, 16)
        overlapping[16:20] = b"PE\0\0"
        struct.pack_into("<H", overlapping, 20, 0x8664)
        struct.pack_into("<H", overlapping, 16 + 24 + 68, 10)
        self.assert_refused(bytes(overlapping))
        self.assert_refused(header(subsystem=11))
        self.assertEqual(boot_path.identify(b"MZ ISOLINUX malformed"), ("unknown", "unknown"))
        self.assertEqual(boot_path.identify(b"\0" * 64 + b"ISOLINUX stand-in"), ("bios", "x86_64"))

    def test_shared_boot_fixture_has_the_declared_header_and_retains_content(self):
        # Import the shared, metadata-only fixture writer without calling its
        # image-building routines.
        sys.path[:0] = [str(ROOT / "tests/toolchain"), str(ROOT / "tests/evidence")]
        try:
            from boot_medium import efi
            for machine, magic, size, name in ((0x8664, 0x20B, 240, "x86_64"),
                                                (0xAA64, 0x20B, 240, "aarch64"),
                                                (0x014C, 0x10B, 224, "i386")):
                with self.subTest(machine=machine):
                    data = efi(machine, b"fixture content")
                    self.assertEqual(struct.unpack_from("<H", data, PE + 20)[0], size)
                    self.assertEqual(struct.unpack_from("<H", data, OPTIONAL)[0], magic)
                    self.assertEqual(data[OPTIONAL + size:], b"fixture content")
                    self.assertEqual(boot_path.identify(data), ("uefi", name))
        finally:
            del sys.path[:2]

    def test_unknown_machine_remains_distinct_from_a_supported_target(self):
        self.assertEqual(boot_path.identify(header(0x1234)), ("uefi", "machine 0x1234"))
        self.assert_refused(header(0x1234), "machine 0x1234", "uefi")


class LoaderSettingsTest(unittest.TestCase):
    """The configurations of the image, and the same with one more line."""

    def setUp(self):
        self.policy = boot_path.read_policy((ROOT / "image/boot-routes.json").read_bytes())
        self.syslinux = (ROOT / "image/profile/syslinux/syslinux.cfg").read_text()
        self.loader = (ROOT / "image/profile/efiboot/loader/loader.conf").read_text()
        self.entry = (ROOT / "image/profile/efiboot/loader/entries/01-ferox.conf").read_text()

    def found(self, syslinux="", loader="", entry=""):
        texts = self.syslinux + syslinux, self.loader + loader, self.entry + entry
        routes = {"x86_64-bios": ({}, boot_path.syslinux_entries(texts[0]), None, boot_path.syslinux_settings(texts[0])),
                  "x86_64-uefi": ({}, [boot_path.systemd_entry("01-ferox.conf", texts[2])], None, boot_path.systemd_settings(texts[1]))}
        for _, (item,), _, _ in routes.values():
            self.assertEqual(item.values("archisobasedir"), ["%INSTALL_DIR%"])
        self.policy["shared"]["archisobasedir"]["values"] = ["%INSTALL_DIR%"]
        return [(item.path, *item.related) for item in boot_path.option_delta(routes, self.policy)[1]]

    def test_the_configurations_of_the_image_are_approved(self):
        self.assertEqual(self.found(), [])

    def test_a_bios_line_after_the_entry_is_compared(self):
        for line, related in (("TIMEOUT 9000", ("TIMEOUT 30", "TIMEOUT 9000")), ("DEFAULT other", ("DEFAULT ferox", "DEFAULT other")),
                              ("ONTIMEOUT other", ("ONTIMEOUT other",)), ("SYSAPPEND 0x3ffff", ("SYSAPPEND 0x3ffff",)),
                              ("ALLOWOPTIONS 1", ("ALLOWOPTIONS 1",)), ("menu default", ("MENU DEFAULT",)),
                              ("KERNEL /other", ("KERNEL /other",)), ("TIMEOUT\t9000", ("TIMEOUT\t9000",))):
            with self.subTest(line=line):
                self.assertEqual(self.found(syslinux=line + "\n"), [("/loader", *related)])

    def test_a_uefi_line_that_nobody_approved_is_named(self):
        self.assertEqual(self.found(loader="editor yes\n"), [("/loader", "editor yes")])
        for line in ("devicetree /other.dtb", "linux /other", "efi /shell.efi"):
            with self.subTest(line=line):
                self.assertEqual(self.found(entry=line + "\n"), [("/entries/01-ferox.conf", line)])


class RoutePolicyTest(unittest.TestCase):
    """image/boot-routes.json, and what happens to a copy with a mistake."""

    def setUp(self):
        self.policy = json.loads((ROOT / "image/boot-routes.json").read_bytes())

    def refused(self):
        with self.assertRaises(Refusal) as caught:
            boot_path.read_policy(json.dumps(self.policy).encode())
        return [(item.code, item.path) for item in caught.exception.diagnostics]

    def test_the_map_names_the_included_rows(self):
        included = {row.id for row in targets.decode((ROOT / "image/targets.json").read_bytes()).rows
                    if row.decision.status == "included"}
        self.assertEqual(set(boot_path.read_policy(json.dumps(self.policy).encode())["only"]), included)

    def test_a_setting_without_a_reason_or_with_one_text_is_refused(self):
        del self.policy["shared"]["console"]["reason"]
        self.policy["only"]["x86_64-uefi"]["timeout"]["values"] = "3"
        self.policy["transports"]["network"]["status"] = "maybe"
        self.assertEqual(self.refused(), [("unknown-value", "/transports/network/status"), ("missing-field", "/shared/console/reason"),
                                          ("wrong-type", "/only/x86_64-uefi/timeout/values")])

    def test_another_version_is_refused(self):
        self.policy["schemaVersion"] = 2
        self.assertEqual(self.refused(), [("unknown-kind", "/kind")])


if __name__ == "__main__":
    unittest.main()
