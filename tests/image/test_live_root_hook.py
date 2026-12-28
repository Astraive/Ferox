"""Parts of the initramfs hook that finds the live medium, with recorded inventories. The starts are in tests/boot/live_root_test.py."""
import hashlib
from pathlib import Path
import shlex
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
                topology_ready() {{ :; }}  # the recorded inventories presuppose a mounted topology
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

    def test_a_cleanup_says_what_is_left(self):
        """The mounts and the loop devices are made up, and nothing is unmounted."""
        ordinary = "proc /proc proc rw 0 0\n"
        for name, mounts, loops, says in (
                ("nothing", ordinary, "", "cleanup: complete, no mount and no loop device of the search is left\n"),
                ("the medium", ordinary + "/dev/sr0 /run/archiso/bootmnt iso9660 ro 0 0\n", "",
                 "cleanup: incomplete, these are left: /run/archiso/bootmnt\n"),
                ("the root", ordinary + "overlay /new_root overlay rw 0 0\n", "", "cleanup: incomplete, these are left: /new_root\n"),
                ("a loop device", ordinary, "/dev/loop0", "cleanup: incomplete, these are left: /dev/loop0\n")):
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                hook, table = Path(directory) / "hook", Path(directory) / "mounts"
                table.write_text(mounts)
                hook.write_text(HOOK.read_text().replace("/proc/mounts", str(table)))
                out = self.hook([], f"""
                    . {hook}
                    record={directory}/record
                    umount() {{ :; }}
                    losetup() {{ [ "$1" != --list ] || printf "%s" "{loops}"; }}
                    release /new_root""")
                self.assertTrue(out.endswith(says), out)

    def test_init_waits_for_no_device_of_the_command_line(self):
        self.assertEqual(self.hook([], 'root=/dev/sda1; run_hook; echo "<$root> $mount_handler"'), "<> mount_live_root\n")


class LiveStartedTest(unittest.TestCase):
    """The first service of the live root, with made-up tables of mounts."""

    def test_a_number_that_was_used_again_is_another_mount(self):
        early = "21 1 0:19 / /proc rw - proc proc rw\n22 1 0:20 / /sys rw - sysfs sys rw\n"
        root, again = "30 1 0:27 / / rw - overlay airootfs rw\n", "21 30 0:31 / /proc rw - proc proc rw\n"
        for name, table, says in (
                ("the same", early + root, "mounts: the same after the switch"),
                ("used again", early.splitlines(keepends=True)[1] + root + again,
                 "mounts: lost at the switch: systemd mounted /proc again, before any service"),
                ("gone", early.splitlines(keepends=True)[1] + root, "mounts: lost at the switch: /proc is not there")):
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                work = Path(directory)
                (work / "record").write_text("live-root 12345678.1 mounts: at the switch: /proc=21 /sys=22\n"
                                             "live-root 12345678.1 handover: to /sbin/init of the root /dev/loop0\n")
                (work / "mountinfo").write_text(table)
                (work / "boot_id").write_text("12345678-1234-1234-1234-123456789abc\n")
                (work / "comm").write_text("systemd\n")
                (work / "console").touch()
                text = (ROOT / "image/profile/airootfs/usr/lib/ferox/live-started").read_text()
                for place, copy in (("/run/initramfs/live-root", "record"), ("/proc/self/mountinfo", "mountinfo"),
                                    ("/proc/sys/kernel/random/boot_id", "boot_id"), ("/proc/1/comm", "comm"), ("/dev/console", "console")):
                    self.assertIn(place, text)
                    text = text.replace(place, str(work / copy))
                script = "findmnt() { echo lowerdir=/run/archiso/airootfs; }\n" + text
                run = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=False)
                self.assertEqual(run.stderr, "")
                self.assertEqual((work / "record").read_text().splitlines()[2], f"live-root 12345678.1 {says}")


class TopologyTest(unittest.TestCase):
    """Exercise the real discovery functions against disposable virtual-mount records, not the host's devices."""

    PROC = "proc /proc proc rw,nosuid,nodev,noexec,relatime 0 0\n"
    SYS = "sysfs /sys sysfs rw,nosuid,nodev,noexec,relatime 0 0\n"

    def observe(self, mounts: str | None, *, bus=True, block_class=True, devices_tree=True, dangling=False,
                limit=0, script="find_medium"):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            if mounts is not None:
                (work / "mounts").write_text(mounts)
            (work / "boot_id").write_text("12345678-1234-1234-1234-123456789abc\n")
            (work / "uptime").write_text("0.0 0.0\n")
            (work / "calls").touch()
            block = work / "sys/class/block"
            if block_class:
                block.mkdir(parents=True)
            if devices_tree:
                (work / "sys/devices").mkdir(parents=True)
            if dangling:
                (block / "sr0").symlink_to(work / "sys/devices/removed/block/sr0")
            (work / "udev").mkdir()
            (work / "dev").mkdir()
            if bus:
                entry = work / "sys/devices/pci0000:00/0000:00:01.1/block/sr0"
                entry.mkdir(parents=True)
                for name, value in (("dev", "11:0"), ("diskseq", "7"), ("size", "2000000")):
                    (entry / name).write_text(value + "\n")
                (block / "sr0").symlink_to(entry)
                (work / "udev/b11:0").touch()
                (work / "dev/sr0").write_bytes(b"synthetic optical data")

            # Only the paths read by discovery are redirected. No actual mount, udev or block probe is performed.
            # Mount-table fields keep their guest names; only shell filesystem accesses are remapped.
            source = HOOK.read_text()
            source = source.replace("/sys/class/block/", str(work / "sys/class/block") + "/")
            for path in ("sys/class/block", "sys/devices"):
                source = source.replace(f"/{path} ]", f"{work / path} ]")
            for original, fixture in (("/run/udev/data", "udev"),
                                      ("/proc/mounts", "mounts"), ("/proc/sys/kernel/random/boot_id", "boot_id"),
                                      ("/proc/uptime", "uptime"), ('/dev/$name', 'dev/$name')):
                source = source.replace(original, str(work / fixture))
            (work / "hook").write_text(source)
            setup = f"""
                work={shlex.quote(str(work))}
                . "$work/hook"
                record="$work/record" devices="$work/devices" identity={IDENTITY} attempt=1
                getarg() {{ if [ "$1" = rootdelay ]; then echo {limit}; else echo "${{2-}}"; fi; }}
                udevadm() {{ echo settle >>"$work/calls"; }}
                dd() {{
                    [ "$1" = "if=$work/dev/sr0" ] && [ "$2" = of=/dev/null ] || return 91
                    echo probe >>"$work/calls"
                    [ -f "$work/dev/sr0" ]
                }}
                blkid() {{
                    [ "$*" = "--probe --output export $work/dev/sr0" ] || return 92
                    printf '%s\\n' TYPE=iso9660 UUID={IDENTITY} LABEL=FEROX
                }}
                sleep() {{
                    echo sleep >>"$work/calls"
                    printf '1.0 1.0\\n' >"$work/uptime"
                    printf '%s' {shlex.quote(self.PROC)} >"$work/mounts"
                }}
                mount() {{ echo unexpected-mount >>"$work/calls"; return 93; }}
                umount() {{ echo unexpected-umount >>"$work/calls"; return 93; }}
                losetup() {{ echo unexpected-loop >>"$work/calls"; return 93; }}
            """
            run = subprocess.run(["sh", "-c", setup + script], capture_output=True, text=True, timeout=5, check=False)
            calls = (work / "calls").read_text().splitlines()
            self.assertFalse(any(call.startswith("unexpected-") for call in calls), calls)
            return run, calls

    def test_mounted_topology_resolves_the_fixture_bus(self):
        for mounts in (self.PROC + self.SYS,
                       self.PROC + self.SYS.replace("sysfs /", "sys /") +
                       "efivarfs /sys/firmware/efi/efivars efivarfs rw 0 0\n"):
            with self.subTest(mounts=mounts):
                run, calls = self.observe(mounts)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertIn("device sr0 of sr0: 2000000 sectors, iso9660", run.stdout)
                self.assertIn("Using /dev/sr0", run.stdout)
                self.assertEqual(calls, ["settle", "probe"])

    def test_mounted_empty_topology_is_no_medium(self):
        run, calls = self.observe(self.PROC + self.SYS, bus=False)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("STOP at medium: no-medium:", run.stdout)
        self.assertNotIn("missing-topology", run.stdout)
        self.assertEqual(calls, ["settle"])

    def test_missing_topology_is_not_absent_media(self):
        cases = (None, self.PROC, self.PROC + "none /sys tmpfs rw 0 0\n",
                 self.PROC + "sysfs /sys sysfs\n",
                 self.PROC + "sysfs /sys sysfs rw bad 0\n",
                 self.PROC + self.SYS + "none /sys tmpfs rw 0 0\n",
                 self.PROC + "sysfs /sys-other sysfs rw 0 0\n")
        for mounts in cases:
            with self.subTest(mounts=mounts):
                run, calls = self.observe(mounts)
                self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
                self.assertIn("STOP at medium: missing-topology:", run.stdout)
                self.assertNotIn("no-medium", run.stdout)
                self.assertNotIn("Using /dev/", run.stdout)
                self.assertEqual(calls, [])

    def test_mounted_sysfs_without_block_class_is_missing_topology(self):
        run, calls = self.observe(self.PROC + self.SYS, bus=False, block_class=False)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("STOP at medium: missing-topology:", run.stdout)
        self.assertNotIn("no-medium", run.stdout)
        self.assertEqual(calls, [])

    def test_non_sysfs_mount_shadows_required_topology(self):
        for path in ("/sys/class", "/sys/class/block", "/sys/devices"):
            with self.subTest(path=path):
                run, calls = self.observe(self.PROC + self.SYS + f"none {path} tmpfs rw 0 0\n", bus=False)
                self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
                self.assertIn("STOP at medium: missing-topology:", run.stdout)
                self.assertNotIn("no-medium", run.stdout)
                self.assertEqual(calls, [])

    def test_mounted_sysfs_without_devices_tree_is_missing_topology(self):
        run, calls = self.observe(self.PROC + self.SYS, bus=False, devices_tree=False)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("STOP at medium: missing-topology:", run.stdout)
        self.assertNotIn("no-medium", run.stdout)
        self.assertEqual(calls, [])

    def test_dangling_device_link_with_intact_topology_is_no_medium(self):
        run, calls = self.observe(self.PROC + self.SYS, bus=False, dangling=True)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("STOP at medium: no-medium:", run.stdout)
        self.assertNotIn("missing-topology", run.stdout)
        self.assertEqual(calls, ["settle"])

    def test_topology_disappears_while_waiting(self):
        run, calls = self.observe(self.PROC + self.SYS, bus=False, limit=1)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("STOP at medium: missing-topology:", run.stdout)
        self.assertNotIn("no-medium", run.stdout)
        self.assertEqual(calls, ["settle", "sleep"])

    def test_selected_medium_recheck_refuses_missing_topology(self):
        script = "find_medium && { printf '%s' " + shlex.quote(self.PROC) + ' >"$work/mounts"; still_there; }'
        run, calls = self.observe(self.PROC + self.SYS, script=script)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("STOP at medium: missing-topology:", run.stdout)
        self.assertNotIn("medium-lost", run.stdout)
        self.assertEqual(calls, ["settle", "probe"])

    def test_topology_disappears_during_selected_medium_retry(self):
        # A selected drive becomes unreadable, so still_there retries, and then the topology goes away.
        run, calls = self.observe(self.PROC + self.SYS, script='find_medium && { rm "$work/dev/sr0"; still_there; }')
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("STOP at medium: missing-topology:", run.stdout)
        self.assertNotIn("medium-lost", run.stdout)
        self.assertEqual(calls, ["settle", "probe", "settle", "probe", "sleep"])


class KernelMountsTest(unittest.TestCase):
    """The check before udev, against a made-up table of mounts. Real starts are in tests/boot/early_mounts_test.py."""

    ALL = (("proc", "/proc"), ("sysfs", "/sys"), ("devtmpfs", "/dev"), ("tmpfs", "/run"))

    def observe(self, rows=ALL, files: tuple[str, ...] = (), record: str = "", gone: str = "", script="check_mounts") -> tuple[str, list[str]]:
        """What a script with the hook's functions says, and the table of mounts afterwards."""
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for name in ("proc/sys/kernel/random", "proc/1", "sys/class/tty/console", "dev", "run/initramfs"):
                (work / name).mkdir(parents=True)
            (work / "proc/sys/kernel/random/boot_id").write_text("12345678-1234-1234-1234-123456789abc\n")
            (work / "proc/1/comm").write_text("init\n")
            (work / "proc/mounts").write_text("".join(f"x {place} {kind} rw 0 0\n" for kind, place in rows))
            (work / "sys/class/tty/console/active").write_text("tty0 ttyS0\n")
            for name in {"console", "tty0", "ttyS0"} - {gone}:
                (work / "dev" / name).symlink_to("/dev/null")
            for name in files:
                (work / "run" / name).write_text("")
            if record:
                (work / "run/initramfs/live-root").write_text(record)
            source = HOOK.read_text()
            for place in ("/proc/", "/sys/class", "/dev/", "/run/"):
                source = source.replace(place, f"{work}{place}")
            (work / "hook").write_text(source)
            setup = f"""
                . {work}/hook
                settings={work}/settings
                echo root=x >"$settings"
                mount() {{ echo "x $6 $2 rw 0 0" >>{work}/proc/mounts; echo "mount $*"; }}
            """
            run = subprocess.run(["sh", "-c", setup + script], capture_output=True, text=True, timeout=10, check=False)
            self.assertEqual(run.stderr, "")
            return (run.stdout.replace(str(work), ""),
                    [" ".join(line.split()[1:3]) for line in (work / "proc/mounts").read_text().splitlines()])

    def test_all_four_are_there_once(self):
        out, _ = self.observe()
        self.assertEqual(out, "live-root 12345678.1 mounts: /proc proc, /sys sysfs, /dev devtmpfs, /run tmpfs, process 1 is init, "
                              "the console is ttyS0\n")

    def test_what_is_missing_is_named_and_mounted_once(self):
        for row in self.ALL:
            with self.subTest(row):
                out, table = self.observe([other for other in self.ALL if other != row],
                                          script="check_mounts; mount_missing; mount_missing; check_mounts")
                self.assertIn(f"STOP at mounts: missing-mount: nothing is mounted at {row[1]}, and ", out)
                self.assertEqual(out.count("mount -t"), 1)
                self.assertIn(" mounts: /proc proc, /sys sysfs, ", out)
                self.assertEqual(sorted(table), sorted(f"{place} {kind}" for kind, place in self.ALL))

    def test_a_foreign_mount_is_left_as_it_is(self):
        for rows, has in (([("proc", "/proc"), ("tmpfs", "/sys"), ("devtmpfs", "/dev"), ("tmpfs", "/run")], "tmpfs"),
                          ([*self.ALL, ("tmpfs", "/sys")], "sysfs tmpfs"), ([*self.ALL, ("sysfs", "/sys")], "sysfs sysfs")):
            with self.subTest(has):
                out, table = self.observe(rows, script="mount_missing; check_mounts")
                self.assertIn(f"STOP at mounts: conflicting-mount: /sys has to have sysfs once, and has: {has}. ", out)
                self.assertNotIn("mount -t", out)
                self.assertEqual(table, [f"{place} {kind}" for kind, place in rows])

    def test_the_runtime_directory_is_of_this_start(self):
        for files, record, says in ((("ferox-marker",), "", "it has /run/ferox-marker"),
                                    (("initramfs/marker",), "", "it has /run/initramfs/marker"),
                                    ((), "live-root aaaaaaaa.1 handover: to /sbin/init\n", "it has /run/initramfs/live-root of another start"),
                                    ((), "live-root 12345678.1 STOP at mounts\nlive-root 00000000.1 STOP at mounts\n", None),
                                    (("initramfs/rdlogger.pipe",), "", None)):
            with self.subTest(says=says, files=files):
                out, _ = self.observe(files=files, record=record)
                self.assertEqual("STOP" in out, says is not None)
                self.assertIn(says or " mounts: /proc proc", out)

    def test_each_console_of_the_kernel_has_a_device(self):
        for name in ("console", "tty0", "ttyS0"):
            with self.subTest(name):
                self.assertIn(f"STOP at mounts: missing-console: the kernel's console is {name}, ", self.observe(gone=name)[0])


if __name__ == "__main__":
    unittest.main()
