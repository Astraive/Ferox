use std::{
    collections::{BTreeMap, BTreeSet},
    fmt,
    str::FromStr,
};

use ferox_core::{Document, Fact};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::gpt::Copies;

/// The kernel's number of a block device, written as `major:minor`. A name such as `vda` can pass
/// to another disk, so devices are joined by this number and never by their names.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(try_from = "String", into = "String")]
pub struct DeviceNumber {
    pub major: u32,
    pub minor: u32,
}

impl fmt::Display for DeviceNumber {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}:{}", self.major, self.minor)
    }
}

impl FromStr for DeviceNumber {
    type Err = String;

    fn from_str(text: &str) -> Result<Self, Self::Err> {
        text.split_once(':')
            .and_then(|(major, minor)| {
                Some(Self {
                    major: major.parse().ok()?,
                    minor: minor.parse().ok()?,
                })
            })
            .ok_or_else(|| format!("`{text}` is no device number"))
    }
}

impl TryFrom<String> for DeviceNumber {
    type Error = String;

    fn try_from(text: String) -> Result<Self, Self::Error> {
        text.parse()
    }
}

impl From<DeviceNumber> for String {
    fn from(number: DeviceNumber) -> Self {
        number.to_string()
    }
}

/// What the kernel and udev said about the block devices, before anything is concluded from it.
///
/// It holds serial numbers and mount points. [`super::Shared`] is the form to give away.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Records {
    /// The kernel's ID of this start of the system.
    pub boot: Fact<String>,
    /// Whether the processor says that a hypervisor is below the system. A virtual disk has the
    /// serial number that somebody typed.
    pub virtual_machine: Fact<bool>,
    /// All devices before the mounts were read, and all of them again after that.
    pub before: Vec<Block>,
    pub after: Vec<Block>,
    /// The text of `/proc/self/mountinfo`.
    pub mounts: Fact<String>,
    /// The text of `/proc/swaps`.
    pub swaps: Fact<String>,
    /// The text of `/proc/filesystems`, which says what needs no device.
    pub file_systems: Fact<String>,
}

impl Document for Records {
    const KIND: &'static str = "ferox-disk-records";
    const SCHEMA_VERSION: u32 = 2;
}

/// One block device in one look at `/sys/class/block`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Block {
    pub number: DeviceNumber,
    pub name: String,
    /// Where the device is in `/sys`, which says how it is connected.
    pub place: String,
    pub class: Class,
    /// Only for a partition.
    pub partition: Option<Place>,
    /// The size in units of 512 bytes, whatever the disk itself uses.
    pub sectors: Fact<u64>,
    pub logical_block_bytes: Fact<u32>,
    pub read_only: Fact<bool>,
    pub removable: Fact<bool>,
    /// The kernel gives a new number to every disk that appears, and to every new medium.
    pub disk_sequence: Fact<u64>,
    /// What rests on this device, and what it rests on, as each of the two sides says it.
    pub holders: Fact<BTreeSet<DeviceNumber>>,
    pub slaves: Fact<BTreeSet<DeviceNumber>>,
    /// Whether something has the device for itself, such as a file system that is mounted for other
    /// programs only, or that has its journal here. The kernel lists neither of these as holders.
    /// Only for what an installation could write: a whole disk or a partition.
    pub claimed: Option<Fact<bool>>,
    /// Only for a loop device that shows something. The kernel does not list it as a holder.
    pub shows: Option<Fact<Shown>>,
    /// Other names in `/dev`, each with the device it led to.
    pub aliases: BTreeMap<String, Option<DeviceNumber>>,
    pub model: Option<String>,
    pub serial: Option<String>,
    pub wwid: Option<String>,
    /// What udev found on the device, by udev's names.
    pub content: Fact<BTreeMap<String, String>>,
    /// Both copies of the GPT. Only for a whole disk.
    pub table: Option<Fact<Copies>>,
    /// How many devices the Btrfs file system on this one has. Only for Btrfs.
    pub btrfs_devices: Option<Fact<u64>>,
}

/// What a loop device shows as a disk.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Shown {
    pub path: String,
    /// The device at this path. Without one it is an ordinary file, which is on a mounted file
    /// system, and that is found by itself.
    pub device: Option<DeviceNumber>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Class {
    /// A whole disk of the computer.
    Disk,
    Partition,
    Optical,
    /// Several ways to one disk, put together by the kernel's device mapper.
    Multipath,
    /// Made by the kernel, such as a loop device, an array or an unlocked disk.
    Virtual,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Place {
    /// The disk that has it, as `/sys` shows it. The name of a partition is no proof.
    pub disk: Option<DeviceNumber>,
    pub number: u32,
    /// In units of 512 bytes.
    pub first_sector: u64,
}

/// What was not the same in two looks.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Difference {
    pub device: DeviceNumber,
    /// The field that changed, or `present` for a device that only one look has.
    pub field: String,
}

impl Records {
    /// What a hotplug or another program changed between the two looks.
    pub fn differences(&self) -> Result<Vec<Difference>, serde_json::Error> {
        let [before, after] = [&self.before, &self.after].map(|pass| {
            pass.iter()
                .map(|block| Ok((block.number, serde_json::to_value(block)?)))
                .collect::<Result<BTreeMap<_, _>, serde_json::Error>>()
        });
        let (before, after) = (before?, after?);
        let numbers: BTreeSet<_> = before.keys().chain(after.keys()).copied().collect();
        Ok(numbers
            .into_iter()
            .flat_map(|device| {
                let fields = match (before.get(&device), after.get(&device)) {
                    (Some(one), Some(other)) => different_fields(one, other),
                    _ => vec!["present".to_owned()],
                };
                fields
                    .into_iter()
                    .map(move |field| Difference { device, field })
            })
            .collect())
    }
}

/// The places at which two JSON values differ, such as `partitions/0/lastBlock`.
pub fn different_fields(one: &Value, other: &Value) -> Vec<String> {
    fn compare(one: &Value, other: &Value, place: &str, found: &mut Vec<String>) {
        let below = |name: &str| match place {
            "" => name.to_owned(),
            place => format!("{place}/{name}"),
        };
        match (one, other) {
            (Value::Object(one), Value::Object(other)) => {
                let names: BTreeSet<_> = one.keys().chain(other.keys()).collect();
                for name in names {
                    let [one, other] = [one, other].map(|fields| fields.get(name));
                    let null = Value::Null;
                    compare(
                        one.unwrap_or(&null),
                        other.unwrap_or(&null),
                        &below(name),
                        found,
                    );
                }
            }
            (Value::Array(one), Value::Array(other)) if one.len() == other.len() => {
                for (number, (one, other)) in one.iter().zip(other).enumerate() {
                    compare(one, other, &below(&number.to_string()), found);
                }
            }
            _ if one == other => {}
            _ => found.push(place.to_owned()),
        }
    }
    let mut found = Vec::new();
    compare(one, other, "", &mut found);
    found
}
