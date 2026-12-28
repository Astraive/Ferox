//! Looks at made-up systems. The answers about real ones are compared in
//! `crates/ferox-cli/tests/guest/`.

use std::{
    collections::BTreeMap,
    ffi::OsString,
    fs,
    path::Path,
    process::Command,
    time::{Duration, Instant},
};

use ferox_core::{Fact, Firmware, ImageOrigin, Status, from_json, to_json};
use tempfile::TempDir;

const IDENTITY: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
const SECURE_BOOT: &str =
    "sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c";

struct System(TempDir);

impl System {
    /// An installed Ferox on a UEFI computer, without the optional parts.
    fn installed() -> Self {
        let system = Self(tempfile::tempdir().unwrap());
        system.write("proc/sys/kernel/osrelease", "6.18.1-arch1-1\n");
        system.write("proc/sys/kernel/arch", "x86_64\n");
        system.write(
            "etc/os-release",
            "NAME=\"Ferox\"\nPRETTY_NAME=\"Ferox Linux (prototype)\"\nID=ferox\nID_LIKE=arch\nVERSION_ID=0.1.0-alpha.1\n",
        );
        system.write(
            "var/lib/ferox/installation",
            &format!(
                "ferox-installation=1\nimage.version=0.1.0-alpha.1\nimage.source={IDENTITY}\n"
            ),
        );
        system.write(SECURE_BOOT, "\u{6}\0\0\0\0");
        system.write(
            "proc/self/mountinfo",
            "1 1 0:2 / / rw - rootfs rootfs rw\n\
             29 1 0:26 /@ / rw,relatime shared:1 - btrfs /dev/vda3 rw,subvolid=256\n\
             31 29 0:26 /@home /home rw,relatime shared:2 - btrfs /dev/vda3 rw\n",
        );
        fs::create_dir(system.0.path().join("bin")).unwrap();
        system
    }

    fn write(&self, path: &str, text: &str) {
        let path = self.0.path().join(path);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }

    fn remove(&self, path: &str) {
        fs::remove_file(self.0.path().join(path)).unwrap();
    }

    fn program(&self, name: &str, script: &str) {
        // Another program writes the file: while this process has it open to write, a child of
        // another test can have it too, and then the kernel does not start it ("text file busy").
        self.write("script", &format!("#!/bin/sh\n{script}\n"));
        fs::create_dir_all(self.0.path().join("bin")).unwrap();
        let installed = Command::new("install")
            .arg(self.0.path().join("script"))
            .arg(self.0.path().join("bin").join(name))
            .status();
        assert!(installed.unwrap().success());
    }

    fn status(&self) -> Status {
        let search_path = OsString::from(self.0.path().join("bin"));
        Status::read_from(self.0.path(), &search_path, Duration::from_millis(500))
    }

    fn files(&self) -> BTreeMap<String, Vec<u8>> {
        fn walk(directory: &Path, found: &mut BTreeMap<String, Vec<u8>>) {
            for entry in fs::read_dir(directory).unwrap() {
                let path = entry.unwrap().path();
                if path.is_dir() {
                    found.insert(path.display().to_string(), Vec::new());
                    walk(&path, found);
                } else {
                    found.insert(path.display().to_string(), fs::read(&path).unwrap());
                }
            }
        }
        let mut found = BTreeMap::new();
        walk(self.0.path(), &mut found);
        found
    }
}

fn reason<T: std::fmt::Debug>(fact: &Fact<T>) -> &str {
    match fact {
        Fact::Unavailable { reason } | Fact::Unknown { reason } => reason.as_str(),
        Fact::Known { value } => panic!("known: {value:?}"),
    }
}

#[test]
fn an_installed_system_is_described_and_left_as_it_was() {
    let system = System::installed();
    let before = system.files();
    let status = system.status();

    let kernel = status.kernel.known().unwrap();
    assert_eq!(
        (kernel.release.as_str(), kernel.architecture.as_str()),
        ("6.18.1-arch1-1", "x86_64")
    );
    let image = status.image.known().unwrap();
    assert_eq!(
        (image.name.as_str(), image.version.known().unwrap().as_str()),
        ("Ferox Linux (prototype)", "0.1.0-alpha.1")
    );
    let build = image.build.known().unwrap();
    assert_eq!(
        (build.origin, build.identity.as_str()),
        (ImageOrigin::Installed, IDENTITY)
    );
    assert_eq!(
        status.firmware.known().unwrap(),
        &Firmware::Uefi {
            secure_boot: Fact::Known { value: false }
        }
    );
    let storage = status.storage.known().unwrap();
    assert_eq!(
        (
            storage.file_system.as_str(),
            storage.source.as_str(),
            storage.subtree.as_str(),
            storage.read_only
        ),
        ("btrfs", "/dev/vda3", "/@", false)
    );
    assert!(storage.size_bytes >= storage.available_bytes && storage.size_bytes > 0);
    for component in &status.components {
        assert!(matches!(component.version, Fact::Unavailable { .. }));
    }
    assert_eq!(system.files(), before);
}

#[test]
fn a_live_system_is_named_by_its_boot_entry() {
    let system = System::installed();
    system.remove("var/lib/ferox/installation");
    system.write(
        "proc/cmdline",
        &format!("quiet ferox.image=old ferox.image={IDENTITY} copytoram=n\n"),
    );
    system.write(
        "proc/self/mountinfo",
        "29 1 0:26 / / ro,relatime - overlay airootfs rw\n",
    );
    let status = system.status();
    let build = status.image.known().unwrap().build.known().unwrap();
    assert_eq!(
        (build.origin, build.identity.as_str()),
        (ImageOrigin::Live, IDENTITY)
    );
    assert!(status.storage.known().unwrap().read_only);

    system.write("proc/cmdline", "quiet ferox.image=../../etc\n");
    let status = system.status();
    assert!(matches!(
        status.image.known().unwrap().build,
        Fact::Unknown { .. }
    ));
}

#[test]
fn another_system_is_not_taken_for_ferox() {
    let system = System::installed();
    system.write("etc/os-release", "ID=arch\nPRETTY_NAME=\"Arch Linux\"\n");
    let status = system.status();
    assert!(matches!(status.image, Fact::Unavailable { .. }));
    assert_eq!(reason(&status.image), "this system is `arch`, not Ferox");
}

#[test]
fn what_cannot_be_read_is_unknown_and_the_rest_is_still_told() {
    let system = System::installed();
    system.remove("proc/sys/kernel/arch");
    system.remove("proc/self/mountinfo");
    system.remove(SECURE_BOOT);
    let status = system.status();
    assert!(reason(&status.kernel).starts_with("/proc/sys/kernel/arch: "));
    assert!(reason(&status.storage).starts_with("/proc/self/mountinfo: "));
    let Some(Firmware::Uefi { secure_boot }) = status.firmware.known() else {
        panic!("{:?}", status.firmware);
    };
    assert!(matches!(secure_boot, Fact::Unknown { .. }));
    system.write("sys/firmware/efi/efivars/BootCurrent-1", "");
    let status = system.status();
    let Some(Firmware::Uefi { secure_boot }) = status.firmware.known() else {
        panic!("{:?}", status.firmware);
    };
    assert!(matches!(secure_boot, Fact::Unavailable { .. }));
    assert!(status.image.known().is_some());

    fs::remove_dir_all(system.0.path().join("sys/firmware/efi")).unwrap();
    // As in a container, which hides the firmware: no EFI directory, and yet no proof of a BIOS.
    assert!(matches!(system.status().firmware, Fact::Unknown { .. }));
    system.write("sys/firmware/memmap/0/type", "System RAM\n");
    assert_eq!(system.status().firmware.known(), Some(&Firmware::Bios));
}

#[test]
fn an_optional_part_answers_fails_or_is_left_alone() {
    let system = System::installed();
    system.program("scud", "echo 'scud 0.3.0'; echo 'more'");
    // It ignores the first signal and has a child that keeps its output open.
    system.program("glint", "trap '' TERM; sleep 30 & sleep 30");
    let start = Instant::now();
    let status = system.status();
    assert!(start.elapsed() < Duration::from_secs(5));
    let [scud, glint] = &status.components[..] else {
        panic!("{:?}", status.components);
    };
    assert_eq!(scud.version.known().unwrap().as_str(), "scud 0.3.0");
    assert!(reason(&glint.version).ends_with("glint did not answer within 0.5 seconds"));
    assert!(status.kernel.known().is_some());

    system.program("scud", "echo 'no config, token=abc' >&2; exit 3");
    system.program("glint", "yes glint");
    let status = system.status();
    assert!(
        reason(&status.components[0].version)
            .ends_with("scud ended with exit status: 3: no config, token=[hidden]")
    );
    assert!(matches!(status.components[1].version, Fact::Unknown { .. }));
}

#[test]
fn an_empty_answer_is_unknown_and_never_a_value() {
    let system = System::installed();
    for release in ["ID=ferox\n", "ID=ferox\nVERSION_ID=\"\"\n"] {
        system.write("etc/os-release", release);
        let status = system.status();
        let image = status.image.known().unwrap();
        assert_eq!(reason(&image.version), "os-release has no VERSION_ID");
        assert_eq!(image.name, "Ferox");
    }
    system.write("etc/os-release", "ID=\n");
    assert!(matches!(system.status().image, Fact::Unknown { .. }));
    system.write("proc/sys/kernel/osrelease", "\n");
    assert_eq!(
        reason(&system.status().kernel),
        "/proc/sys/kernel/osrelease is empty"
    );

    for script in ["exit 0", "echo", "printf ' \\t\\033\\n0.3.0\\n'"] {
        system.program("scud", script);
        let status = system.status();
        assert!(
            reason(&status.components[0].version)
                .ends_with("scud ended without naming its version"),
            "{script}: {status:?}"
        );
    }
    system.program("scud", "exit 3");
    assert!(
        reason(&system.status().components[0].version).ends_with("scud ended with exit status: 3")
    );
}

#[test]
fn what_an_optional_part_leaves_behind_is_stopped() {
    let system = System::installed();
    let child = system.0.path().join("child");
    let is_running = || {
        let id = fs::read_to_string(&child).unwrap();
        // The field after the name is the state. A zombie waits only for its new parent, and is
        // seen as dead (X) for a moment when that one takes it.
        fs::read_to_string(format!("/proc/{}/stat", id.trim()))
            .is_ok_and(|stat| ![") Z ", ") X "].iter().any(|state| stat.contains(state)))
    };
    let behind = format!("sleep 30 & echo $! > {}", child.display());

    // One that answered, one that said nothing, and one that failed.
    for (end, answer) in [
        ("echo 'scud 0.3.0'", Ok("scud 0.3.0")),
        ("exit 0", Err("scud ended without naming its version")),
        ("exit 3", Err("scud ended with exit status: 3")),
    ] {
        system.program("scud", &format!("{behind}\n{end}"));
        let version = &system.status().components[0].version;
        match answer {
            Ok(line) => assert_eq!(version.known().unwrap().as_str(), line),
            Err(problem) => assert!(reason(version).ends_with(problem), "{version:?}"),
        }
        let start = Instant::now();
        while is_running() && start.elapsed() < Duration::from_secs(5) {
            std::thread::sleep(Duration::from_millis(10));
        }
        assert!(!is_running(), "{end}");
    }

    // One that left the group cannot be stopped with it. The answer does not wait for it.
    // The program ends only when the other one has left, or both would be stopped.
    let left = system.0.path().join("left").display().to_string();
    let leave = format!("setsid sh -c 'echo >{left}; exec sleep 2' &");
    let wait = format!("until [ -e {left} ]; do sleep 0.01; done");
    system.program("scud", &format!("printf 0.3\n{leave}\n{wait}\nexit 0"));
    let version = &system.status().components[0].version;
    assert!(
        reason(version).ends_with("scud ended, and its output did not"),
        "{version:?}"
    );
}

#[test]
fn a_status_reads_back_from_its_json() {
    let status = System::installed().status();
    let json = to_json(&status).unwrap();
    assert_eq!(json["kind"], "ferox-status");
    assert_eq!(json["firmware"]["value"]["secureBoot"]["value"], false);
    assert_eq!(
        json["image"]["value"]["build"]["value"]["origin"],
        "installed"
    );
    assert_eq!(
        from_json::<Status>(json.to_string().as_bytes()).unwrap(),
        status
    );
}
