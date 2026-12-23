"""The checks of a finished live root, on small made-up roots. The evidence cases cover the ticket's own examples."""
from dataclasses import replace
from pathlib import Path
import gzip
import hashlib
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import closure, inventory, live_session, native_root, root_files, root_ledger  # noqa: E402
from ferox_image.documents import Refusal, parse_json  # noqa: E402
from ferox_image.linkage import Dynamic  # noqa: E402
from ferox_image.lock import decode as decode_lock  # noqa: E402
from ferox_image.units import USER, Units  # noqa: E402

POLICY = (ROOT / "image/live-session.json").read_bytes()
SYSTEM = "usr/lib/systemd/system"


class RootCase(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def write(self, name: str, text: str = "x\n") -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def link(self, name: str, target: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(target)


class UnitsTest(RootCase):
    def test_drop_ins_apply_from_the_general_to_the_exact_name(self):
        self.write(f"{SYSTEM}/a-b@.service", "[Unit]\nAfter=one.target\n[Service]\nExecStart=/old %i\n")
        self.write(f"{SYSTEM}/service.d/10.conf", "[Unit]\nWants=every.service\n")
        self.write(f"{SYSTEM}/a-.service.d/20.conf", "[Unit]\nWants=prefix.service\n")
        self.write(f"{SYSTEM}/a-b@.service.d/30.conf", "[Service]\nExecStart=\nExecStart=/packaged\n")
        self.write("etc/systemd/system/a-b@.service.d/30.conf",
                   "[Service]\nExecStart=\nExecStart=/new \\\n# a comment\n  %i\n[Unit]\nAfter=\n")
        unit = Units(self.root).unit("a-b@x.service")
        self.assertEqual(unit.values("Service", "ExecStart"), ["/new  x"])
        self.assertLessEqual({"every.service", "prefix.service"}, unit.wanted)
        self.assertIn("one.target", unit.after)  # an empty After= takes nothing back

    def test_aliases_masks_and_absent_units(self):
        self.write(f"{SYSTEM}/broker.service", "[Unit]\nDescription=Bus\n")
        self.write(f"{SYSTEM}/packaged.service", "[Unit]\nDescription=Packaged\n")
        self.write(f"{SYSTEM}/empty.service", "")
        self.link("etc/systemd/system/bus.service", "/usr/lib/systemd/system/broker.service")
        self.link("etc/systemd/system/packaged.service", "/dev/null")
        self.write(f"{SYSTEM}/bus.service.wants/helper.service")
        units = Units(self.root)
        self.assertEqual(units.canonical("bus.service"), "broker.service")
        self.assertIn("helper.service", units.unit("broker.service").wanted)
        self.assertEqual([units.unit(name).state for name in ("packaged.service", "empty.service", "no.service",
                                                              "dev-ttyS0.device")],
                         ["masked", "masked", "missing", "runtime"])

    def test_links_in_a_circle_are_refused(self):
        self.link(f"{SYSTEM}/a.service", "b.service")
        self.link(f"{SYSTEM}/b.service", "a.service")
        with self.assertRaisesRegex(Refusal, "link-loop"):
            Units(self.root)

    def test_a_triggered_unit_brings_its_own_requests(self):
        self.write(f"{SYSTEM}/default.target", "[Unit]\nWants=a.socket\n")
        self.write(f"{SYSTEM}/a.socket", "[Socket]\nListenStream=/run/a\nService=b.service\n")
        self.write(f"{SYSTEM}/b.service", "[Unit]\nWants=c.service\n")
        self.write(f"{SYSTEM}/c.service", "[Unit]\nDescription=C\n")
        self.write("usr/lib/udev/rules.d/1.rules",
                   'ACTION=="add", ENV{SYSTEMD_WANTS}+="d@$name.service"\n'
                   'KERNEL=="x", RUN+="/usr/bin/systemctl --no-block restart c.service"\n')
        self.write(f"{SYSTEM}/d@.service", "[Unit]\nDescription=D\n")
        self.write("usr/share/dbus-1/system-services/x.service", "[D-BUS Service]\nName=x\nExec=/usr/bin/x -d\n")
        units = Units(self.root)
        self.assertEqual({name: sources for name, sources in units.indirect(units.started("default.target")).items()
                          if name != "sysinit.target" and name != "basic.target"},
                         {"b.service": ["a.socket"], "c.service": ["udev:1.rules"], "d@.service": ["udev:1.rules"],
                          "program:/usr/bin/x": ["bus:x"]})

    def test_the_last_autologin_counts(self):
        for options, user in (("--autologin live --autologin root", "root"), ("-a root --autologin=live", "live"), ("", "")):
            self.write(f"{SYSTEM}/getty@.service", f"[Service]\nExecStart=-/usr/bin/agetty {options} - ${{TERM}}\n")
            self.assertEqual(live_session.login_user(Units(self.root), "getty@tty1.service"), user)

    def test_the_users_manager_has_its_own_target_and_a_place_in_xdg(self):
        self.write("usr/lib/systemd/user/main.target", "[Unit]\nDescription=Main\n")
        self.write("usr/lib/systemd/user/default.target", "[Unit]\nDescription=Default\n")
        startup = replace(live_session.decode(POLICY).user, targets=frozenset({"default.target"}), starts={}, on_demand={})
        self.assertEqual(live_session.check_starts(startup, Units(self.root, manager=USER)), [])
        self.link("etc/xdg/systemd/user/default.target", "/usr/lib/systemd/user/main.target")
        found = live_session.check_starts(startup, Units(self.root, manager=USER))
        self.assertEqual([(problem.code, problem.path, problem.subject) for problem in found],
                         [("default-target", "/user/default.target", "main.target"),
                          ("unapproved-start", "/user/", "main.target"),
                          ("reviewed-but-absent", "/user/startup", "default.target")])


class ClosureTest(unittest.TestCase):
    """The rules of the loader, on what readelf would say. The evidence cases read real headers."""
    ROWS = {
        name: {"type": "file", "mode": "0755"}
        for name in ("usr/lib/a/start", "usr/lib/a/liba.so", "usr/lib/a/libb.so", "usr/bin/other")
    } | {name: {"type": "directory"} for name in ("usr", "usr/lib", "usr/lib/a", "usr/bin", "etc")}

    def check(self, **asks):
        programs = {
            "usr/lib/a/start": Dynamic(None, ("liba.so", "libb.so"), ("$ORIGIN",)), "usr/lib/a/liba.so": Dynamic(None, (), ()),
            "usr/lib/a/libb.so": Dynamic(None, ("liba.so",), ()), **asks
        }
        with mock.patch.object(closure, "read", return_value=(programs, {})), \
                mock.patch.object(closure.linkage, "loader_directories", return_value=()):
            return [(item.subject, item.related) for item in closure.check(self.root, self.ROWS, {})[1]]

    root = Path("/nowhere")

    def test_a_library_that_is_loaded_already_is_found_again(self):
        self.assertEqual(self.check(), [])

    def test_another_program_that_loads_only_the_second_library_lacks_the_first(self):
        other = Dynamic(None, ("libb.so",), ("/usr/lib/a",))
        self.assertEqual(self.check(**{"usr/bin/other": other}), [("usr/bin/other", ("liba.so", "/usr/lib/a/libb.so"))])


class PolicyTest(unittest.TestCase):
    def test_a_unit_needs_a_reason(self):
        text = POLICY.replace(b'"tmp.mount": "/tmp in memory."', b'"tmp.mount": " "')
        self.assertNotEqual(text, POLICY)
        with self.assertRaisesRegex(Refusal, "missing-reason.*tmp.mount"):
            live_session.decode(text)

    def test_what_a_guest_may_start(self):
        policy = live_session.decode(POLICY)
        self.assertEqual(live_session.unexpected(policy.system, [
            "getty@tty1.service", "getty@tty3.service", "user@1000.service", "dev-sda.device", "session-4.scope",
            "systemd-coredump@1-2_3.service", "sshd.service", "getty@ttyS1.service"]),
            ["getty@ttyS1.service", "sshd.service"])

    def test_the_profile_starts_what_the_policy_says(self):
        overlay = ROOT / "image/profile/airootfs/etc/systemd/system"
        startup = parse_json(POLICY)["startup"]
        self.assertEqual((overlay / "default.target").readlink().name, startup["defaultTarget"])
        for path in overlay.glob("*.wants/*"):
            self.assertIn(path.name, startup["starts"])


class AccountsTest(RootCase):
    def test_accounts_and_passwords(self):
        policy = live_session.decode(POLICY)
        rows = [f"{one.name}:x:{one.uid}:{one.gid}::{one.home}:{one.shell}" for one in policy.identities]
        self.write("etc/passwd", "\n".join(rows) + "\n")
        self.write("etc/shadow", "root:*:::::::\nlive:!*:::::::\n")
        self.assertEqual(live_session.check_accounts(policy, self.root), [])
        self.write("etc/passwd", "\n".join([*rows, "guest:x:1001:1001::/home/guest:/bin/bash"]) + "\n")
        self.write("etc/shadow", "root:*:::::::\nlive::::::::\n")
        self.assertEqual([(problem.code, problem.subject) for problem in live_session.check_accounts(policy, self.root)],
                         [("account-mismatch", "guest"), ("usable-password", "live")])

    def test_the_home_on_disk(self):
        policy = live_session.decode(POLICY)
        live = replace(policy.live_user, uid=os.getuid(), gid=os.getgid())
        policy = replace(policy, identities=(live,), home={**policy.home, "files": {}})
        self.write("home/live/.profile").chmod(0o644)
        (self.root / "home/live").chmod(0o750)
        found = live_session.check_home(policy, live_session.home_inventory(self.root / "home/live"))
        self.assertEqual([(problem.code, problem.subject) for problem in found], [("unapproved-home-file", ".profile")])


class RootFilesTest(RootCase):
    GENERATED = {"etc/cache": {"by": "a hook", "why": "a cache"}}
    RECORD = "#mtree\n./usr time=5.0 type=dir\n./usr/bin time=5.0 type=dir\n./usr/bin/tool time=5.0 type=file sha256digest=0\n"

    def setUp(self):
        super().setUp()
        self.overlay = self.root / "overlay"
        self.live = self.root / "root"
        self.replaced = {}
        for place in ("overlay", "root"):
            self.write(f"{place}/etc/own.conf")
            self.link(f"{place}/etc/off", "/dev/null")
        self.write("root/usr/bin/tool")
        self.write("root/etc/cache")
        self.write("root/var/lib/pacman/local/tool-1-1/desc")
        (self.live / "var/lib/pacman/local/tool-1-1/mtree").write_bytes(gzip.compress(
            ("/set uid=0 gid=0 mode=755\n" + self.RECORD).encode()))
        self.generated = {**self.GENERATED, "var/lib/pacman/local/*": {"by": "pacman", "why": "its records"}}

    def problems(self) -> list[tuple[str, str]]:
        rows = {name: row for name, row in inventory.take(self.live).items() if name != "."}
        rows["."] = {"type": "directory"}
        self.ledger, found = root_ledger.account(rows, native_root.contributions(root_files.records(self.live)),
                                                 inventory.take(self.overlay),
                                                 {"generated": self.generated, "replaced": self.replaced})
        return [(problem.code, problem.path) for problem in [*found, *root_files.check_overlay(self.live, self.overlay)]]

    def test_every_file_has_an_origin(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual(self.ledger["usr/bin/tool"], {"by": "packages", "names": ["tool"]})
        self.assertEqual(self.ledger["etc/cache"], {"by": "build", "producer": "a hook", "why": "a cache"})
        self.assertEqual(self.ledger["var/lib"], {"by": "holds", "path": "var/lib/pacman"})

    def test_the_profile_replaces_a_packaged_file_only_with_a_reason(self):
        self.write("root/var/lib/pacman/local/other-1-1/mtree").write_bytes(gzip.compress(
            b"/set uid=0 gid=0 mode=644\n./etc/own.conf time=5.0 type=file sha256digest=0\n"))
        self.assertEqual(self.problems(), [("implicit-replacement", "/etc/own.conf")])
        self.replaced = {"etc/own.conf": "ours says more"}
        self.assertEqual(self.problems(), [])
        self.replaced["etc/off"] = "nothing there to replace"
        self.assertEqual(self.problems(), [("unneeded-review", "/etc/off")])

    def test_an_empty_directory_needs_an_owner_too(self):
        (self.live / "var/scratch").mkdir()
        self.assertEqual(self.problems(), [("unknown-path", "/var/scratch")])

    def test_unknown_changed_missing_and_profile_files_are_named(self):
        self.write("root/etc/stray")
        self.write("root/etc/own.conf", "changed\n")
        (self.live / "etc/off").unlink()
        self.write("root/var/lib/ferox/profiles/gaming.toml")
        self.link("root/etc/systemd/system/multi-user.target.wants/ferox-profiled.service", "/x")
        self.assertEqual(self.problems(), [
            ("profile-state", "/etc/systemd/system/multi-user.target.wants/ferox-profiled.service"),
            ("profile-state", "/var/lib/ferox/profiles"), ("profile-state", "/var/lib/ferox/profiles/gaming.toml"),
            ("unknown-path", "/etc/stray"), ("unknown-path", "/etc/systemd"), ("unknown-path", "/etc/systemd/system"),
            ("unknown-path", "/etc/systemd/system/multi-user.target.wants"),
            ("unknown-path", "/var/lib/ferox"),
            ("missing-file", "/etc/off"), ("changed-file", "/etc/own.conf")])

    def test_a_packaged_file_must_be_as_its_package_made_it(self):
        def digest(text):
            return hashlib.sha256(text.encode()).hexdigest()

        owner = f"uid={os.getuid()} gid={os.getgid()}"
        (self.live / "usr/bin/tool").chmod(0o755)
        self.write("root/etc/a file", "packaged\n").chmod(0o644)
        for name in ("usr/bin/tool", "etc/a file", "etc/own.conf"):
            os.utime(self.live / name, (100, 100))
        (self.live / "var/lib/pacman/local/tool-1-1/mtree").write_bytes(gzip.compress("\n".join((
            "#mtree", f"/set type=file {owner} mode=644", f"./.PKGINFO time=5.0 size=1 sha256digest={digest('')}",
            f"./etc/a\\040file time=100.0 size=9 sha256digest={digest(chr(10).join(('packaged', '')))}",
            f"./etc/own.conf time=100.0 size=2 sha256digest={digest('older')}",
            f"./usr/bin/tool time=100.0 mode=4755 size=2 sha256digest={digest(chr(10).join(('x', '')))}")).encode()))

        def found(changed):
            return [(item.code, item.path, item.related) for item in root_files.check_packaged(
                inventory.take(self.live), native_root.contributions(root_files.records(self.live)),
                root_files.files(self.overlay), changed, {})]
        # The profile's own.conf takes the packaged one's place, and check_overlay compares it.
        self.assertEqual(found({}), [("package-delta", "/usr/bin/tool", ("mode",))])
        self.assertEqual(found({"usr/bin/*": {"may": ["mode"], "why": "a reason"}}), [])
        self.assertEqual(found({"usr/bin/tool": {"may": ["mode"], "why": "a reason"}, "etc/a*": {"may": ["time"], "why": "none"}}),
                         [("reviewed-but-unchanged", "/etc/a*", ("time",))])
        # A review of one property is none of another, and a file that is gone is a property of its own.
        self.assertEqual(found({"usr/bin/tool": {"may": ["digest"], "why": "a reason"}}),
                         [("package-delta", "/usr/bin/tool", ("mode",)), ("reviewed-but-unchanged", "/usr/bin/tool", ("digest",))])
        (self.live / "usr/bin/tool").unlink()
        self.assertEqual(found({"usr/bin/tool": {"may": ["mode"], "why": "a reason"}})[0], ("package-delta", "/usr/bin/tool", ("absent",)))
        self.assertEqual(found({"usr/bin/tool": {"may": ["absent"], "why": "a reason"}}), [])

    def test_packages_are_the_locked_ones(self):
        lock = decode_lock((ROOT / "image/inputs.lock.json").read_bytes())
        for package in lock.packages:
            if package.target == "image" and package.name != "nano":
                self.write(f"root/var/lib/pacman/local/{package.name}-{package.version}/desc")
        found = root_files.check_packages(self.live, lock)
        self.assertEqual([problem.subject for problem in found], ["nano", "tool"])

    def test_no_reviewed_pattern_covers_profile_state(self):
        for path in ("etc/ferox/profiles/a", "var/lib/ferox/profile.json", "usr/share/ferox/desktop/x"):
            self.assertRegex(path, f"^(?:{root_ledger.PROFILE_STATE.pattern})$")
        for path in ("var/lib/ferox/pacman-keyring-ready", "usr/share/ferox/os-release"):
            self.assertIsNone(root_ledger.PROFILE_STATE.fullmatch(path))


if __name__ == "__main__":
    unittest.main()
