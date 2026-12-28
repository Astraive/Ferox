use std::{
    fs,
    io::{self, ErrorKind},
    path::Path,
};

use rustix::fs::statvfs;

use super::{Fact, Firmware, Image, ImageBuild, ImageOrigin, Kernel, Storage};

/// What `ferox-install` writes on a system that it installed.
const INSTALLATION: &str = "/var/lib/ferox/installation";
const EFI_VARIABLES: &str = "/sys/firmware/efi/efivars";
/// The name in the UEFI specification, with the ID of its owner.
const SECURE_BOOT: &str = "SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c";

pub fn kernel(root: &Path) -> Fact<Kernel> {
    let line = |path| {
        let text = read(root, path).map_err(|problem| problem.to_string())?;
        match text.trim_end() {
            "" => Err(format!("{path} is empty")),
            line => Ok(line.to_owned()),
        }
    };
    match (
        line("/proc/sys/kernel/osrelease"),
        line("/proc/sys/kernel/arch"),
    ) {
        (Ok(release), Ok(architecture)) => Fact::Known {
            value: Kernel {
                release,
                architecture,
            },
        },
        (Err(problem), _) | (_, Err(problem)) => Fact::unknown(problem),
    }
}

pub fn image(root: &Path) -> Fact<Image> {
    let release = match read(root, "/etc/os-release") {
        Err(problem) if problem.is_absent() => read(root, "/usr/lib/os-release"),
        found => found,
    };
    let release = match release {
        Ok(release) => release,
        Err(problem) => return Fact::unknown(problem.to_string()),
    };
    let field = |name| {
        let value = setting(&release, name)?.trim_matches(['"', '\'']);
        (!value.is_empty()).then(|| value.to_owned())
    };
    match field("ID").as_deref() {
        Some("ferox") => Fact::Known {
            value: Image {
                name: field("PRETTY_NAME").unwrap_or_else(|| "Ferox".to_owned()),
                version: field("VERSION_ID").map_or_else(
                    || Fact::unknown("os-release has no VERSION_ID"),
                    |value| Fact::Known { value },
                ),
                build: image_build(root),
            },
        },
        Some(other) => Fact::unavailable(format!("this system is `{other}`, not Ferox")),
        None => Fact::unknown("os-release has no ID"),
    }
}

fn image_build(root: &Path) -> Fact<ImageBuild> {
    let (origin, identity) = match read(root, INSTALLATION) {
        Ok(record) => (
            ImageOrigin::Installed,
            setting(&record, "image.source").map(str::to_owned),
        ),
        Err(problem) if problem.is_absent() => match read(root, "/proc/cmdline") {
            // The last one counts, as for the initramfs.
            Ok(options) => (
                ImageOrigin::Live,
                options
                    .split_whitespace()
                    .filter_map(|option| option.strip_prefix("ferox.image="))
                    .next_back()
                    .map(str::to_owned),
            ),
            Err(problem) => return Fact::unknown(problem.to_string()),
        },
        Err(problem) => return Fact::unknown(problem.to_string()),
    };
    match identity {
        Some(identity) if is_digest(&identity) => Fact::Known {
            value: ImageBuild { origin, identity },
        },
        _ => Fact::unknown("neither the installation nor the boot entry names an image"),
    }
}

pub fn firmware(root: &Path) -> Fact<Firmware> {
    let exists = |path: &str| below(root, path).try_exists().unwrap_or(false);
    if exists("/sys/firmware/efi") {
        return Fact::Known {
            value: Firmware::Uefi {
                secure_boot: secure_boot(root),
            },
        };
    }
    // Only a kernel on a PC has this memory map. Without it, a missing EFI directory proves
    // nothing: containers hide the whole of `/sys/firmware`.
    if exists("/sys/firmware/memmap") {
        return Fact::Known {
            value: Firmware::Bios,
        };
    }
    Fact::unknown("/sys/firmware does not say how this system was started")
}

fn secure_boot(root: &Path) -> Fact<bool> {
    let variables = below(root, EFI_VARIABLES);
    // Four bytes of attributes, then the value.
    match fs::read(variables.join(SECURE_BOOT)).as_deref() {
        Ok([_, _, _, _, value @ (0 | 1)]) => Fact::Known { value: *value == 1 },
        Ok(_) => Fact::unknown("the firmware's variable SecureBoot has an unexpected form"),
        Err(error) if error.kind() == ErrorKind::NotFound => {
            // Some firmware is built without it. An empty directory only says that nothing is mounted.
            match fs::read_dir(variables).map(|mut others| others.next().is_some()) {
                Ok(true) => Fact::unavailable("this firmware does not have it"),
                _ => Fact::unknown("the firmware's variables are not there to read"),
            }
        }
        Err(error) => Fact::unknown(format!("the firmware's variable SecureBoot: {error}")),
    }
}

pub fn storage(root: &Path) -> Fact<Storage> {
    let mounts = match read(root, "/proc/self/mountinfo") {
        Ok(mounts) => mounts,
        Err(problem) => return Fact::unknown(problem.to_string()),
    };
    // The last one covers those before it.
    let Some(mount) = mounts.lines().filter_map(RootMount::parse).next_back() else {
        return Fact::unknown("the kernel's list of mounts has no `/`");
    };
    match statvfs(root) {
        Ok(space) => Fact::Known {
            value: Storage {
                file_system: mount.file_system.to_owned(),
                source: mount.source.to_owned(),
                subtree: mount.subtree.to_owned(),
                read_only: mount.read_only,
                size_bytes: space.f_blocks.saturating_mul(space.f_frsize),
                available_bytes: space.f_bavail.saturating_mul(space.f_frsize),
            },
        },
        Err(error) => Fact::unknown(format!("the space of `/`: {error}")),
    }
}

struct RootMount<'l> {
    file_system: &'l str,
    source: &'l str,
    subtree: &'l str,
    read_only: bool,
}

impl<'l> RootMount<'l> {
    /// One line of mountinfo, if it is about `/`. See proc_pid_mountinfo(5).
    fn parse(line: &'l str) -> Option<Self> {
        let (mount, device) = line.split_once(" - ")?;
        let [_, _, _, subtree, "/", options, ..] = mount.split(' ').collect::<Vec<_>>()[..] else {
            return None;
        };
        let [file_system, source, device_options] = device.split(' ').collect::<Vec<_>>()[..]
        else {
            return None;
        };
        Some(Self {
            file_system,
            source,
            subtree,
            read_only: [options, device_options]
                .iter()
                .any(|options| options.split(',').any(|option| option == "ro")),
        })
    }
}

#[derive(Debug, thiserror::Error)]
#[error("{path}: {error}")]
struct Unreadable {
    path: &'static str,
    error: io::Error,
}

impl Unreadable {
    fn is_absent(&self) -> bool {
        self.error.kind() == ErrorKind::NotFound
    }
}

fn read(root: &Path, path: &'static str) -> Result<String, Unreadable> {
    fs::read_to_string(below(root, path)).map_err(|error| Unreadable { path, error })
}

fn below(root: &Path, path: &str) -> std::path::PathBuf {
    root.join(path.trim_start_matches('/'))
}

/// The value of `name` in a text of `name=value` lines.
fn setting<'t>(text: &'t str, name: &str) -> Option<&'t str> {
    text.lines()
        .find_map(|line| line.strip_prefix(name)?.strip_prefix('='))
}

fn is_digest(text: &str) -> bool {
    text.len() == 64 && text.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'))
}
