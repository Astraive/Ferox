"""Rootless checks of the recovery test's reattach/edit boundary.

Every attachment, device observation, and mount is a fake. No loop, mount or
partition command can reach the host.
"""
from contextlib import contextmanager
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

    def scenario(self, fault=None):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "fixture.img"
            image.write_bytes(b"fake image")
            image_info = image.stat()
            events = []
            now = [0.0]
            listed = [0]
            identities = [0]
            expected_root = Path(directory) / "fake-mounted-root"
            expected_major = f"{os.major(image_info.st_dev)}:{os.minor(image_info.st_dev)}"
            rdevs = lambda dev: f"{os.major(dev)}:{os.minor(dev)}"

            @contextmanager
            def attached(path):
                self.assertEqual(path, image)
                events.append("attach")
                try:
                    yield self.disk
                finally:
                    events.append("detach")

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
                if args[0] == "losetup":
                    self.assertEqual(args[-1], self.disk)
                    events.append("identity")
                    identities[0] += 1
                    record = {"name": self.disk, "back-file": str(image),
                              "back-ino": image_info.st_ino, "back-maj:min": expected_major,
                              "maj:min": rdevs(self.loop_dev)}
                    if fault == "wrong-image" or (fault == "changed-attachment" and identities[0] == 2):
                        record["back-file"] = str(image.with_name("wrong.img"))
                    if fault == "wrong-inode":
                        record["back-ino"] += 1
                    if fault == "wrong-backing-device":
                        record["back-maj:min"] = "0:0"
                    if fault == "identity-status":
                        status, stderr = 1, "attachment query failed"
                    stdout = json.dumps({"loopdevices": [record]})
                elif args[0] == "partx":
                    self.assertEqual(args, ("partx", "--update", self.disk))
                    events.append("update")
                    if fault == "update-status":
                        status, stderr = 1, "partition update failed"
                elif args[0] == "lsblk":
                    self.assertEqual(args[-1], self.disk)
                    events.append("partition-query")
                    listed[0] += 1
                    rows = [{"name": self.disk, "type": "loop", "pkname": None,
                             "partn": None, "maj:min": rdevs(self.loop_dev)}]
                    if fault != "missing-partition" and not (fault == "delayed-partition" and listed[0] == 1):
                        rows.append({"name": self.part, "type": "disk" if fault == "wrong-type" else "part",
                                     "pkname": "/dev/loop999" if fault == "wrong-parent" else self.disk,
                                     "partn": 2 if fault == "wrong-number" else 3, "maj:min": rdevs(self.part_dev)})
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
                        raise FileNotFoundError(str(path))
                    return SimpleNamespace(st_mode=stat.S_IFREG if fault == "nonblock-partition" else stat.S_IFBLK,
                                           st_rdev=self.loop_dev if fault == "wrong-device-number" else self.part_dev)
                return original_stat(path, *args, **kwargs)

            def sleep(seconds):
                self.assertGreater(seconds, 0)
                now[0] += seconds

            error = None
            def act(top):
                self.assertEqual(top, expected_root)
                events.append("edit")
                return "observed"

            fixture = SimpleNamespace(image=image)
            with patch.object(recovery, "attached", attached), patch.object(recovery, "mounted", mounted), \
                    patch.object(recovery.subprocess, "run", run), patch.object(Path, "stat", fake_stat), \
                    patch.object(recovery.time, "monotonic", lambda: now[0]), patch.object(recovery.time, "sleep", sleep):
                try:
                    self.assertEqual(recovery.RestoreTest.edit(fixture, act), "observed")
                except RuntimeError as caught:
                    error = str(caught)
            return events, error, now[0]

    def test_ready_and_delayed_partition_is_observed_before_mount(self):
        for fault, queries in ((None, 1), ("delayed-partition", 2), ("delayed-node", 2)):
            with self.subTest(fault=fault):
                events, error, elapsed = self.scenario(fault)
                self.assertIsNone(error)
                self.assertEqual(events.count("update"), 1)
                self.assertEqual(events.count("partition-query"), queries)
                self.assertEqual(events.count("identity"), 2)
                self.assertLess(events.index("partition-query"), events.index("mount"))
                self.assertEqual(events[-4:], ["mount", "edit", "umount", "detach"])
                self.assertEqual(elapsed > 0, queries > 1)

    def test_invalid_or_failed_readback_never_mounts_or_edits_and_detaches(self):
        for fault in ("wrong-image", "wrong-inode", "wrong-backing-device", "changed-attachment",
                      "nonblock-loop", "wrong-loop-number", "identity-status", "update-status",
                      "partition-status", "wrong-parent", "wrong-number", "wrong-type", "nonblock-partition",
                      "wrong-device-number"):
            with self.subTest(fault=fault):
                events, error, elapsed = self.scenario(fault)
                self.assertIsNotNone(error)
                self.assertNotIn("mount", events)
                self.assertNotIn("edit", events)
                self.assertEqual(events[0], "attach")
                self.assertEqual(events[-1], "detach")
                self.assertEqual(elapsed, 0)
                self.assertLessEqual(events.count("update"), 1)

    def test_absent_partition_or_node_times_out_without_mount_or_retrying_update(self):
        for fault in ("missing-partition", "missing-node"):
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
                self.assertEqual(events[-1], "detach")


if __name__ == "__main__":
    unittest.main()
