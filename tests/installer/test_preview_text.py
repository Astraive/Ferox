"""Exercise the installer's text renderer without running the installer or using a disk."""
from pathlib import Path
import re
import subprocess
import unittest

INSTALLER = Path(__file__).resolve().parents[2] / "image/profile/airootfs/usr/local/bin/ferox-install"

PLAN = """disk.path=/dev/vda
disk.model=not known
disk.serial=ferox-disk0
disk.connection=virtio
disk.bytes=12884901888
disk.sector-bytes=512
now.1.path=/dev/vda
now.1.bytes=12884901888
now.1.name=
now.1.type=
now.1.label=
now.1.holds=nothing that is recognised, and only zeros where it was sampled
now.1.used-bytes=
layout.boot-code=bios
layout.1.size-mib=1
layout.2.size-mib=512
layout.2.mounted=/efi
layout.3.size-mib=11773
layout.3.label=ferox
layout.3.subvolumes=@:/ @home:/home @log:/var/log @snapshots:/.snapshots
layout.3.snapshot=/.snapshots/installed
settings.user=tester
settings.boot-entry=no
unchanged=every other disk, and the computer's own list of boot entries
"""


def render_preview(hostname, locale, keymap, time_zone, user="tester"):
    # Run only the real renderer and its two pure helpers. In particular, never
    # source the installer, whose entry point examines physical devices.
    source = INSTALLER.read_text()
    functions = [re.search(rf"^{name}\(\) \{{[^\n]+$", source, re.M).group() for name in ("say", "gib")]
    functions.append(re.search(r"^preview\(\) \{\n.*?^\}", source, re.M | re.S).group())
    plan = PLAN.replace("settings.user=tester\n", f"settings.user={user}\n")
    plan += (f"settings.hostname={hostname}\nsettings.locale={locale}\n"
             f"settings.keymap={keymap}\nsettings.time-zone={time_zone}\n")
    script = "\n".join(["set -euo pipefail", "readonly MIB=1048576", *functions, "plan=$(cat)", "preview"])
    return subprocess.run(["bash", "--noprofile", "--norc", "-c", script], input=plan, text=True,
                          capture_output=True, check=True, timeout=5,
                          env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TERM": "dumb", "COLUMNS": "80"}).stdout


class PreviewTextTest(unittest.TestCase):
    def test_settings_remain_readable_with_80_columns(self):
        for hostname, locale, keymap, time_zone in (
                ("ferox", "C.UTF-8", "us", "UTC"),
                ("ferox", "de_DE.UTF-8", "de-latin1", "Europe/Berlin"),
                ("h" * 63, "C.UTF-8", "us", "UTC")):
            with self.subTest(hostname=hostname, locale=locale):
                shown = render_preview(hostname, locale, keymap, time_zone)
                for label, value in (("host name", hostname), ("language", locale),
                                     ("keyboard", keymap), ("time zone", time_zone)):
                    self.assertIn(f"{label} {value}", shown)
                self.assertLessEqual(max(map(len, shown.splitlines())), 80, shown)

    def test_account_summary_remains_readable_with_80_columns(self):
        # check_names accepts up to 31 lower-case letters in a login name.
        # A preview without a selected user is allowed as well.
        for user in ("tester", "u" * 31, ""):
            with self.subTest(user=user):
                shown = render_preview("ferox", "C.UTF-8", "us", "UTC", user)
                self.assertIn(f"one user with sudo ({user})" if user else
                              "one user with sudo,", shown)
                self.assertIn("root login locked", shown)
                self.assertIn("the read-only snapshot", shown)
                self.assertIn("/.snapshots/installed of the finished system", shown)
                self.assertLessEqual(max(map(len, shown.splitlines())), 80, shown)


if __name__ == "__main__":
    unittest.main()
