"""Tests of the package lock and the checks of a finished live root."""
from pathlib import Path
import gzip
import hashlib
import importlib.util
import io
import json
import sys
import tarfile
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs as root
SOURCE = Path(__file__).resolve().parents[2] / "image/build_records.py"
spec = importlib.util.spec_from_file_location("build_records", SOURCE)
build_records = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_records)


class ScratchTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)

    def write(self, path: str, text: str = "", mode: int = 0o644) -> Path:
        target = self.scratch / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        target.chmod(mode)
        return target


class LockTest(ScratchTest):
    def setUp(self):
        super().setUp()
        digest = hashlib.sha256(b"package").hexdigest()
        self.write("nano-1-1-x86_64.pkg.tar.zst", "package")
        desc = (f"%FILENAME%\nnano-1-1-x86_64.pkg.tar.zst\n\n%NAME%\nnano\n\n%VERSION%\n1-1\n\n%ARCH%\nx86_64\n\n"
                f"%SHA256SUM%\n{digest}\n\n%LICENSE%\nGPL-3.0-or-later\nother\n\n%DEPENDS%\nncurses\n").encode()
        with tarfile.open(self.scratch / "core.db", "w:gz") as archive:
            entry = tarfile.TarInfo("nano-1-1/desc")
            entry.size = len(desc)
            archive.addfile(entry, io.BytesIO(desc))
        self.index = build_records.read_index(self.scratch / "core.db", "core")

    def lock(self, installed: str) -> list[dict]:
        return build_records.lock_packages(installed, self.index, self.scratch)

    def test_lock(self):
        package, = self.lock("nano 1-1\n")
        self.assertEqual((package["name"], package["version"], package["repository"], package["filename"]),
                         ("nano", "1-1", "core", "nano-1-1-x86_64.pkg.tar.zst"))
        self.assertEqual(package["sha256"], hashlib.sha256(b"package").hexdigest())
        self.assertEqual(package["licenseMetadata"], ["GPL-3.0-or-later", "other"])

    def test_refusals(self):
        for installed, reason in (("vim 1-1\n", "not in the pinned"), ("nano 2-1\n", "pinned snapshot has 1-1"),
                                  ("", "empty")):
            with self.subTest(installed), self.assertRaisesRegex(build_records.RecordError, reason):
                self.lock(installed)
        self.write("nano-1-1-x86_64.pkg.tar.zst", "changed")
        with self.assertRaisesRegex(build_records.RecordError, "does not match"):
            self.lock("nano 1-1\n")


class EnvironmentTest(ScratchTest):
    """The build system must be what the lock's build list says, no more and no less."""

    def setUp(self):
        super().setUp()
        self.input_lock = build_records.decode(build_records.INPUT_LOCK.read_bytes())
        self.build = [package for package in self.input_lock.packages if package.target == "build"]
        for package in self.build:
            self.install(package.name, package.version)

    def install(self, name: str, version: str) -> Path:
        return self.write(f"var/lib/pacman/local/{name}-{version}/desc")

    def problems(self) -> list[str]:
        return build_records.check_environment(self.scratch, self.input_lock)

    def test_the_locked_build_system(self):
        self.assertEqual(self.problems(), [])

    def test_extra_absent_and_other_packages_are_named(self):
        package = next(package for package in self.build if package.name == "libpcap")
        path = self.scratch / f"var/lib/pacman/local/{package.name}-{package.version}"
        path.rename(path.with_name("libpcap-9.9-1"))
        self.install("lib-extra", "1:2.0+r3-1.1")
        next(self.scratch.glob("var/lib/pacman/local/procps-ng-*/desc")).unlink()
        self.assertEqual([problem.split(", ")[0] for problem in self.problems()], [
            "build system: lib-extra is 1:2.0+r3-1.1", "build system: libpcap is 9.9-1",
            "build system: procps-ng is absent"])


class ImageListTest(unittest.TestCase):
    """The packages of the finished image must be those of the lock's image list."""

    def test_only_the_locked_image_is_accepted(self):
        lock = build_records.decode(build_records.INPUT_LOCK.read_bytes())
        lines = [f"{package.name} {package.version}\n" for package in lock.packages if package.target == "image"]
        build_records.check_image_list("".join(lines), lock)
        with self.assertRaisesRegex(build_records.RecordError, f"{lines[0].split()[0]} is absent, not .+, extra is 1-1, not absent"):
            build_records.check_image_list("".join(sorted([*lines[1:], "extra 1-1\n"])), lock)


class RootTest(ScratchTest):
    def setUp(self):
        super().setUp()
        self.write("usr/lib/os-release", "NAME=Ferox\nID=ferox\n")
        self.write("etc/hostname", "ferox\n")
        self.write("etc/issue", "Ferox\n")
        self.write("etc/machine-id", "uninitialized\n")
        self.write("etc/shadow", "root:*:14871::::::\ndbus:!*:20000::::::\n")
        self.write("usr/local/bin/ferox-install", mode=0o755)
        self.write("usr/lib/modules/1/vmlinuz")
        self.write("usr/share/ferox/live-only.txt", "/etc/hostname\n/var/lib/ferox/pacman-keyring-ready\n")

    def test_good_root(self):
        self.assertEqual(build_records.check_root(self.scratch), [])

    def test_each_problem_is_reported(self):
        cases = {
            "ID=ferox": lambda: self.write("usr/lib/os-release", "ID=arch\n"),
            "every machine": lambda: self.write("etc/machine-id", "0123\n"),
            "root is not locked": lambda: self.write("etc/shadow", "root::14871::::::\n"),
            "secret shared": lambda: self.write("etc/pacman.d/gnupg/private-keys-v1.d/a.key"),
            "not executable": lambda: self.write("usr/local/bin/ferox-install", mode=0o644),
            "live-only.txt lists": lambda: self.write("usr/share/ferox/live-only.txt", "/missing\n"),
            "sshd.service is enabled": self.enable_sshd,
        }
        for number, (reason, damage) in enumerate(cases.items(), 1):
            damage()
            problems = build_records.check_root(self.scratch)
            self.assertEqual(len(problems), number, problems)
            self.assertTrue(any(reason in problem for problem in problems), problems)

    def enable_sshd(self):
        wants = self.scratch / "etc/systemd/system/multi-user.target.wants"
        wants.mkdir(parents=True)
        (wants / "sshd.service").symlink_to("/usr/lib/systemd/system/sshd.service")


class ReceiptTest(ScratchTest):
    """The receipt's byte identity belongs to a completed staged result, not a partial file."""

    def setUp(self):
        super().setUp()
        from ferox_image.workspace import Job

        self.iso = self.write("fixture.iso", "closed fixture bytes")
        self.data = self.iso.read_bytes()
        self.identity = {"digest": "sha256:" + hashlib.sha256(self.data).hexdigest(), "bytes": len(self.data)}
        self.contents = {"kind": "ferox-image-contents", "schemaVersion": 1,
                         "image": {"filename": self.iso.name, **self.identity},
                         "root": {"identity": "fixture-root", "paths": {}}, "media": {"identity": "fixture-medium"}}
        self.authoring = {"kind": "ferox-medium-authoring", "schemaVersion": 1, "iso": dict(self.identity),
                          "identity": {}, "transports": [], "payload": {}, "volume": {}}
        self.record("job/inputs/admission.json", {"lock": "fixture-lock", "policy": "fixture-policy", "inputs": []})
        self.record("job/plan.json", {"rows": [{"row": "x86_64-bios"}]})
        table = json.loads((build_records.HERE / "build-stages.json").read_text())["stages"]
        self.tools = {use: {name: f"{name} 1" for row in table.values() for name in row[use] if name != "grep"}
                      for use in ("host", "buildRoot")}
        self.record("job/tools.json", self.tools)
        self.record("job/acquisition.json", {"observations": []})
        self.record("job/build/payload.json",
                    {key: {} for key in ("frozen", "paths", "objects", "packed", "readBack", "settings")})
        (self.scratch / "job/root").mkdir()
        job = Job(self.scratch / "job", "fixture-job", {}, "fixture-build", {})
        self.prepared = job.complete("inputs").complete("prepare")
        self.complete = self.prepared.complete("build")
        self.args = SimpleNamespace(
            iso=self.iso, job=self.complete.directory, label="FIXTURE", epoch=1,
            lock=self.record("packages.lock.json", {"packages": [{"name": "linux", "version": "1"},
                                                                 {"name": "intel-ucode", "version": "1"}],
                                                    "buildEnvironment": [{"name": "grep", "version": "3"}]}),
            contents=self.scratch / "contents.json.gz", revision="fixture-revision", modified="no",
            output=self.scratch / "build-receipt.json")
        self.inputs = json.loads(build_records.INPUTS.read_text())

    def record(self, path, data):
        return self.write(path, json.dumps(data))

    def witnesses(self):
        self.record("job/authoring.json", self.authoring)
        self.args.contents.write_bytes(gzip.compress(json.dumps(self.contents).encode()))

    def receipt(self):
        self.witnesses()
        build_records.write_receipt(self.args, self.inputs)

    def refused(self, reason):
        with self.assertRaisesRegex(build_records.RecordError, reason):
            self.receipt()
        self.assertFalse(self.args.output.exists())

    def test_completed_result_matches_an_independent_digest_and_length(self):
        self.receipt()
        image = json.loads(self.args.output.read_text())["image"]
        readback = self.iso.read_bytes()
        self.assertEqual(image, {"filename": self.iso.name, "sha256": hashlib.sha256(readback).hexdigest(),
                                 "sizeBytes": len(readback), "volumeLabel": "FIXTURE"})

    def test_each_stage_names_its_tools_and_a_missing_helper_stops_the_receipt(self):
        self.receipt()
        stages = json.loads(self.args.output.read_text())["stages"]
        self.assertEqual(stages["medium"]["buildRoot"]["xorriso"], "xorriso 1")
        self.assertEqual(stages["root"]["buildRoot"]["grep"], "grep 3")
        self.args.output.unlink()
        del self.tools["buildRoot"]["mtools"]
        self.record("job/tools.json", self.tools)
        with self.assertRaises(build_records.Refusal) as refusal:
            self.receipt()
        self.assertEqual([(item.code, item.path, item.subject) for item in refusal.exception.diagnostics],
                         [("incomplete-context", "/stages/root", "mtools"), ("incomplete-context", "/stages/payload", "mtools")])
        self.assertFalse(self.args.output.exists())

    def test_prepared_but_not_completed_job_cannot_issue_a_final_receipt(self):
        self.prepared.save()
        self.refused("completed stages")

    def test_stage_order_and_seal_records_must_be_complete(self):
        path = self.complete.directory / "job.json"
        original = json.loads(path.read_text())
        rows = original["completed"]
        for changed in ([rows[1], rows[0], rows[2]], [*rows, rows[2]],
                        [*rows[:2], {**rows[2], "made": None}], [*rows[:2], {**rows[2], "made": ""}]):
            with self.subTest(changed=changed):
                self.record("job/job.json", {**original, "completed": changed})
                self.refused("completed stages")

    def test_a_shorter_or_same_length_changed_copy_is_not_the_finished_medium(self):
        for changed in (self.data[:-1], b"x" * len(self.data)):
            with self.subTest(changed=changed):
                self.iso.write_bytes(changed)
                self.refused("authoring")

    def test_both_readbacks_must_name_the_same_bytes(self):
        for record, key, reason in ((self.authoring, "iso", "authoring"), (self.contents, "image", "contents")):
            original = record[key]
            for changed in ({**original, "digest": "sha256:" + "0" * 64},
                            {**original, "bytes": len(self.data) - 1},
                            {**original, "bytes": float(len(self.data))},
                            {**original, "bytes": True},
                            {**original, "digest": None}, {"bytes": len(self.data)}, None, []):
                with self.subTest(record=reason, changed=changed):
                    record[key] = changed
                    self.refused(reason)
            record[key] = original
        self.contents["image"]["filename"] = "other.iso"
        self.refused("contents")

    def test_empty_result_cannot_issue_a_receipt(self):
        self.iso.write_bytes(b"")
        empty = {"digest": "sha256:" + hashlib.sha256(b"").hexdigest(), "bytes": 0}
        self.authoring["iso"] = empty
        self.contents["image"] = {"filename": self.iso.name, **empty}
        self.refused("empty")

    def test_non_regular_result_cannot_issue_a_receipt(self):
        alternate = self.write("linked.iso", self.data.decode())
        self.iso.unlink()
        self.iso.symlink_to(alternate.name)
        self.refused("regular file")

    def test_wrong_record_kinds_and_versions_are_not_witnesses(self):
        for record, reason in ((self.authoring, "authoring"), (self.contents, "contents")):
            for key, wrong in (("kind", "wrong"), ("schemaVersion", True), ("schemaVersion", 2)):
                with self.subTest(reason=reason, key=key, wrong=wrong):
                    previous = record[key]
                    record[key] = wrong
                    self.refused(reason)
                    record[key] = previous

    def test_image_that_changes_during_readback_cannot_issue_a_receipt(self):
        original_open = Path.open
        for change in ("append", "replace"):
            with self.subTest(change=change):
                self.iso.write_bytes(self.data)
                seen = []

                # Only this ordinary fixture is changed, at the first read rather than by a racing thread.
                # Replacement preserves all bytes to distinguish pathname identity from digest equality.
                def mutate():
                    if seen:
                        return
                    seen.append(change)
                    if change == "append":
                        with original_open(self.iso, "ab") as stream:
                            stream.write(b" extra bytes")
                    else:
                        alternate = self.write("replacement.iso", self.data.decode())
                        alternate.replace(self.iso)

                class ChangedRead:
                    def __init__(self, stream):
                        self.stream = stream

                    def __enter__(self):
                        return self

                    def __exit__(self, *exc):
                        return self.stream.__exit__(*exc)

                    def __getattr__(self, name):
                        return getattr(self.stream, name)

                    def read(self, *args):
                        result = self.stream.read(*args)
                        mutate()
                        return result

                    def readinto(self, *args):
                        result = self.stream.readinto(*args)
                        mutate()
                        return result

                def open_image(path, mode="r", *args, **kwargs):
                    stream = original_open(path, mode, *args, **kwargs)
                    return ChangedRead(stream) if path == self.iso and mode == "rb" else stream

                with patch.object(Path, "open", open_image):
                    self.refused("changed during readback")
                self.assertEqual(seen, [change])


if __name__ == "__main__":
    unittest.main()
