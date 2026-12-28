use std::collections::{BTreeMap, BTreeSet};

use ferox_core::{Digest, Document, Fact, Redacted};
use serde::{Deserialize, Serialize};

use super::{
    gpt::{Copies, Scheme, TableCopy},
    mounts::{Mount, UnreadableRow, read_mounts, read_swaps},
    records::{Block, Class, DeviceNumber, Difference, Place, Records, different_fields},
};

const SECTOR_BYTES: u32 = 512;

/// What is known about the disks at one moment, and which of them could be written.
///
/// An edge goes from a device to the one it rests on. Whatever cannot be tied to a disk could be
/// on any of them, so it holds back all.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Inventory {
    pub observation: Observation,
    pub boot: Fact<String>,
    pub virtual_machine: Fact<bool>,
    /// The whole disks that nothing speaks against.
    pub selectable: Vec<DeviceNumber>,
    /// Why no disk at all can be selected.
    pub held: Vec<Reason>,
    pub devices: Vec<Device>,
    /// Every device after the ones it rests on. Without those of `indeterminate`.
    pub order: Vec<DeviceNumber>,
    /// Everything that is connected with a circle.
    pub indeterminate: Vec<DeviceNumber>,
    pub file_systems: Vec<FileSystem>,
    pub mounts: Vec<Mounted>,
    pub unreadable_rows: Vec<UnreadableRow>,
}

impl Document for Inventory {
    const KIND: &'static str = "ferox-disk-inventory";
    const SCHEMA_VERSION: u32 = 2;
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "state", rename_all = "camelCase", deny_unknown_fields)]
pub enum Observation {
    /// Both looks agree. The generation is the digest of all devices, mounts and swap that were
    /// seen and of the start of the system, so two observations have the same one only if none of
    /// that changed.
    Complete { generation: Digest },
    /// Something changed in between, so nothing else is said.
    Discarded { differences: Vec<Difference> },
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Device {
    pub number: DeviceNumber,
    pub name: String,
    pub class: Class,
    pub capacity: Fact<Capacity>,
    pub read_only: Fact<bool>,
    /// Whether the disk or its medium can be taken out while the system runs, as on USB.
    pub removable: Fact<bool>,
    pub disk_sequence: Fact<u64>,
    pub rests_on: BTreeSet<DeviceNumber>,
    pub partition: Option<Place>,
    /// Every name in `/dev` that led to this device.
    pub paths: BTreeSet<String>,
    pub model: Option<Redacted>,
    /// What tells this device from others, by the kind of the value. Only values of one kind can be
    /// compared: a disk and a partition may have the same characters.
    pub identity: BTreeMap<String, String>,
    pub table: Option<Fact<Table>>,
    /// Why it cannot be written. For a disk, also what is about its partitions.
    pub reasons: BTreeSet<Reason>,
}

/// A size with its unit and where it was read. An empty drive has 0 bytes, which is known.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Capacity {
    pub bytes: u64,
    pub sectors: u64,
    pub sector_bytes: u32,
    pub source: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "state", rename_all = "camelCase", deny_unknown_fields)]
pub enum Table {
    /// No GPT, with the name that udev has for something else, such as `dos`.
    NoGpt {
        other: Option<String>,
    },
    Agreed {
        scheme: Scheme,
    },
    /// The copies differ, or only one can be read. Neither is taken for the right one, and nothing
    /// is repaired.
    Conflict {
        differences: Vec<String>,
        copies: Copies,
    },
}

/// One file system, or one set of disks, with every device that it needs.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct FileSystem {
    pub kind: String,
    pub id: Option<String>,
    pub members: BTreeSet<DeviceNumber>,
    pub expected_members: Fact<u64>,
    pub complete: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Mounted {
    pub mount: Mount,
    /// The device it is on. Unavailable for a file system that has none, such as `proc`.
    pub backing: Fact<DeviceNumber>,
}

#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Reason {
    pub code: Code,
    /// The device, mount or line that it is about.
    pub subject: String,
}

impl Reason {
    fn new(code: Code, subject: impl ToString) -> Self {
        Self {
            code,
            subject: subject.to_string(),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Code {
    ReadOnly,
    WriteCapabilityUnknown,
    NoCapacity,
    CapacityUnknown,
    /// Nobody can say what is on it.
    ContentUnknown,
    Mounted,
    Swap,
    /// Another device rests on it.
    InUse,
    /// Something has it for itself, such as a mount that only other programs see.
    Claimed,
    ClaimUnknown,
    /// A file system or set needs this device and others, and all of them are there.
    SetMember,
    /// The same, but some are missing or it is unknown how many there are.
    SetIncomplete,
    /// It is part of a circle, or connected with one.
    Indeterminate,
    /// It has several ways, and not all of them say that they belong to the same device.
    PathsNotReconciled,
    /// Another disk says that it is the same one, and nothing puts the two together.
    SameIdentity,
    /// A relation that only one side knows, or that leads to a device nobody has seen.
    RelationUnknown,
    PartitionWithoutDisk,
    MountWithoutDevice,
    SwapWithoutDevice,
    RowUnreadable,
    MountsUnknown,
    SwapsUnknown,
}

impl Code {
    pub const fn meaning(self) -> &'static str {
        match self {
            Self::ReadOnly => "it is read-only",
            Self::WriteCapabilityUnknown => "nobody can say whether it is read-only",
            Self::NoCapacity => "it has no room, like a drive without a medium",
            Self::CapacityUnknown => "its size is unknown",
            Self::ContentUnknown => "nobody can say what is on it",
            Self::Mounted => "a file system on it is mounted",
            Self::Swap => "it is used as swap",
            Self::InUse => "another device rests on it",
            Self::Claimed => "something on this computer has it for itself",
            Self::ClaimUnknown => "nobody can say whether something has it for itself",
            Self::SetMember => "it belongs together with other devices",
            Self::SetIncomplete => "it belongs to a set that is not complete",
            Self::Indeterminate => "its relations go in a circle",
            Self::PathsNotReconciled => "the ways to it do not agree on what they lead to",
            Self::SameIdentity => "another disk has the same identity",
            Self::RelationUnknown => "it is connected with something that was not seen",
            Self::PartitionWithoutDisk => "a partition whose disk was not seen",
            Self::MountWithoutDevice => "a mounted file system whose device was not seen",
            Self::SwapWithoutDevice => "swap on a device that was not seen",
            Self::RowUnreadable => "a line that cannot be read",
            Self::MountsUnknown => "the list of mounts cannot be read",
            Self::SwapsUnknown => "the list of swap cannot be read",
        }
    }
}

/// What a generation is the digest of. How full the swap is does not matter, for example.
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Seen<'r> {
    boot: &'r Fact<String>,
    devices: &'r [Block],
    mounts: &'r [Mounted],
    swaps: BTreeSet<DeviceNumber>,
    held: &'r BTreeSet<Reason>,
    unreadable_rows: &'r [UnreadableRow],
}

type Edges = BTreeMap<DeviceNumber, BTreeSet<DeviceNumber>>;

/// The reasons that are being collected, each for one device or for all.
#[derive(Default)]
struct Reasons {
    held: BTreeSet<Reason>,
    of: BTreeMap<DeviceNumber, BTreeSet<Reason>>,
}

impl Reasons {
    fn hold(&mut self, code: Code, subject: impl ToString) {
        self.held.insert(Reason::new(code, subject));
    }

    fn add(&mut self, device: DeviceNumber, code: Code, subject: impl ToString) {
        let reasons = self.of.entry(device).or_default();
        reasons.insert(Reason::new(code, subject));
    }
}

impl Records {
    /// Puts one graph together. It fails only if the records cannot be written as JSON.
    pub fn reduce(&self) -> Result<Inventory, serde_json::Error> {
        let differences = self.differences()?;
        let mut inventory = Inventory {
            observation: Observation::Discarded {
                differences: differences.clone(),
            },
            boot: self.boot.clone(),
            virtual_machine: self.virtual_machine.clone(),
            selectable: Vec::new(),
            held: Vec::new(),
            devices: Vec::new(),
            order: Vec::new(),
            indeterminate: Vec::new(),
            file_systems: Vec::new(),
            mounts: Vec::new(),
            unreadable_rows: Vec::new(),
        };
        if !differences.is_empty() {
            return Ok(inventory);
        }
        let blocks = &self.after;
        let mut reasons = Reasons::default();
        for block in blocks {
            block.own_reasons(&mut reasons);
        }
        let below = edges(blocks, &mut reasons);
        (inventory.order, inventory.indeterminate) = order(&below);
        for &device in &inventory.indeterminate {
            reasons.add(device, Code::Indeterminate, device);
        }
        reconcile(blocks, &mut reasons);
        inventory.file_systems = file_systems(blocks, &mut reasons);
        self.add_mounts(&mut inventory, &mut reasons);
        let swaps = self.add_swaps(&mut inventory, &mut reasons);
        inventory.observation = Observation::Complete {
            generation: Digest::of_json(&Seen {
                boot: &self.boot,
                devices: blocks,
                mounts: &inventory.mounts,
                swaps,
                held: &reasons.held,
                unreadable_rows: &inventory.unreadable_rows,
            })?,
        };

        inventory.devices = blocks
            .iter()
            .map(|block| {
                let mut device = block.device(&below);
                let partitions = blocks.iter().filter(|other| {
                    let place = other.partition.as_ref();
                    place.and_then(|place| place.disk) == Some(block.number)
                });
                for part in partitions.chain([block]) {
                    let found = reasons.of.get(&part.number).into_iter().flatten();
                    device.reasons.extend(found.cloned());
                }
                device
            })
            .collect();
        inventory.held = reasons.held.into_iter().collect();
        let can_be_written = |device: &&Device| {
            matches!(device.class, Class::Disk | Class::Multipath) && device.reasons.is_empty()
        };
        if inventory.held.is_empty() {
            let selectable = inventory.devices.iter().filter(can_be_written);
            inventory.selectable = selectable.map(|device| device.number).collect();
        }
        Ok(inventory)
    }

    fn add_mounts(&self, inventory: &mut Inventory, reasons: &mut Reasons) {
        let Some(mounts) = self.mounts.known() else {
            return reasons.hold(Code::MountsUnknown, "mounts");
        };
        for row in read_mounts(mounts) {
            let mount = match row {
                Ok(mount) => mount,
                Err(row) => {
                    reasons.hold(Code::RowUnreadable, format!("mounts, line {}", row.line));
                    inventory.unreadable_rows.push(row);
                    continue;
                }
            };
            // Btrfs shows a number of its own for a mount, so the name of the device has to do.
            let block = self
                .after
                .iter()
                .find(|block| block.number == mount.device)
                .or_else(|| (mount.device.major == 0).then(|| self.at_path(&mount.source))?);
            let subject = format!("mount {}", mount.id);
            let backing = if let Some(block) = block {
                reasons.add(block.number, Code::Mounted, subject);
                Fact::Known {
                    value: block.number,
                }
            } else if mount.device.major == 0 && self.needs_no_device(&mount.file_system) {
                Fact::unavailable("this kind of file system has no device")
            } else {
                reasons.hold(Code::MountWithoutDevice, subject);
                Fact::unknown("no device with this number or name was seen")
            };
            inventory.mounts.push(Mounted { mount, backing });
        }
    }

    fn add_swaps(
        &self,
        inventory: &mut Inventory,
        reasons: &mut Reasons,
    ) -> BTreeSet<DeviceNumber> {
        let mut used = BTreeSet::new();
        let Some(swaps) = self.swaps.known() else {
            reasons.hold(Code::SwapsUnknown, "swaps");
            return used;
        };
        for row in read_swaps(swaps) {
            match row.map(|path| self.at_path(&path)) {
                Ok(Some(block)) => {
                    reasons.add(block.number, Code::Swap, block.number);
                    used.insert(block.number);
                }
                Ok(None) => reasons.hold(Code::SwapWithoutDevice, "swaps"),
                Err(row) => {
                    reasons.hold(Code::RowUnreadable, format!("swaps, line {}", row.line));
                    inventory.unreadable_rows.push(row);
                }
            }
        }
        used
    }

    fn at_path(&self, path: &str) -> Option<&Block> {
        self.after
            .iter()
            .find(|block| block.paths().any(|name| name == path))
    }

    /// Only the kernel's own list counts. A kind that is not in it is taken for one with a device.
    fn needs_no_device(&self, file_system: &str) -> bool {
        // Such as `fuse.sshfs`.
        let kind = file_system.split('.').next();
        self.file_systems.known().is_some_and(|list| {
            list.lines()
                .filter_map(|line| line.strip_prefix("nodev"))
                .any(|name| Some(name.trim()) == kind)
        })
    }
}

impl Block {
    /// The name of the device, and every alias that led to this one.
    fn paths(&self) -> impl Iterator<Item = String> {
        let aliases = self
            .aliases
            .iter()
            .filter(|(_, device)| **device == Some(self.number));
        [format!("/dev/{}", self.name)]
            .into_iter()
            .chain(aliases.map(|(alias, _)| alias.clone()))
    }

    fn property(&self, name: &str) -> Option<&String> {
        self.content.known()?.get(name)
    }

    fn own_reasons(&self, reasons: &mut Reasons) {
        let mut add = |code| reasons.add(self.number, code, self.number);
        match self.read_only.known() {
            Some(false) => {}
            Some(true) => add(Code::ReadOnly),
            None => add(Code::WriteCapabilityUnknown),
        }
        match self.sectors.known() {
            Some(0) => add(Code::NoCapacity),
            Some(_) => {}
            None => add(Code::CapacityUnknown),
        }
        if self.content.known().is_none() {
            add(Code::ContentUnknown);
        }
        if matches!(
            self.class,
            Class::Disk | Class::Multipath | Class::Partition
        ) {
            match self.claimed.as_ref().and_then(Fact::known) {
                Some(false) => {}
                Some(true) => add(Code::Claimed),
                None => add(Code::ClaimUnknown),
            }
        }
    }

    fn device(&self, below: &Edges) -> Device {
        let identity = [
            ("wwid", self.wwid.as_ref()),
            (
                "serial",
                self.property("ID_SERIAL").or(self.serial.as_ref()),
            ),
            ("partitionTable", self.property("ID_PART_TABLE_UUID")),
            ("partition", self.property("ID_PART_ENTRY_UUID")),
            ("fileSystem", self.property("ID_FS_UUID")),
            ("fileSystemMember", self.property("ID_FS_UUID_SUB")),
        ];
        Device {
            number: self.number,
            name: self.name.clone(),
            class: self.class,
            capacity: match &self.sectors {
                Fact::Known { value } => Fact::Known {
                    value: Capacity {
                        bytes: value.saturating_mul(SECTOR_BYTES.into()),
                        sectors: *value,
                        sector_bytes: SECTOR_BYTES,
                        source: format!("/sys{}/size", self.place),
                    },
                },
                Fact::Unavailable { reason } | Fact::Unknown { reason } => Fact::Unknown {
                    reason: reason.clone(),
                },
            },
            read_only: self.read_only.clone(),
            removable: if self.place.contains("/usb") {
                Fact::Known { value: true }
            } else {
                self.removable.clone()
            },
            disk_sequence: self.disk_sequence.clone(),
            rests_on: below.get(&self.number).cloned().unwrap_or_default(),
            partition: self.partition.clone(),
            paths: self.paths().collect(),
            model: self
                .model
                .as_ref()
                .or(self.property("ID_MODEL"))
                .map(|model| Redacted::new(model)),
            identity: identity
                .into_iter()
                .filter_map(|(kind, value)| Some((kind.to_owned(), value?.clone())))
                .collect(),
            table: self.table.as_ref().map(|copies| match copies {
                Fact::Known { value } => Fact::Known {
                    value: compare(value, self.property("ID_PART_TABLE_TYPE")),
                },
                Fact::Unavailable { reason } => Fact::Unavailable {
                    reason: reason.clone(),
                },
                Fact::Unknown { reason } => Fact::Unknown {
                    reason: reason.clone(),
                },
            }),
            reasons: BTreeSet::new(),
        }
    }
}

fn compare(copies: &Copies, kind: Option<&String>) -> Table {
    match (&copies.primary, &copies.backup) {
        (TableCopy::Absent, TableCopy::Absent) => Table::NoGpt {
            other: kind.cloned(),
        },
        (TableCopy::Valid { scheme }, TableCopy::Valid { scheme: backup }) if scheme == backup => {
            Table::Agreed {
                scheme: scheme.clone(),
            }
        }
        (primary, backup) => {
            // Text, numbers and lists can always be written as JSON.
            let [primary, backup] =
                [primary, backup].map(|copy| serde_json::to_value(copy).unwrap_or_default());
            Table::Conflict {
                differences: different_fields(&primary, &backup),
                copies: copies.clone(),
            }
        }
    }
}

/// Which device rests on which, from both sides of every relation.
fn edges(blocks: &[Block], reasons: &mut Reasons) -> Edges {
    let mut below: Edges = blocks
        .iter()
        .map(|block| (block.number, BTreeSet::new()))
        .collect();
    let seen: BTreeSet<_> = below.keys().copied().collect();
    let mut relate = |upper: DeviceNumber, lower: DeviceNumber, reasons: &mut Reasons| match (
        seen.contains(&upper),
        seen.contains(&lower),
    ) {
        (true, true) => {
            below.entry(upper).or_default().insert(lower);
        }
        (true, false) => reasons.hold(Code::RelationUnknown, upper),
        _ => reasons.add(lower, Code::RelationUnknown, lower),
    };
    for block in blocks {
        if block.class == Class::Partition {
            let disk = block.partition.as_ref().and_then(|place| place.disk);
            match disk.filter(|disk| seen.contains(disk)) {
                Some(disk) => relate(block.number, disk, reasons),
                None => reasons.hold(Code::PartitionWithoutDisk, block.number),
            }
        }
        match block.slaves.known() {
            Some(slaves) => slaves
                .iter()
                .for_each(|&lower| relate(block.number, lower, reasons)),
            None => reasons.hold(Code::RelationUnknown, block.number),
        }
        match block.holders.known() {
            Some(holders) => holders
                .iter()
                .for_each(|&upper| relate(upper, block.number, reasons)),
            None => reasons.add(block.number, Code::RelationUnknown, block.number),
        }
        match block.shows.as_ref().map(Fact::known) {
            Some(Some(shown)) => shown
                .device
                .iter()
                .for_each(|&lower| relate(block.number, lower, reasons)),
            Some(None) => reasons.hold(Code::RelationUnknown, block.number),
            None => {}
        }
    }
    for (upper, lowers) in &below {
        let is_part = |lower| {
            let mut parts = blocks.iter().filter(|block| block.number == *upper);
            parts.any(|block| block.partition.as_ref().and_then(|p| p.disk) == Some(lower))
        };
        for &lower in lowers.iter().filter(|&&lower| !is_part(lower)) {
            reasons.add(lower, Code::InUse, upper);
        }
    }
    below
}

impl Block {
    /// Whether two disks have the same identity. What the maker gave to one disk decides. A serial
    /// number can be the one of a controller, which all disks behind it have.
    fn is_same_as(&self, other: &Self) -> bool {
        let serial = |block: &Self| {
            let serial = block.property("ID_SERIAL").or(block.serial.as_ref());
            serial.cloned()
        };
        match (&self.wwid, &other.wwid) {
            (Some(one), Some(other)) => one == other,
            _ => serial(self).is_some() && serial(self) == serial(other),
        }
    }
}

/// Looks at disks that say that they are the same one. They are several ways to it if one multipath
/// device has all of them, both sides say so, and it has no other. Then only that device is written.
fn reconcile(blocks: &[Block], reasons: &mut Reasons) {
    let empty = BTreeSet::new();
    let slaves = |block: &Block| block.slaves.known().unwrap_or(&empty).clone();
    let holders = |block: &Block| block.holders.known().unwrap_or(&empty).clone();
    let combined: Vec<_> = blocks
        .iter()
        .filter(|block| block.class == Class::Multipath)
        .collect();
    let disks = blocks.iter().filter(|block| block.class == Class::Disk);
    for disk in disks.clone() {
        let ways: BTreeSet<_> = disks
            .clone()
            .filter(|other| other.number == disk.number || other.is_same_as(disk))
            .map(|other| other.number)
            .collect();
        let agree = |device: &Block| {
            let mut on_the_way = blocks.iter().filter(|way| ways.contains(&way.number));
            slaves(device) == ways && on_the_way.all(|way| holders(way).contains(&device.number))
        };
        let claims: Vec<_> = combined
            .iter()
            .filter(|device| {
                let mut on_the_way = blocks.iter().filter(|way| ways.contains(&way.number));
                !slaves(device).is_disjoint(&ways)
                    || on_the_way.any(|way| holders(way).contains(&device.number))
            })
            .collect();
        match claims[..] {
            [] if ways.len() > 1 => reasons.add(disk.number, Code::SameIdentity, disk.number),
            [] => {}
            [device] if agree(device) => {}
            _ => {
                for device in claims {
                    reasons.add(device.number, Code::PathsNotReconciled, disk.number);
                }
                reasons.add(disk.number, Code::PathsNotReconciled, disk.number);
            }
        }
    }
}

/// Puts every device after those that it rests on. What is left goes in a circle or rests on one,
/// and everything that is connected with it is indeterminate.
fn order(below: &Edges) -> (Vec<DeviceNumber>, Vec<DeviceNumber>) {
    let mut order = Vec::new();
    let mut left: BTreeSet<_> = below.keys().copied().collect();
    while let Some(&next) = left
        .iter()
        .find(|device| below[device].iter().all(|lower| !left.contains(lower)))
    {
        left.remove(&next);
        order.push(next);
    }
    let mut connected = left;
    loop {
        let more: BTreeSet<_> = below
            .iter()
            .flat_map(|(&upper, lowers)| lowers.iter().map(move |&lower| (upper, lower)))
            .filter(|(upper, lower)| connected.contains(upper) != connected.contains(lower))
            .flat_map(|(upper, lower)| [upper, lower])
            .collect();
        if more.is_empty() {
            break;
        }
        connected.extend(more);
    }
    order.retain(|device| !connected.contains(device));
    (order, connected.into_iter().collect())
}

/// What needs, or can need, more than one device. The journals belong to a file system elsewhere.
fn is_set(kind: &str) -> bool {
    kind.ends_with("_member")
        || matches!(
            kind,
            "bcache" | "bcachefs" | "btrfs" | "drbd" | "jbd" | "stratis" | "xfs_external_log"
        )
}

fn file_systems(blocks: &[Block], reasons: &mut Reasons) -> Vec<FileSystem> {
    // Only Btrfs has one ID for the whole on every device, and says how many there are.
    let mut groups: BTreeMap<_, Vec<&Block>> = BTreeMap::new();
    for block in blocks {
        if let Some(kind) = block.property("ID_FS_TYPE") {
            let id = block.property("ID_FS_UUID");
            let alone = (kind != "btrfs" || id.is_none()).then_some(block.number);
            groups.entry((kind, id, alone)).or_default().push(block);
        }
    }
    let mut found = Vec::new();
    for ((kind, id, _), group) in groups {
        let expected_members = expected_members(kind, &group);
        let complete = expected_members.known() == Some(&(group.len() as u64));
        for block in &group {
            if !complete {
                reasons.add(block.number, Code::SetIncomplete, block.number);
            } else if group.len() > 1 {
                reasons.add(block.number, Code::SetMember, block.number);
            }
        }
        found.push(FileSystem {
            kind: kind.clone(),
            id: id.cloned(),
            members: group.iter().map(|block| block.number).collect(),
            expected_members,
            complete,
        });
    }
    found
}

fn expected_members(kind: &str, group: &[&Block]) -> Fact<u64> {
    if !is_set(kind) {
        return Fact::Known { value: 1 };
    }
    if kind != "btrfs" {
        return Fact::unknown("how many devices the set has is not on this one");
    }
    let counts: BTreeSet<_> = group
        .iter()
        .map(|block| Some(*block.btrfs_devices.as_ref()?.known()?))
        .collect();
    let members: BTreeSet<_> = group
        .iter()
        .map(|block| block.property("ID_FS_UUID_SUB"))
        .collect();
    match counts.first() {
        // A copy of a disk has the same ID in the same file system.
        _ if members.len() < group.len() => Fact::unknown("two devices say that they are the same"),
        Some(&Some(value)) if counts.len() == 1 => Fact::Known { value },
        _ => Fact::unknown("the devices do not agree on how many there are"),
    }
}
