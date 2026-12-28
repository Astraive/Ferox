mod component;
mod host;

use std::{
    env,
    ffi::OsString,
    path::{Path, PathBuf},
    thread,
    time::Duration,
};

use serde::{Deserialize, Serialize};

use crate::{Document, Redacted};

/// The parts that Ferox works without, each by its command.
pub const OPTIONAL_COMPONENTS: [&str; 2] = ["scud", "glint"];

/// How long an optional part may take to name its version. `ferox-status` waits as long.
const ANSWER_TIME: Duration = Duration::from_secs(5);

/// What a look at the system found out about one thing. An empty text is never a value: it is
/// `Unknown`, with the reason.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "state", rename_all = "camelCase")]
pub enum Fact<T> {
    Known {
        value: T,
    },
    /// It is certain that this system does not have it.
    Unavailable {
        reason: Redacted,
    },
    /// Nobody can say. Never take this for "no".
    Unknown {
        reason: Redacted,
    },
}

impl<T> Fact<T> {
    pub fn known(&self) -> Option<&T> {
        match self {
            Self::Known { value } => Some(value),
            Self::Unavailable { .. } | Self::Unknown { .. } => None,
        }
    }

    pub fn unavailable(reason: impl Into<Redacted>) -> Self {
        Self::Unavailable {
            reason: reason.into(),
        }
    }

    pub fn unknown(reason: impl Into<Redacted>) -> Self {
        Self::Unknown {
            reason: reason.into(),
        }
    }
}

/// What a system is made of, at one moment.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Status {
    pub kernel: Fact<Kernel>,
    pub image: Fact<Image>,
    pub firmware: Fact<Firmware>,
    /// The file system that `/` is on.
    pub storage: Fact<Storage>,
    pub components: Vec<Component>,
}

impl Document for Status {
    const KIND: &'static str = "ferox-status";
    const SCHEMA_VERSION: u32 = 1;
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Kernel {
    pub release: String,
    pub architecture: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Image {
    pub name: String,
    pub version: Fact<String>,
    /// Which build this system runs or was installed from. Packages can have changed since.
    pub build: Fact<ImageBuild>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ImageBuild {
    pub origin: ImageOrigin,
    /// The digest of everything that went into the build, as 64 hexadecimal digits.
    pub identity: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum ImageOrigin {
    /// Started from the medium. Changes are gone after the next start.
    Live,
    Installed,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(
    tag = "interface",
    rename_all = "camelCase",
    rename_all_fields = "camelCase"
)]
pub enum Firmware {
    Bios,
    Uefi { secure_boot: Fact<bool> },
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Storage {
    pub file_system: String,
    /// The mounted device, or what the kernel calls the source of a file system without one.
    pub source: String,
    /// The part of the file system that is mounted, such as `/@` for a Btrfs subvolume.
    pub subtree: String,
    pub read_only: bool,
    pub size_bytes: u64,
    pub available_bytes: u64,
}

/// An optional part of Ferox.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Component {
    pub name: String,
    /// The first line that the part prints for `--version`.
    pub version: Fact<Redacted>,
}

impl Status {
    /// Looks at the running system. It writes nothing, starts no service, uses no network and
    /// needs no privilege. A part that does not answer is unknown and does not hold up the rest
    /// for longer than five seconds.
    pub fn read() -> Self {
        let search_path = env::var_os("PATH").unwrap_or_default();
        Self::read_from(Path::new("/"), &search_path, ANSWER_TIME)
    }

    /// The same for a system below another directory, with its own search path for programs.
    pub fn read_from(root: &Path, search_path: &OsString, answer_time: Duration) -> Self {
        let directories: Vec<PathBuf> = env::split_paths(search_path)
            .filter(|directory| directory.is_absolute())
            .collect();
        let components = thread::scope(|scope| {
            let asked = OPTIONAL_COMPONENTS
                .map(|name| scope.spawn(|| component::version(name, &directories, answer_time)));
            OPTIONAL_COMPONENTS
                .into_iter()
                .zip(asked)
                .map(|(name, answer)| Component {
                    name: name.to_owned(),
                    version: answer
                        .join()
                        .unwrap_or_else(|_| Fact::unknown("the look at it failed")),
                })
                .collect()
        });
        Self {
            kernel: host::kernel(root),
            image: host::image(root),
            firmware: host::firmware(root),
            storage: host::storage(root),
            components,
        }
    }
}
