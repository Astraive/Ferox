"""Rootless checks of the recovery test's reattach/edit boundary.

Every attachment, device observation, and mount is a fake. No loop, mount or
partition command can reach the host.
"""
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_ferox_restore as recovery


class EditFixtureTest(unittest.TestCase):
    disk = "/dev/loop321"
    part = "/dev/loop321p3"
    loop_dev = os.makedev(7, 321)
    part_dev = os.makedev(259, 124)
    new_part_dev = os.makedev(259, 125)

    def scenario(self, fault=None):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "fixture.img"
            image.write_bytes(b"fake image")
            image_info = image.stat()
            events = []
            now = [0.0]
            listed = [0]
            identities = [0]
            held = [2 if fault == "slow-detach" else 1000 if fault == "stuck-detach" else 0]
            expected_root = Path(directory) / "fake-mounted-root"
            expected_major = f"{os.major(image_info.st_dev)}:{os.minor(image_info.st_dev)}"
            rdevs = lambda dev: f"{os.major(dev)}:{os.minor(dev)}"

            def present():
                """The partition's device: it is added again with another number when the kernel reads the table again."""
                again = listed[0] % 2 == 0 if fault == "ever-changing-device" else fault == "changed-pending-device" and listed[0] > 1
                return self.new_part_dev if again else self.part_dev

            @contextmanager
            def mounted(path):
                self.assertEqual(path, self.part)
                events.append("mount")
                try:
                    yield expected_root
                finally:
                    events.append("umount")

            def run(arguments, **kwargs):
                args = tuple(arguments)
                stdout, stderr, status = "", "", 0
                if args[:4] == ("losetup", "--find", "--show", "--partscan"):
                    self.assertEqual(args[-1], str(image))
                    events.append("attach")
                    stdout = self.disk + "\n"
                elif args == ("losetup", "--detach", self.disk):
                    events.append("detach")
                elif args[0] == "losetup":
                    self.assertEqual(args[-1], self.disk)
                    events.append("identity")
                    identities[0] += 1
                    record = {"name": self.disk, "back-file": str(image),
                              "back-ino": image_info.st_ino, "back-maj:min": expected_major,
                              "maj:min": rdevs(self.loop_dev)}
                    if (fault == "wrong-image" or (fault == "changed-attachment" and identities[0] == 2)
                            or (fault == "changed-cleanup-attachment" and identities[0] == 3)):
                        record["back-file"] = str(image.with_name("wrong.img"))
                    if fault == "wrong-inode":
                        record["back-ino"] += 1
                    if fault == "wrong-backing-device":
                        record["back-maj:min"] = "0:0"
                    if (fault == "identity-status" or (fault == "cleanup-identity-status" and identities[0] == 3)
                            or (fault == "update-and-cleanup-status" and identities[0] == 2)):
                        status, stderr = 1, "attachment query failed"
                    stdout = json.dumps({"loopdevices": [record]})
                elif args[0] == "partx":
                    self.assertEqual(args, ("partx", "--update", self.disk))
                    events.append("update")
                    if fault in ("update-status", "update-and-cleanup-status"):
                        status, stderr = 1, "partition update failed"
                elif args[0] == "udevadm":
                    self.assertEqual(args, ("udevadm", "settle", "--timeout=5"))
                    self.assertNotIn("check", kwargs)
                    events.append("settle")
                    status = 1 if fault == "settle-status" else 0
                elif args[0] == "lsblk":
                    self.assertEqual(args[-1], self.disk)
                    events.append("partition-query")
                    listed[0] += 1
                    rows = [] if fault == "missing-parent" else [{"name": self.disk, "type": "loop", "pkname": None,
                             "partn": None, "maj:min": rdevs(self.part_dev if fault == "wrong-lsblk-loop" else self.loop_dev)}]
                    if fault != "missing-partition" and not (fault == "delayed-partition" and listed[0] == 1):
                        rows.append({"name": self.part, "type": "disk" if fault == "wrong-type" else "part",
                                     "pkname": "/dev/loop999" if fault in ("wrong-parent", "null-wrong-parent") else self.disk,
                                     "partn": None if fault in ("null-partition-number", "null-wrong-parent") else 3,
                                     "maj:min": rdevs(present())})
                    if fault == "partition-status":
                        status, stderr = 1, "partition readback failed"
                    stdout = json.dumps({"blockdevices": rows})
                else:
                    raise AssertionError(f"unexpected command: {args!r}")
                if status and kwargs.get("check"):
                    raise subprocess.CalledProcessError(status, args, output=stdout, stderr=stderr)
                return subprocess.CompletedProcess(args, status, stdout, stderr)

            original_stat = Path.stat
            def fake_stat(path, *args, **kwargs):
                if str(path) == self.disk:
                    return SimpleNamespace(st_mode=stat.S_IFREG if fault == "nonblock-loop" else stat.S_IFBLK,
                                           st_rdev=self.part_dev if fault == "wrong-loop-number" else self.loop_dev)
                if str(path) == self.part:
                    events.append("node")
                    if fault == "missing-node" or (fault == "delayed-node" and listed[0] == 1):
                        raise FileNotFoundError(errno.ENOENT, "No such file or directory", str(path))
                    return SimpleNamespace(st_mode=stat.S_IFREG if fault == "nonblock-partition" else stat.S_IFBLK,
                                           st_rdev=self.loop_dev if fault == "wrong-device-number" else present())
                return original_stat(path, *args, **kwargs)

            def fake_read(path, *args, **kwargs):
                if str(path) == f"/sys/class/block/{Path(self.disk).name}/loop/backing_file":
                    if "detach" in events:
                        if not held[0]:
                            raise FileNotFoundError(errno.ENOENT, "No such file or directory", str(path))
                        held[0] -= 1
                    return f"{image}\n"
                self.assertEqual(str(path), f"/sys/class/block/{Path(self.part).name}/partition")
                events.append("number")
                if fault == "removed-partition" and listed[0] == 1:
                    raise OSError(errno.ENODEV, "No such device", str(path))
                if fault == "unreadable-number":
                    raise PermissionError(errno.EACCES, "Permission denied", str(path))
                return "2\n" if fault == "wrong-number" else "3\n"

            def sleep(seconds):
                self.assertGreater(seconds, 0)
                now[0] += seconds

            error = None
            def act(top):
                self.assertEqual(top, expected_root)
                events.append("edit")
                return "observed"

            fixture = SimpleNamespace(image=image)
            with patch.object(recovery, "mounted", mounted), \
                    patch.object(recovery.subprocess, "run", run), patch.object(Path, "stat", fake_stat), \
                    patch.object(Path, "read_text", fake_read), \
                    patch.object(recovery.time, "monotonic", lambda: now[0]), patch.object(recovery.time, "sleep", sleep):
                try:
                    self.assertEqual(recovery.RestoreTest.edit(fixture, act), "observed")
                except (RuntimeError, PermissionError) as caught:
                    error = str(caught)
            return events, error, now[0]

    def test_ready_and_delayed_partition_is_observed_before_mount(self):
        # Two equal polls in a row are needed. Without udev lsblk has no partition number, and the kernel's own is enough.
        for fault, queries in ((None, 2), ("settle-status", 2), ("null-partition-number", 2), ("delayed-partition", 3),
                               ("delayed-node", 2), ("removed-partition", 2), ("changed-pending-device", 3)):
            with self.subTest(fault=fault):
                events, error, elapsed = self.scenario(fault)
                self.assertIsNone(error)
                self.assertEqual(events.count("update"), 1)
                self.assertEqual(events.count("partition-query"), queries)
                self.assertEqual(events.count("identity"), 3)
                self.assertEqual(events.count("settle"), 1)
                self.assertLess(events.index("update"), events.index("settle"))
                self.assertLess(events.index("settle"), events.index("partition-query"))
                self.assertLess(events.index("partition-query"), events.index("mount"))
                self.assertEqual(events[-5:], ["mount", "edit", "umount", "identity", "detach"])
                self.assertAlmostEqual(elapsed, 0.1 * (queries - 1))

    def test_invalid_or_failed_readback_never_mounts_or_edits(self):
        owned = ("update-status", "partition-status", "wrong-parent", "wrong-number", "wrong-type",
                 "null-wrong-parent", "nonblock-partition", "unreadable-number")
        unknown = ("wrong-image", "wrong-inode", "wrong-backing-device", "changed-attachment",
                   "nonblock-loop", "wrong-loop-number", "identity-status", "wrong-lsblk-loop", "missing-parent")
        for fault in (*owned, *unknown):
            with self.subTest(fault=fault):
                events, error, elapsed = self.scenario(fault)
                self.assertIsNotNone(error)
                self.assertNotIn("mount", events)
                self.assertNotIn("edit", events)
                self.assertEqual(events[0], "attach")
                if fault in owned:
                    self.assertEqual(events[-2:], ["identity", "detach"])
                else:
                    self.assertNotIn("detach", events)
                # The attachment is checked again only after the second equal poll.
                self.assertAlmostEqual(elapsed, 0.1 if fault == "changed-attachment" else 0)
                self.assertLessEqual(events.count("update"), 1)

    def test_cleanup_rechecks_ownership_and_never_detaches_unknown_binding(self):
        for fault in ("changed-cleanup-attachment", "cleanup-identity-status"):
            with self.subTest(fault=fault):
                events, error, elapsed = self.scenario(fault)
                self.assertIsNotNone(error)
                self.assertEqual(events[-4:], ["mount", "edit", "umount", "identity"])
                self.assertNotIn("detach", events)
        events, error, elapsed = self.scenario("update-and-cleanup-status")
        self.assertIn("partition update failed", error)  # preserve first refusal
        self.assertEqual(events, ["attach", "identity", "update", "identity"])
        self.assertNotIn("detach", events)

    def test_cleanup_waits_until_the_kernel_has_let_go_of_the_loop_device(self):
        events, error, elapsed = self.scenario("slow-detach")
        self.assertIsNone(error)
        self.assertEqual(events[-1], "detach")
        self.assertAlmostEqual(elapsed, 0.3)  # one wait before the second equal poll, two here
        events, error, elapsed = self.scenario("stuck-detach")
        self.assertIn("/dev/loop321 was still in use 10 seconds after it was detached", error)
        self.assertEqual(events.count("detach"), 1)

    def test_absent_or_unsettled_partition_times_out_without_mount_or_retrying_update(self):
        for fault in ("missing-partition", "missing-node", "wrong-device-number", "ever-changing-device"):
            with self.subTest(fault=fault):
                events, error, elapsed = self.scenario(fault)
                self.assertIsNotNone(error)
                self.assertIn("partition", error)
                self.assertEqual(events.count("update"), 1)
                self.assertGreater(events.count("partition-query"), 1)
                self.assertGreaterEqual(elapsed, 5)
                self.assertLess(elapsed, 5.2)
                self.assertNotIn("mount", events)
                self.assertNotIn("edit", events)
                self.assertEqual(events[-2:], ["identity", "detach"])


if __name__ == "__main__":
    unittest.main()
