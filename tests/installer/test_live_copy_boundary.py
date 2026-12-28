"""Exercise only the installer's packed-source selection and copy helpers.

These are temporary rooted trees, not guests, filesystems or real discovery
protocols. The BRG-004 installed-boot and stale-generation cases are not run.
"""
from pathlib import Path
import hashlib
import re
import subprocess
import tempfile
import unittest

INSTALLER = Path(__file__).resolve().parents[2] / "image/profile/airootfs/usr/local/bin/ferox-install"

# Independent synthetic manifest, deliberately different from the live fixture.
NATIVE = {
    "var/lib/pacman/local/native-example-1-1/desc": b"%NAME%\nnative-example\n%VERSION%\n1-1\n",
    "var/lib/pacman/local/another-native-2-1/desc": b"%NAME%\nanother-native\n%VERSION%\n2-1\n",
}
# Arbitrary test markers, not Scud, Glint or catalog interface definitions.
DISCOVERY = {
    "var/lib/ferox/test-live-discovery/scud": b"fixture-live-package-provider\n",
    "var/cache/ferox/test-live-discovery/glint": b"fixture-live-customization-provider\n",
    "home/live/.cache/ferox-test-catalog": b"fixture-transient-catalog\n",
}
LIVE_NATIVE = {
    "var/lib/pacman/local/native-example-1-1/desc": b"%NAME%\nnative-example\n%VERSION%\nlive-only\n",
    "var/lib/pacman/local/live-only-9-1/desc": b"%NAME%\nlive-only\n%VERSION%\n9-1\n",
}


def write_files(root, files):
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def manifest(root):
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file()}


class LiveCopyBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.scratch = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.packed = self.scratch / "packed"
        self.live = self.scratch / "live"
        self.target = self.scratch / "installed-copy"
        self.work = self.scratch / "work"
        for root in (self.packed, self.live, self.target, self.work):
            root.mkdir()
        write_files(self.packed, NATIVE)
        write_files(self.live, NATIVE | LIVE_NATIVE | DISCOVERY)
        self.expected = {name: hashlib.sha256(content).hexdigest() for name, content in NATIVE.items()}
        self.live_before = manifest(self.live)

    def copy_from(self, wrong_source=False):
        # Extract exactly the real helpers, never source the installer entrypoint.
        # Substitute only the mount path in find_source with a temporary tree.
        source = INSTALLER.read_text()
        find_source = re.search(r"^find_source\(\) \{\n.*?^\}", source, re.M | re.S).group()
        find_source = find_source.replace("/run/archiso/airootfs", "$packed")
        copy_tree = re.search(r"^copy_tree\(\) \{\n.*?^\}", source, re.M | re.S).group()
        die = re.search(r"^die\(\) \{[^\n]+$", source, re.M).group()
        # findmnt answers a fixture question only. The mount branch must never run.
        script = "\n".join([
            "set -euo pipefail", die, find_source, copy_tree,
            'packed=$1; live=$2; target=$3; work=$4; wrong=$5',
            'findmnt() { [[ "$*" == "-nro FSTYPE --mountpoint $packed" ]] || return 1; printf "squashfs\\n"; }',
            'mount() { echo "unexpected mount" >&2; exit 99; }',
            'find_source; printf "%s\\n" "$source_root"',
            # Test-only counterexample: if a later caller selected the live root
            # rather than the packed source, the same actual copy must fail the witness.
            'if [[ "$wrong" == yes ]]; then source_root=$live; fi',
            "copy_tree",
        ])
        result = subprocess.run(
            ["bash", "--noprofile", "--norc", "-c", script, "bash", str(self.packed),
             str(self.live), str(self.target), str(self.work), "yes" if wrong_source else "no"],
            capture_output=True, text=True, timeout=10,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"{self.packed}\n")
        self.assertEqual(manifest(self.packed), self.expected)
        self.assertEqual(manifest(self.live), self.live_before)

    def assert_copy_boundary(self):
        # A count alone could hide a changed package or a live-only entry.
        self.assertEqual(manifest(self.target), self.expected)
        for name in DISCOVERY:
            self.assertFalse((self.target / name).exists(), name)

    def test_packed_copy_excludes_live_discovery_and_preserves_native_inventory(self):
        self.assertNotEqual(self.live_before, self.expected)
        self.copy_from()
        self.assert_copy_boundary()

    def test_witness_refuses_a_copy_from_the_wrong_root(self):
        self.copy_from(wrong_source=True)
        self.assertTrue(all((self.target / name).is_file() for name in DISCOVERY))
        self.assertNotEqual(manifest(self.target), self.expected)
        with self.assertRaises(AssertionError):
            self.assert_copy_boundary()


if __name__ == "__main__":
    unittest.main()
