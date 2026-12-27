"""Check the installer's read-only locale guard against synthetic medium data."""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

INSTALLER = Path(__file__).resolve().parents[2] / "image/profile/airootfs/usr/local/bin/ferox-install"

# Representative lines from usr/share/i18n/SUPPORTED in the glibc package
# locked by image/inputs.lock.json (2.44+r95+ga19add984c22-1). C.UTF-8 is
# deliberately absent: the built-in default does not require a SUPPORTED row.
SUPPORTED = """be_BY.UTF-8 UTF-8
be_BY CP1251
be_BY@latin UTF-8
ca_ES.UTF-8 UTF-8
ca_ES ISO-8859-1
ca_ES@euro ISO-8859-15
ca_ES@valencia UTF-8
de_DE.UTF-8 UTF-8
de_DE ISO-8859-1
de_DE@euro ISO-8859-15
en_IN UTF-8
eo UTF-8
sr_RS UTF-8
sr_RS@latin UTF-8
"""


class LocaleChoicesTest(unittest.TestCase):
    def setUp(self):
        work = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(work)
        share = self.root / "usr/share"
        for relative, content in (("kbd/keymaps/us.map.gz", b"fixture"),
                                  ("zoneinfo/UTC", b"TZif2"),
                                  ("i18n/SUPPORTED", SUPPORTED.encode())):
            path = share / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

    def check_locale(self, value):
        # Run only the actual read-only check and error helper; never source
        # the installer, which has a device-selection entry point.
        source = INSTALLER.read_text()
        die = re.search(r"^die\(\) \{[^\n]+$", source, re.M).group()
        choices = re.search(r"^check_choices\(\) \{\n.*?^\}", source, re.M | re.S).group()
        script = "\n".join(["set -euo pipefail", die, choices, 'source_root=$1; locale=$2',
                            "keymap=us; time_zone=UTC; boot_entry=no", "check_choices"])
        return subprocess.run(["bash", "--noprofile", "--norc", "-c", script, "bash", str(self.root), value],
                              text=True, capture_output=True, timeout=5,
                              env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})

    def test_accepts_only_utf8_locale_names_listed_by_the_medium(self):
        for locale in ("C.UTF-8", "de_DE.UTF-8", "en_IN", "eo", "be_BY@latin", "ca_ES@valencia", "sr_RS@latin"):
            with self.subTest(locale=locale):
                result = self.check_locale(locale)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_refuses_unknown_non_utf8_and_malformed_names(self):
        for locale in ("de_DE", "de_DE@euro", "be_BY", "ca_ES@euro", "xx_XX", "xx_XX.UTF-8",
                       "en_IN.UTF-8", "en_IN\neo", "../en_IN", "-e", ""):
            with self.subTest(locale=locale):
                result = self.check_locale(locale)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("no language", result.stderr)
                self.assertIn("grep UTF-8 /usr/share/i18n/SUPPORTED", result.stderr)


if __name__ == "__main__":
    unittest.main()
