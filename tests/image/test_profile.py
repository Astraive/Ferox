"""Static checks of the image profile. They need neither root nor anything from Arch."""
from pathlib import Path
import configparser
import json
import re
import shlex
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "image/profile"
OVERLAY = PROFILE / "airootfs"
UNITS = OVERLAY / "etc/systemd/system"
CONSOLES = "console=tty0 console=ttyS0,115200"


def lines(path: Path) -> list[str]:
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]


def overlay_files() -> list[Path]:
    return [path for path in OVERLAY.rglob("*") if path.is_file() and not path.is_symlink()]


class ProfileTest(unittest.TestCase):
    def test_profiledef(self):
        script = 'source "$1"; for v in iso_name iso_version iso_label install_dir arch pacman_conf ' \
                 'airootfs_image_type; do echo "$v=${!v}"; done; echo "modes=${bootmodes[*]}"; ' \
                 'echo "installer=${file_permissions[/usr/local/bin/ferox-install]}"; ' \
                 'echo "status=${file_permissions[/usr/local/bin/ferox-status]}"'
        result = subprocess.run(["bash", "-euc", f"declare -A file_permissions; {script}", "profile",
                                 PROFILE / "profiledef.sh"], check=True, capture_output=True, text=True)
        self.assertEqual(dict(line.split("=", 1) for line in result.stdout.splitlines()), {
            "iso_name": "ferox", "iso_version": "0.1.0-alpha.1", "iso_label": "FEROX_010A1", "install_dir": "ferox",
            "arch": "x86_64", "pacman_conf": "pacman.conf", "airootfs_image_type": "squashfs",
            "modes": "bios.syslinux uefi.systemd-boot", "installer": "0:0:755", "status": "0:0:755"})

    def test_build_script_uses_the_profile_names(self):
        script = (ROOT / "scripts/build-iso.sh").read_text()
        self.assertIn("iso=ferox-0.1.0-alpha.1-x86_64.iso", script)
        self.assertIn("label=FEROX_010A1", script)

    def test_every_boot_entry_ends_with_both_consoles(self):
        found = []
        for path in PROFILE.glob("syslinux/*.cfg"):
            found += re.findall(r"^APPEND (.*)$", path.read_text(), re.MULTILINE)
        self.assertEqual(len(found), 1)
        entries = list(PROFILE.glob("efiboot/loader/entries/*.conf"))
        self.assertEqual(len(entries), 1)
        found += re.findall(r"^options\s+(.*)$", entries[0].read_text(), re.MULTILINE)
        self.assertEqual(len(found), 2)
        for options in found:
            self.assertTrue(options.endswith(f" {CONSOLES}"), options)
            self.assertIn("archisosearchuuid=%ARCHISO_UUID% ferox.image=%FEROX_IMAGE%", options)

    def test_boot_menus_do_not_wait_long(self):
        self.assertIn("TIMEOUT 30", (PROFILE / "syslinux/syslinux.cfg").read_text().splitlines())  # tenths
        loader = (PROFILE / "efiboot/loader/loader.conf").read_text().splitlines()
        self.assertIn("timeout 3", loader)
        self.assertIn("default 01-ferox.conf", loader)

    def test_package_list(self):
        packages = lines(PROFILE / "packages.x86_64")
        for package in packages:
            # mkarchiso would pass trailing blanks on to pacman as part of the name.
            self.assertRegex(package, r"^[a-z0-9][a-z0-9+.@_-]*$")
        self.assertEqual(len(packages), len(set(packages)))
        needed = {"base", "linux", "intel-ucode", "mkinitcpio", "mkinitcpio-archiso", "syslinux", "networkmanager",
                  "sudo", "btrfs-progs", "dosfstools", "e2fsprogs", "gptfdisk", "arch-install-scripts",
                  "squashfs-tools", "grub", "efibootmgr"}
        self.assertLessEqual(needed, set(packages))
        self.assertFalse({"openssh", "cloud-init", "linux-firmware"} & set(packages))

    def test_microcode_is_loaded_early(self):
        hooks = re.search(r"^HOOKS=\((.*)\)$", (OVERLAY / "etc/mkinitcpio.conf.d/archiso.conf").read_text(), re.M)
        # "autodetect" would fit the build machine only. "ferox-live" adds the microcode; test_early_boot.py reads it.
        # It is before "udev", which is the first to use the file systems that it checks.
        self.assertEqual(hooks[1].split(), ["base", "ferox-live", "udev"])
        self.assertIn("add_file_early - /kernel/x86/microcode/GenuineIntel.bin",
                      (OVERLAY / "etc/initcpio/install/ferox-live").read_text())


class SafeDefaultsTest(unittest.TestCase):
    def test_no_account_or_secret_is_shipped(self):
        for name in ("etc/passwd", "etc/shadow", "etc/gshadow", "etc/sudoers", "etc/ssh", "etc/pacman.d/gnupg",
                     "etc/machine-id", "root"):
            self.assertFalse((OVERLAY / name).exists(), name)
        for path in overlay_files():
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"\$(1|2[aby]|5|6|7|y|gy)\$[./A-Za-z0-9]", f"password hash in {path}")
            self.assertNotIn("PRIVATE KEY", text)

    def test_enabled_units(self):
        enabled = {}
        for path in UNITS.rglob("*"):
            if path.is_symlink():
                enabled[str(path.relative_to(UNITS))] = str(path.readlink())
        self.assertEqual(enabled, {
            "archlinux-keyring-wkd-sync.timer": "/dev/null",
            "default.target": "/usr/lib/systemd/system/multi-user.target",
            "systemd-firstboot.service": "/dev/null",
            "systemd-loop@.service": "/dev/null",
            "dbus-org.freedesktop.nm-dispatcher.service": "/usr/lib/systemd/system/NetworkManager-dispatcher.service",
            "multi-user.target.wants/NetworkManager.service": "/usr/lib/systemd/system/NetworkManager.service",
            "sysinit.target.wants/ferox-live-started.service": "/usr/lib/systemd/system/ferox-live-started.service",
            "multi-user.target.wants/ferox-pacman-keyring.service":
                "/usr/lib/systemd/system/ferox-pacman-keyring.service",
        })

    def test_presets_start_little(self):
        self.assertEqual(lines(OVERLAY / "etc/systemd/system-preset/10-ferox.preset"),
                         ["enable getty@.service", "enable NetworkManager.service",
                          "enable ferox-live-started.service", "enable ferox-pacman-keyring.service", "disable *"])

    def test_nothing_waits_for_the_network(self):
        for path in overlay_files():
            if "/systemd/" in str(path):
                self.assertNotRegex(path.read_text(), r"network-online|wait-online", str(path))

    def test_autologin_is_on_local_consoles_only(self):
        found = [str(path.relative_to(OVERLAY)) for path in overlay_files()
                 if path.name != "ferox-install" and "--autologin" in path.read_text()]
        self.assertCountEqual(found, [f"etc/systemd/system/{unit}@.service.d/ferox-live-autologin.conf"
                                      for unit in ("getty", "serial-getty")])

    def test_a_shell_that_cannot_run_is_not_started_for_ever(self):
        """The guest test breaks the shell on the serial line only, so the screen's file is read here."""
        for unit in ("getty", "serial-getty"):
            with self.subTest(unit):
                text = (OVERLAY / f"etc/systemd/system/{unit}@.service.d/ferox-live-autologin.conf").read_text()
                section = text.partition("[Unit]\n")[2].partition("\n[")[0].split()
                self.assertEqual(section, ["StartLimitIntervalSec=120", "StartLimitBurst=10"])

    def test_connectivity_check_is_off(self):
        config = configparser.ConfigParser()
        config.read(OVERLAY / "etc/NetworkManager/conf.d/20-connectivity.conf")
        self.assertFalse(config.getboolean("connectivity", "enabled"))


class LiveOnlyTest(unittest.TestCase):
    MADE_LATER = {"/usr/share/ferox/live/boot/intel-ucode.img",  # by a pacman hook
                  "/var/lib/ferox/pacman-keyring-ready",         # at runtime
                  "/version"}                                    # by mkarchiso

    def setUp(self):
        self.listed = (OVERLAY / "usr/share/ferox/live-only.txt").read_text().splitlines()

    def test_paths_are_plain_and_real(self):
        self.assertEqual(self.listed, sorted(set(self.listed)))
        for line in self.listed:
            self.assertRegex(line, r"^/[A-Za-z0-9@._/-]+$")
            self.assertNotIn("..", line)
            path = OVERLAY / line.lstrip("/")
            self.assertTrue(line in self.MADE_LATER or path.is_symlink() or path.is_file(), line)

    def test_every_live_piece_is_listed(self):
        for path in overlay_files():
            text = path.read_text(encoding="utf-8")
            if "Live medium only" in text or "-live" in path.name:
                self.assertIn(f"/{path.relative_to(OVERLAY)}", self.listed)
        masks = [path for path in OVERLAY.rglob("*") if path.is_symlink() and str(path.readlink()) == "/dev/null"]
        self.assertEqual(len(masks), 4)
        for path in masks:
            self.assertIn(f"/{path.relative_to(OVERLAY)}", self.listed)


class IdentityTest(unittest.TestCase):
    def test_os_release(self):
        text = (OVERLAY / "usr/share/ferox/os-release").read_text()
        values = dict(line.split("=", 1) for line in shlex.split(text))
        self.assertEqual({key: values[key] for key in ("NAME", "PRETTY_NAME", "ID", "ID_LIKE", "VERSION_ID")}, {
            "NAME": "Ferox", "PRETTY_NAME": "Ferox Linux (prototype)", "ID": "ferox", "ID_LIKE": "arch",
            "VERSION_ID": "0.1.0-alpha.1"})
        self.assertEqual((OVERLAY / "etc/hostname").read_text(), "ferox\n")

    def test_packaged_os_release_is_not_overlaid(self):
        # Arch's filesystem package owns these paths, so pacman would refuse to install it.
        for name in ("etc/os-release", "usr/lib/os-release"):
            self.assertFalse((OVERLAY / name).exists() or (OVERLAY / name).is_symlink())


class InputsTest(unittest.TestCase):
    def setUp(self):
        self.inputs = json.loads((ROOT / "image/inputs.json").read_text())
        record = json.loads((ROOT / "docs/architecture/input-policy/examples/fnd-001.json").read_text())
        self.reviewed = next(case for case in record["cases"] if case["id"] == "pinned-reference")

    def test_pins_are_the_reviewed_ones(self):
        snapshot = self.reviewed["packageSnapshot"]
        self.assertEqual(self.inputs["architecture"], snapshot["architecture"])
        self.assertEqual(self.inputs["snapshot"]["date"], snapshot["date"])
        self.assertEqual(self.inputs["snapshot"]["indexes"], snapshot["indexes"])
        archiso = self.inputs["archiso"]
        for key in ("version", "filename", "sha256"):
            self.assertEqual(archiso[key], snapshot["samplePackage"][key])
        self.assertEqual(archiso["upstreamRevision"], self.reviewed["upstreamSource"]["revision"])

    def test_bootstrap(self):
        bootstrap = self.inputs["bootstrap"]
        self.assertRegex(bootstrap["signingKeyFingerprint"], r"^[0-9A-F]{40}$")
        self.assertEqual(bootstrap["signatureUrl"], bootstrap["url"] + ".sig")
        self.assertTrue(bootstrap["url"].startswith(
            f"https://archive.archlinux.org/iso/{bootstrap['release']}/archlinux-bootstrap-{bootstrap['release']}-"))
        if bootstrap["sha256"] is not None:
            self.assertRegex(bootstrap["sha256"], r"^[0-9a-f]{64}$")

    def test_build_uses_only_the_snapshot(self):
        config = lines(PROFILE / "pacman.conf")
        expected = "https://archive.archlinux.org/repos/{}/$repo/os/$arch".format(
            self.inputs["snapshot"]["date"].replace("-", "/"))
        self.assertEqual({line for line in config if "://" in line}, {f"Server = {expected}"})
        self.assertFalse([line for line in config if line.startswith("Include")])
        self.assertEqual([line for line in config if line.startswith("SigLevel")],
                         ["SigLevel = Required DatabaseOptional"])

    def test_installed_system_uses_normal_mirrors(self):
        servers = lines(OVERLAY / "etc/pacman.d/mirrorlist")
        self.assertTrue(servers)
        for server in servers:
            self.assertRegex(server, r"^Server = https://\S+/\$repo/os/\$arch$")
            self.assertNotIn("archive.archlinux.org", server)
        self.assertFalse((OVERLAY / "etc/pacman.conf").exists())  # Arch's own file is used


if __name__ == "__main__":
    unittest.main()
