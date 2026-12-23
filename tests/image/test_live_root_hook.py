"""Parts of the initramfs hook that finds the live medium, with recorded inventories. The starts are in tests/boot/live_root_test.py."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "image/profile/airootfs/etc/initcpio/hooks/ferox-live"
IDENTITY, IMAGE = "2026-12-15-00-00-00-00", "a" * 64
STICK, PARTITION = f"sda sda 7 2000000 iso9660 {IDENTITY} FEROX", f"sda sda1 7 1990000 iso9660 {IDENTITY} FEROX"
SILENT = "sda sda - 0 unreadable - -"
OTHER = "vda vda 1 131072 ext4 1234 FEROX"


class HookTest(unittest.TestCase):
    def hook(self, inventories: list[list[str]], script: str, options: tuple[str, ...] = ()) -> str:
        """Run a script with the hook's functions. Each look at the devices gives the next of the inventories."""
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for number, rows in enumerate(inventories, 1):
                (work / f"inventory.{number}").write_text("".join(f"{row}\n" for row in rows))
            (work / "settings").write_text("".join(f"{option}\n" for option in options))
            setup = f"""
                . {HOOK}
                record={work}/record devices={work}/devices settings={work}/settings identity={IDENTITY}
                udevadm() {{ :; }}
                getarg() {{ value="$(grep -s "^$1=" "$settings" | tail -1)"; value="${{value#*=}}"; echo "${{value:-$2}}"; }}
                sleep() {{ :; }}
                inventory() {{ echo x >>{work}/looks; cat "{work}/inventory.$(grep -c x {work}/looks)"; }}
            """
            run = subprocess.run(["sh", "-c", setup + script], capture_output=True, text=True, check=False)
            self.assertEqual(run.stderr, "")
            return run.stdout

    def test_a_partition_that_appears_later_is_no_other_medium(self):
        out = self.hook([[OTHER], [OTHER, STICK], [OTHER, STICK, PARTITION], [OTHER, PARTITION, STICK]],
                        "find_medium && still_there && still_there && echo SAME")
        self.assertIn("Using /dev/sda\n", out)
        self.assertTrue(out.endswith("SAME\n"), out)

    def test_a_drive_that_cannot_be_read_for_a_moment_is_asked_again(self):
        same = self.hook([[STICK], [SILENT], [SILENT], [STICK]], "find_medium && still_there && echo SAME")
        self.assertTrue(same.endswith("SAME\n"), same)
        other = self.hook([[STICK], [SILENT], [STICK.replace(" 7 ", " 8 ")]], "find_medium && still_there && echo SAME")
        self.assertIn("STOP at medium: medium-replaced: ", other)
        lost = self.hook([[STICK], *[[SILENT]] * 6], "find_medium && still_there && echo SAME")
        self.assertIn("STOP at medium: medium-lost: ", lost)

    def test_another_medium_is_noticed(self):
        for name, rows, code in (
                ("same identity, new number", [STICK.replace(" 7 ", " 8 ")], "medium-replaced"),
                ("other identity", [STICK.replace(IDENTITY, "2001")], "medium-replaced"),
                ("gone", [OTHER], "medium-lost"),
                ("a second one", [STICK, STICK.replace("sda", "sdb")], "ambiguous-medium")):
            with self.subTest(name):
                out = self.hook([[STICK, PARTITION], rows], "find_medium && still_there && echo SAME")
                self.assertRegex(out, rf"STOP at medium: {code}: ")
                self.assertNotIn("SAME", out)

    def test_a_boot_entry_asks_for_one_root(self):
        medium, folder = f"archisosearchuuid={IDENTITY}", "archisobasedir=ferox"
        request, image = f"options: the request is the medium {IDENTITY} with the root /ferox/", f"ferox.image={IMAGE}"
        for options, says in (
                ((medium, folder), request),
                ((medium, "archisobasedir=/ferox/", medium), request),
                ((medium, folder, "cow_label=STORE"), "options: cow_label=STORE has no effect"),
                ((folder,), "STOP at options: missing-selector: the boot entry has no archisosearchuuid="),
                ((medium, "archisosearchuuid=2001-01-01-00-00-00-00", folder), "STOP at options: conflicting-selectors: "),
                ((medium, folder, "archisobasedir=other"), "STOP at options: conflicting-selectors: "),
                ((medium, folder, "archisolabel=FEROX"), "STOP at options: conflicting-selectors: "),
                ((medium, folder, "root=/dev/sda1"), "STOP at options: conflicting-selectors: "),
                (("archisosearchuuid=y", folder), "STOP at options: invalid-selector: "),
                ((medium, "archisobasedir=../ferox"), "STOP at options: invalid-selector: "),
                ((medium, folder, "verify=y"), "STOP at options: unsupported-option: ")):
            with self.subTest(options):
                out = self.hook([], "read_request && echo READ", (*options, image))
                self.assertIn(says, out)
                self.assertEqual("READ" in out, "STOP" not in says)
                if says == request:
                    self.assertIn(f"/airootfs.sfs of the image {IMAGE}\n", out)
        for images, code in (((), "missing-selector"), ((image, f"ferox.image={'b' * 64}"), "conflicting-selectors"),
                             (("ferox.image=latest",), "invalid-selector")):
            with self.subTest(images):
                out = self.hook([], "read_request && echo READ", (medium, folder, *images))
                self.assertIn(f"STOP at options: {code}: ", out)

    def test_a_root_belongs_to_the_image_of_the_boot_entry(self):
        for name, comment, says in (
                ("same", f"# image {IMAGE}", f"payload: /r/airootfs.sfs of the medium {IDENTITY} on /dev/sr0, 5 bytes, of the image {IMAGE}"),
                ("other", f"# image {'b' * 64}", f"STOP at payload: other-root: /r/airootfs.sfs is the root of the image {'b' * 64}"),
                ("nameless", "", "bytes, of the image that is not known\n"),
                ("both", f"# image {IMAGE}\n# image {'b' * 64}", "STOP at payload: other-root: ")):
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                (Path(directory) / "r").mkdir()
                (Path(directory) / "r/airootfs.sfs").write_text("root\n")
                (Path(directory) / "r/airootfs.sha512").write_text(f"{'c' * 128}  airootfs.sfs\n{comment}\n")
                self.assertIn(says, self.hook(
                    [], f"medium={directory} wanted_root=/r/airootfs.sfs device=/dev/sr0 image={IMAGE}; find_payload"))

    def test_a_root_without_an_image_is_not_used(self):
        with tempfile.TemporaryDirectory() as directory:
            root, record = Path(directory) / "airootfs.sfs", Path(directory) / "airootfs.sha512"
            root.write_text("root\n")
            digest = hashlib.sha512(root.read_bytes()).hexdigest()
            for name, text, says in (
                    ("whole", f"{digest}  airootfs.sfs\n# image {IMAGE}\n", f"contents: 5 bytes with the recorded digest sha512:{digest}"),
                    ("nameless", f"{digest}  airootfs.sfs\n", "STOP at contents: missing-record: "),
                    ("altered", f"{'c' * 128}  airootfs.sfs\n", "STOP at contents: wrong-payload: "), ("empty", "", "STOP at contents: missing-record: ")):
                with self.subTest(name):
                    record.write_text(text)
                    self.assertIn(says, self.hook([], f"medium={directory} wanted_root=/airootfs.sfs device=/dev/sr0 image={IMAGE}\n"
                                                  "find_payload && check_payload", ("copytoram=n",)))

    def test_init_waits_for_no_device_of_the_command_line(self):
        self.assertEqual(self.hook([], 'root=/dev/sda1; run_hook; echo "<$root> $mount_handler"'), "<> mount_live_root\n")


if __name__ == "__main__":
    unittest.main()
