use std::collections::{BTreeMap, BTreeSet};

use ferox_core::{Digest, Document, Fact};
use serde::{Deserialize, Serialize};

use super::{Key, is_known};
use crate::inventory::{Code, Device, DeviceNumber, Inventory, Observation};

/// The disk, or the partition on it, that a person looked at and chose. It is found again by what
/// it is, not by its name.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Reviewed {
    /// The observation that was on the screen.
    pub generation: Digest,
    pub boot: Fact<String>,
    pub disk_sequence: Fact<u64>,
    pub name: String,
    /// What the maker gave to this disk and no other. All of it has to be there again. Without any,
    /// only the kernel's number for the disk counts.
    pub keys: BTreeMap<String, String>,
    pub bytes: u64,
    pub scope: Scope,
    /// The ID of the partition, if it is not the whole disk. A copy of a disk has the same one, so
    /// it counts only together with the disk.
    pub partition: Option<String>,
}

impl Document for Reviewed {
    const KIND: &'static str = "ferox-reviewed-disk";
    const SCHEMA_VERSION: u32 = 1;
}

/// How long the disk can be recognized.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "state", rename_all = "camelCase", deny_unknown_fields)]
pub enum Scope {
    /// Also after another start of the system.
    Lasting,
    /// Only until the system stops, and only while the disk stays where it is.
    ThisStart { reasons: BTreeSet<ScopeReason> },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum ScopeReason {
    /// The serial number was typed by whoever made the machine, and another one can have it.
    VirtualMachine,
    /// Nobody can say whether this is a virtual machine.
    MachineUnknown,
    /// The disk has no ID of its own, such as an NVMe disk that only has the serial number of its
    /// controller.
    NoIdentity,
    /// Another medium can be in the same place later.
    Removable,
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum NotChosen {
    #[error("the disks changed during the look")]
    ObservationDiscarded,
    #[error("no device has this name or identity")]
    NotFound,
    #[error("several devices have this identity: {}", .0.join(", "))]
    Ambiguous(Vec<String>),
    #[error(
        "{name} looks like another disk but for its name; show the whole IDs first, or name it by one"
    )]
    DetailsRequired { name: String },
    #[error("{name} cannot be used: {}", .codes.iter().map(|code| code.meaning()).collect::<Vec<_>>().join("; "))]
    NotUsable { name: String, codes: BTreeSet<Code> },
}

/// What became of the reviewed disk, and where each of its names leads now.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Resolution {
    pub answer: Answer,
    pub aliases: Vec<Alias>,
}

impl Document for Resolution {
    const KIND: &'static str = "ferox-disk-resolution";
    const SCHEMA_VERSION: u32 = 1;
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Alias {
    pub path: String,
    pub device: DeviceNumber,
    /// Whether the device is the reviewed disk or partition.
    pub is_reviewed: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "state", rename_all = "camelCase", deny_unknown_fields)]
pub enum Answer {
    /// It is the disk of the review, and nothing at all changed since.
    Same { device: DeviceNumber },
    /// It is the same disk. A person has to look again, because something changed.
    ReviewAgain {
        device: DeviceNumber,
        changes: BTreeSet<Change>,
    },
    /// The choice is void.
    Cleared { reason: Cleared },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Change {
    /// Something about the disks, mounts or swap, on this disk or another one.
    Observation,
    Name,
    Size,
    /// It was away in between.
    Reconnected,
    Start,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Cleared {
    ObservationDiscarded,
    /// No disk has this identity.
    Gone,
    /// No disk has this identity, and another one has the name.
    NameOfAnother,
    /// A disk has a part of this identity, such as the serial number of the same controller, but
    /// not all of it.
    OtherIdentity,
    /// Several disks have this identity.
    Ambiguous,
    /// The disk could only be recognized until the system stopped.
    OtherStart,
    /// A medium was put in, perhaps the same one.
    InsertedAgain,
    PartitionGone,
}

/// The permission to look at a device as the reviewed one. It borrows the inventory that it was
/// checked against, so it cannot outlive it, and only [`Inventory::bind`] makes one.
///
/// ```compile_fail,E0506
/// # use ferox_installer::{Inventory, Reviewed};
/// fn refresh(mut inventory: Inventory, newer: Inventory, reviewed: &Reviewed) {
///     let binding = inventory.bind(reviewed).unwrap();
///     inventory = newer;
///     binding.device();
/// }
/// ```
#[derive(Debug)]
pub struct Binding<'i> {
    device: &'i Device,
    generation: &'i Digest,
}

impl<'i> Binding<'i> {
    pub fn device(&self) -> &'i Device {
        self.device
    }

    /// The observation that was reviewed, which is also the last one.
    pub fn generation(&self) -> &'i Digest {
        self.generation
    }
}

impl Inventory {
    /// Notes what a person chose. `details_shown` says that the whole IDs were on the screen.
    pub fn choose(
        &self,
        key: &Key,
        width: usize,
        details_shown: bool,
    ) -> Result<Reviewed, NotChosen> {
        let Observation::Complete { generation } = &self.observation else {
            return Err(NotChosen::ObservationDiscarded);
        };
        let found = self.named(key);
        let device = match found[..] {
            [device] => device,
            [] => return Err(NotChosen::NotFound),
            _ => {
                let names = found.iter().map(|device| self.with_disk(device));
                return Err(NotChosen::Ambiguous(names.collect()));
            }
        };
        let disk = self.disk_of(device).ok_or(NotChosen::NotFound)?;
        let name = format!("/dev/{}", device.name);
        if !self.selectable.contains(&disk.number) {
            let codes = disk.reasons.iter().chain(&self.held);
            let codes = codes.map(|reason| reason.code).collect();
            return Err(NotChosen::NotUsable { name, codes });
        }
        let choices = self.choices(width).choices;
        let mut choices = choices.iter().filter(|one| one.device == disk.number);
        let is_unclear = choices.any(|choice| choice.details_required);
        if is_unclear && !details_shown && matches!(key, Key::Path(_)) {
            return Err(NotChosen::DetailsRequired { name });
        }
        let keys = self.keys(disk);
        Ok(Reviewed {
            generation: generation.clone(),
            boot: self.boot.clone(),
            disk_sequence: disk.disk_sequence.clone(),
            name: device.name.clone(),
            scope: self.scope(disk, &keys),
            keys,
            bytes: disk.capacity.known().map_or(0, |size| size.bytes),
            partition: match device.partition {
                Some(_) => {
                    let id = device.identity.get("partition");
                    Some(id.ok_or(NotChosen::NotFound)?.clone())
                }
                None => None,
            },
        })
    }

    /// Every device that a key names. A disk with several ways is there once.
    fn named(&self, key: &Key) -> Vec<&Device> {
        match key {
            Key::Path(path) => {
                let devices = self.devices.iter();
                devices
                    .filter(|device| device.paths.contains(path))
                    .collect()
            }
            Key::Identity { kind, value } if super::OF_THE_DISK.contains(&kind.as_str()) => {
                let disks = self.disks();
                disks
                    .filter(|disk| self.ids(disk).get(kind) == Some(value))
                    .collect()
            }
            Key::Identity { kind, value } => {
                let devices = self.devices.iter();
                devices
                    .filter(|device| device.identity.get(kind) == Some(value))
                    .collect()
            }
        }
    }

    fn with_disk(&self, device: &Device) -> String {
        let serial = |disk: &Device| self.ids(disk).into_values().next().unwrap_or_default();
        match self.disk_of(device) {
            Some(disk) => format!("/dev/{} on disk {}", device.name, serial(disk)),
            None => format!("/dev/{}", device.name),
        }
    }

    fn scope(&self, disk: &Device, keys: &BTreeMap<String, String>) -> Scope {
        let reasons: BTreeSet<_> = [
            (
                self.virtual_machine.known() == Some(&true),
                ScopeReason::VirtualMachine,
            ),
            (
                self.virtual_machine.known().is_none(),
                ScopeReason::MachineUnknown,
            ),
            (keys.is_empty(), ScopeReason::NoIdentity),
            (
                disk.removable.known() != Some(&false),
                ScopeReason::Removable,
            ),
        ]
        .into_iter()
        .filter_map(|(holds, reason)| holds.then_some(reason))
        .collect();
        if reasons.is_empty() {
            Scope::Lasting
        } else {
            Scope::ThisStart { reasons }
        }
    }

    /// Looks for the reviewed disk in this newer observation.
    pub fn find(&self, reviewed: &Reviewed) -> Resolution {
        let answer = self
            .search(reviewed)
            .unwrap_or_else(|reason| Answer::Cleared { reason });
        let device = match answer {
            Answer::Same { device } | Answer::ReviewAgain { device, .. } => Some(device),
            Answer::Cleared { .. } => None,
        };
        let old_name = format!("/dev/{}", reviewed.name);
        let aliases = self.devices.iter().flat_map(|one| {
            let is_reviewed = Some(one.number) == device;
            let old_name = &old_name;
            one.paths
                .iter()
                .filter(move |path| is_reviewed || *path == old_name)
                .map(move |path| Alias {
                    path: path.clone(),
                    device: one.number,
                    is_reviewed,
                })
        });
        Resolution {
            aliases: aliases.collect(),
            answer,
        }
    }

    fn search(&self, reviewed: &Reviewed) -> Result<Answer, Cleared> {
        let Observation::Complete { generation } = &self.observation else {
            return Err(Cleared::ObservationDiscarded);
        };
        let is_same_start = is_known(&self.boot, &reviewed.boot);
        let stayed =
            |disk: &Device| is_same_start && is_known(&disk.disk_sequence, &reviewed.disk_sequence);
        let is_it = |disk: &&Device| {
            self.keys(disk) == reviewed.keys && (!reviewed.keys.is_empty() || stayed(disk))
        };
        let found: Vec<_> = self.disks().filter(is_it).collect();
        let disk = match found[..] {
            [disk] => disk,
            [] => return Err(self.why_not_found(reviewed)),
            _ => return Err(Cleared::Ambiguous),
        };
        if let Scope::ThisStart { reasons } = &reviewed.scope {
            if !is_same_start {
                return Err(Cleared::OtherStart);
            }
            if reasons.contains(&ScopeReason::Removable) && !stayed(disk) {
                return Err(Cleared::InsertedAgain);
            }
        }
        let device = match &reviewed.partition {
            None => disk,
            Some(id) => {
                let mut parts = self.devices.iter().filter(|part| {
                    let place = part.partition.as_ref();
                    place.and_then(|place| place.disk) == Some(disk.number)
                        && part.identity.get("partition") == Some(id)
                });
                match (parts.next(), parts.next()) {
                    (Some(part), None) => part,
                    (None, _) => return Err(Cleared::PartitionGone),
                    _ => return Err(Cleared::Ambiguous),
                }
            }
        };
        let size = disk.capacity.known().map(|size| size.bytes);
        let changes: BTreeSet<_> = [
            (*generation != reviewed.generation, Change::Observation),
            (device.name != reviewed.name, Change::Name),
            (size != Some(reviewed.bytes), Change::Size),
            (is_same_start && !stayed(disk), Change::Reconnected),
            (!is_same_start, Change::Start),
        ]
        .into_iter()
        .filter_map(|(holds, change)| holds.then_some(change))
        .collect();
        let device = device.number;
        Ok(if changes.is_empty() {
            Answer::Same { device }
        } else {
            Answer::ReviewAgain { device, changes }
        })
    }

    fn why_not_found(&self, reviewed: &Reviewed) -> Cleared {
        let shares = |disk: &Device| {
            let ids = self.ids(disk);
            let mut shared = reviewed.keys.iter();
            shared.any(|(kind, value)| ids.get(kind) == Some(value))
        };
        if self.disks().any(shares) {
            Cleared::OtherIdentity
        } else if self.devices.iter().any(|one| one.name == reviewed.name) {
            Cleared::NameOfAnother
        } else {
            Cleared::Gone
        }
    }

    /// The last check before a writer may have the device: it is the reviewed one, nothing changed
    /// since the review, and it can still be written.
    pub fn bind(&self, reviewed: &Reviewed) -> Result<Binding<'_>, Answer> {
        let answer = self.find(reviewed).answer;
        let (Answer::Same { device }, Observation::Complete { generation }) =
            (&answer, &self.observation)
        else {
            return Err(answer);
        };
        let device = self.device(*device);
        let is_usable = |device: &&Device| {
            let disk = self.disk_of(device);
            disk.is_some_and(|disk| self.selectable.contains(&disk.number))
        };
        match device.filter(is_usable) {
            Some(device) => Ok(Binding { device, generation }),
            None => Err(answer),
        }
    }
}
