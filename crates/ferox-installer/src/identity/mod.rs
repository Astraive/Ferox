//! Which disk is which, when names change.

mod choices;
mod review;

use std::{collections::BTreeMap, str::FromStr};

pub use choices::{Choice, Choices, DEFAULT_WIDTH};
use ferox_core::Fact;
pub use review::{
    Alias, Answer, Binding, Change, Cleared, NotChosen, Resolution, Reviewed, Scope, ScopeReason,
};

use crate::inventory::{Class, Device, DeviceNumber, Inventory};

/// The kinds of identity that the maker of a disk gave it, and that stay when its content changes.
/// The others are written on the disk, and a copy of the disk has them too.
const OF_THE_DISK: [&str; 2] = ["serial", "wwid"];

/// What a person or a program names a device by.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Key {
    /// A name in `/dev`, which can lead to another device tomorrow.
    Path(String),
    /// A value with its kind, such as `serial:S4EVNF0M`.
    Identity { kind: String, value: String },
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error(
    "`{0}` does not say what kind of identity it is: write a path in /dev, or one of wwid:, serial:, partitionTable:, partition:, fileSystem: and fileSystemMember: before it"
)]
pub struct IncompleteKey(String);

impl FromStr for Key {
    type Err = IncompleteKey;

    fn from_str(text: &str) -> Result<Self, Self::Err> {
        const KINDS: [&str; 6] = [
            "wwid",
            "serial",
            "partitionTable",
            "partition",
            "fileSystem",
            "fileSystemMember",
        ];
        match text.split_once(':') {
            _ if text.starts_with("/dev/") => Ok(Self::Path(text.to_owned())),
            Some((kind, value)) if KINDS.contains(&kind) && !value.is_empty() => {
                Ok(Self::Identity {
                    kind: kind.to_owned(),
                    value: value.to_owned(),
                })
            }
            _ => Err(IncompleteKey(text.to_owned())),
        }
    }
}

impl Inventory {
    fn device(&self, number: DeviceNumber) -> Option<&Device> {
        self.devices.iter().find(|device| device.number == number)
    }

    /// The disks as things that can be written: a disk with several ways is one, by the device
    /// that puts them together.
    fn disks(&self) -> impl Iterator<Item = &Device> {
        let is_way = |disk: &Device| {
            let mut above = self.devices.iter();
            above.any(|device| {
                device.class == Class::Multipath && device.rests_on.contains(&disk.number)
            })
        };
        self.devices.iter().filter(move |device| {
            device.class == Class::Multipath || device.class == Class::Disk && !is_way(device)
        })
    }

    /// The ways to a disk that has several, or the disk alone.
    fn ways<'i>(&'i self, disk: &'i Device) -> Vec<&'i Device> {
        if disk.class != Class::Multipath {
            return vec![disk];
        }
        let ways = disk.rests_on.iter();
        ways.filter_map(|&way| self.device(way)).collect()
    }

    /// What the maker gave to a disk, to show it. For one with several ways, what all of them say.
    fn ids(&self, disk: &Device) -> BTreeMap<String, String> {
        let mut ways = self.ways(disk).into_iter().map(own_ids);
        let mut ids = ways.next().unwrap_or_default();
        for way in ways {
            ids.retain(|kind, value| way.get(kind) == Some(value));
        }
        ids
    }

    /// What a disk is found by again. An NVMe disk has the serial number of its controller, which
    /// all disks behind it have. So without an ID of its own it has nothing that is only its own.
    fn keys(&self, disk: &Device) -> BTreeMap<String, String> {
        let mut ways = self.ways(disk).into_iter();
        if ways.any(|way| way.name.starts_with("nvme") && !own_ids(way).contains_key("wwid")) {
            return BTreeMap::new();
        }
        self.ids(disk)
    }

    /// The disk that a partition is on.
    fn disk_of<'i>(&'i self, device: &'i Device) -> Option<&'i Device> {
        match &device.partition {
            Some(place) => self.device(place.disk?),
            None => Some(device),
        }
    }
}

fn own_ids(device: &Device) -> BTreeMap<String, String> {
    let identity = device.identity.iter();
    identity
        .filter(|(kind, value)| {
            // Without a real ID, the kernel makes one from the controller's serial number and the
            // place of the disk behind it. Another disk can have that place.
            let is_a_place = *kind == "wwid" && value.starts_with("nvme.");
            OF_THE_DISK.contains(&kind.as_str()) && !is_a_place
        })
        .map(|(kind, value)| (kind.clone(), value.clone()))
        .collect()
}

fn is_known<T: PartialEq>(one: &Fact<T>, other: &Fact<T>) -> bool {
    one.known().is_some() && one.known() == other.known()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_value_without_its_kind_is_no_key() {
        assert!(matches!("/dev/disk/by-id/a:b".parse(), Ok(Key::Path(_))));
        let wwid = "wwid:naa.5:1".parse();
        assert!(matches!(wwid, Ok(Key::Identity { value, .. }) if value == "naa.5:1"));
        for text in ["", "S4EVNF0M", ":a", "serial:", "SERIAL:a", "sda", "id:a"] {
            assert!(text.parse::<Key>().is_err(), "{text:?}");
        }
    }
}
