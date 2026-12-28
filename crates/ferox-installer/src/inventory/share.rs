use std::collections::{BTreeMap, BTreeSet};

use ferox_core::{Digest, Document, Fact};
use serde::{Deserialize, Serialize};

use super::{
    graph::{Inventory, Mounted, Observation, Reason, Table},
    records::{Class, DeviceNumber},
};

/// How many digits of a digest stand for a value, if that is enough to tell all of them apart.
const SHORT: usize = 8;

/// What makes the tokens of one export unlike those of another. Whoever knows it can test a guess
/// of a serial number against a token, so it is random and is not part of the export.
pub struct Seed(Vec<u8>);

impl Seed {
    pub fn random() -> std::io::Result<Self> {
        let mut seed = vec![0; 32];
        rustix::rand::getrandom(&mut seed[..], rustix::rand::GetRandomFlags::empty())?;
        Ok(Self(seed))
    }

    /// A known seed gives the same tokens again.
    pub fn from_text(text: &str) -> Self {
        Self(text.as_bytes().to_vec())
    }

    /// The hexadecimal digits of the SHA-256 of the seed, a zero byte, and the value.
    fn digits(&self, value: &str) -> String {
        let digest = Digest::of([&self.0, &[0][..], value.as_bytes()].concat());
        digest.as_str().trim_start_matches("sha256:").to_owned()
    }
}

/// An inventory without the names of its owner's disks and directories.
///
/// Each serial number, ID, alias and mount point is a token. The same value has the same token
/// everywhere, so it still shows what belongs together.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Shared {
    pub complete: bool,
    pub selectable: Vec<DeviceNumber>,
    pub held: Vec<Reason>,
    pub devices: Vec<SharedDevice>,
    pub order: Vec<DeviceNumber>,
    pub indeterminate: Vec<DeviceNumber>,
    pub file_systems: Vec<SharedFileSystem>,
    pub mounts: Vec<SharedMount>,
}

impl Document for Shared {
    const KIND: &'static str = "ferox-disk-inventory-shared";
    const SCHEMA_VERSION: u32 = 1;
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct SharedDevice {
    pub number: DeviceNumber,
    pub name: String,
    pub class: Class,
    /// Without a value it is unknown.
    pub bytes: Option<u64>,
    pub rests_on: BTreeSet<DeviceNumber>,
    pub aliases: BTreeSet<String>,
    pub identity: BTreeMap<String, String>,
    pub table: Option<String>,
    pub reasons: BTreeSet<Reason>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct SharedFileSystem {
    pub kind: String,
    pub id: Option<String>,
    pub members: BTreeSet<DeviceNumber>,
    pub complete: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct SharedMount {
    pub id: u32,
    pub file_system: String,
    pub backing: Option<DeviceNumber>,
    pub root: String,
    pub target: String,
}

#[derive(Debug, PartialEq, Eq, thiserror::Error)]
#[error("two different values have the same token at every length")]
pub struct AmbiguousToken;

#[derive(Debug, thiserror::Error)]
pub enum ShareError {
    #[error(transparent)]
    Ambiguous(#[from] AmbiguousToken),
    #[error("a serial number or ID would still be in it, for example inside another name")]
    StillThere,
    #[error(transparent)]
    Json(#[from] serde_json::Error),
}

/// Gives each value the first digits of its long name, all with the same length: as many as it
/// takes that no two are equal.
fn shorten(
    values: BTreeSet<&str>,
    long_name: impl Fn(&str) -> String,
) -> Result<BTreeMap<&str, String>, AmbiguousToken> {
    let names: BTreeMap<_, _> = values
        .into_iter()
        .map(|value| (value, long_name(value)))
        .collect();
    let longest = names.values().map(String::len).max().unwrap_or(SHORT);
    (SHORT..=longest.max(SHORT))
        .map(|length| {
            let short = |name: &String| name.chars().take(length).collect::<String>();
            names
                .iter()
                .map(|(&value, name)| (value, short(name)))
                .collect::<BTreeMap<_, _>>()
        })
        .find(|tokens| tokens.values().collect::<BTreeSet<_>>().len() == tokens.len())
        .ok_or(AmbiguousToken)
}

impl Inventory {
    pub fn share(&self, seed: &Seed) -> Result<Shared, ShareError> {
        let aliases = |paths: &BTreeSet<String>, name: &str| -> Vec<String> {
            let own = format!("/dev/{name}");
            paths.iter().filter(|&path| *path != own).cloned().collect()
        };
        let mut secret: BTreeSet<&str> = BTreeSet::new();
        for device in &self.devices {
            secret.extend(device.identity.values().map(String::as_str));
            secret.extend(device.paths.iter().map(String::as_str));
        }
        secret.extend(self.file_systems.iter().filter_map(|one| one.id.as_deref()));
        for mounted in &self.mounts {
            secret.extend([&*mounted.mount.root, &*mounted.mount.target]);
        }
        let tokens = shorten(secret, |value| seed.digits(value))?;
        let token = |value: &str| match value {
            "/" => "/".to_owned(),
            value => tokens[value].clone(),
        };

        let shared = Shared {
            complete: matches!(self.observation, Observation::Complete { .. }),
            selectable: self.selectable.clone(),
            held: self.held.clone(),
            devices: self
                .devices
                .iter()
                .map(|device| SharedDevice {
                    number: device.number,
                    name: device.name.clone(),
                    class: device.class,
                    bytes: device.capacity.known().map(|capacity| capacity.bytes),
                    rests_on: device.rests_on.clone(),
                    aliases: aliases(&device.paths, &device.name)
                        .iter()
                        .map(|path| token(path))
                        .collect(),
                    identity: device
                        .identity
                        .iter()
                        .map(|(kind, value)| (kind.clone(), token(value)))
                        .collect(),
                    table: device.table.as_ref().map(state_of),
                    reasons: device.reasons.clone(),
                })
                .collect(),
            order: self.order.clone(),
            indeterminate: self.indeterminate.clone(),
            file_systems: self
                .file_systems
                .iter()
                .map(|one| SharedFileSystem {
                    kind: one.kind.clone(),
                    id: one.id.as_deref().map(token),
                    members: one.members.clone(),
                    complete: one.complete,
                })
                .collect(),
            mounts: self
                .mounts
                .iter()
                .map(|Mounted { mount, backing }| SharedMount {
                    id: mount.id,
                    file_system: mount.file_system.clone(),
                    backing: backing.known().copied(),
                    root: token(&mount.root),
                    target: token(&mount.target),
                })
                .collect(),
        };
        // The fields above are chosen one by one. This finds a value that got into another one,
        // such as a serial number in the name of a mapped device.
        let text = serde_json::to_string(&shared)?;
        let is_there = |value: &String| value.len() >= 6 && text.contains(value.as_str());
        let mut devices = self.devices.iter();
        if devices.any(|device| device.identity.values().any(is_there)) {
            return Err(ShareError::StillThere);
        }
        Ok(shared)
    }
}

fn state_of(table: &Fact<Table>) -> String {
    match table {
        Fact::Known {
            value: Table::NoGpt { .. },
        } => "noGpt",
        Fact::Known {
            value: Table::Agreed { .. },
        } => "agreed",
        Fact::Known {
            value: Table::Conflict { .. },
        } => "conflict",
        Fact::Unavailable { .. } => "unavailable",
        Fact::Unknown { .. } => "unknown",
    }
    .to_owned()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_token_grows_until_all_differ_and_is_refused_if_none_does() {
        let same_start = |value: &str| format!("0123456789{value}");
        let tokens = shorten(["a", "b"].into(), same_start).unwrap();
        assert_eq!(tokens["a"], "0123456789a");
        assert_eq!(tokens["b"], "0123456789b");
        let short = shorten(["a", "b"].into(), |value| value.repeat(64)).unwrap();
        assert_eq!(short["a"], "aaaaaaaa");
        assert_eq!(
            shorten(["a", "b"].into(), |_| "0123456789".to_owned()),
            Err(AmbiguousToken)
        );
        assert!(shorten([].into(), same_start).unwrap().is_empty());
    }
}
