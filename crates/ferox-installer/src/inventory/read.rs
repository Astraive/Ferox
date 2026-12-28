use std::{
    collections::{BTreeMap, BTreeSet},
    ffi::OsStr,
    fs::{self, File},
    io::{self, ErrorKind, Read, Seek, SeekFrom},
    os::unix::{
        ffi::OsStrExt,
        fs::{FileTypeExt, MetadataExt, OpenOptionsExt},
    },
    path::Path,
    str::FromStr,
};

use ferox_core::Fact;
use rustix::fs::{OFlags, major, minor};

use super::{
    gpt::{Copies, read_copies},
    records::{Block, Class, DeviceNumber, Place, Records, Shown},
};

const CLASS: &str = "sys/class/block";
/// What the inventory uses of the many properties that udev has.
const CONTENT: [&str; 9] = [
    "ID_FS_TYPE",
    "ID_FS_UUID",
    "ID_FS_UUID_SUB",
    "ID_MODEL",
    "ID_PART_ENTRY_UUID",
    "ID_PART_TABLE_TYPE",
    "ID_PART_TABLE_UUID",
    "ID_SERIAL",
    "ID_WWN_WITH_EXTENSION",
];
const NVME_HEADS: &str = "/devices/virtual/nvme-subsystem/";
/// The type of a CD drive in SCSI.
const OPTICAL: &str = "5";

impl Records {
    /// Looks at the block devices twice, with the mounts in between. Every file and device is
    /// opened to be read only. The content of a disk needs the privilege to read it, and is
    /// unknown without that.
    pub fn read() -> io::Result<Self> {
        Self::read_from(Path::new("/"))
    }

    /// The same for the `sys`, `proc`, `run` and `dev` below another directory.
    pub fn read_from(root: &Path) -> io::Result<Self> {
        let before = blocks(root)?;
        let [mounts, swaps, file_systems] =
            ["proc/self/mountinfo", "proc/swaps", "proc/filesystems"].map(|path| fact(root, path));
        Ok(Self {
            boot: fact(root, "proc/sys/kernel/random/boot_id"),
            virtual_machine: virtual_machine(root),
            before,
            mounts,
            swaps,
            file_systems,
            after: blocks(root)?,
        })
    }
}

fn virtual_machine(root: &Path) -> Fact<bool> {
    let Fact::Known { value: text } = fact(root, "proc/cpuinfo") else {
        return Fact::unknown("the processor cannot be asked");
    };
    let flags = text.lines().find(|line| line.starts_with("flags"));
    match flags {
        Some(flags) => Fact::Known {
            value: flags.split_whitespace().any(|flag| flag == "hypervisor"),
        },
        None => Fact::unknown("the processor names no flags"),
    }
}

fn blocks(root: &Path) -> io::Result<Vec<Block>> {
    let mut blocks = Vec::new();
    for entry in fs::read_dir(root.join(CLASS))? {
        let name = entry?.file_name().to_string_lossy().into_owned();
        // One that goes away during the look is missing in this pass or in the next one, or its
        // facts are unknown in one of them. Each of that discards the records.
        if let Some(block) = block(root, &name) {
            blocks.push(block);
        }
    }
    let numbers: BTreeMap<_, _> = blocks
        .iter()
        .map(|block| (block.name.clone(), block.number))
        .collect();
    for block in &mut blocks {
        for (alias, device) in &mut block.aliases {
            *device = fs::read_link(root.join(alias.trim_start_matches('/')))
                .ok()
                .and_then(|target| numbers.get(target.file_name()?.to_str()?).copied());
        }
    }
    blocks.sort_by_key(|block| block.number);
    Ok(blocks)
}

fn block(root: &Path, name: &str) -> Option<Block> {
    let directory = root.join(CLASS).join(name);
    let place = fs::canonicalize(&directory).ok()?;
    let number: DeviceNumber = parsed(&place, "dev").known().copied()?;
    let sys = fs::canonicalize(root.join("sys")).ok()?;
    let class = class(&place, &sys);
    let sectors = parsed(&place, "size");
    let content = properties(root, number);
    let (aliases, content) = match content {
        Ok((aliases, content)) => (aliases, Fact::Known { value: content }),
        Err(error) => (BTreeMap::new(), Fact::unknown(format!("udev: {error}"))),
    };
    let logical_block_bytes = parsed(&place, "queue/logical_block_size");
    let is_whole = matches!(class, Class::Disk | Class::Multipath);
    // The kernel cannot have a `/` in the name of a directory.
    let node = name.replace('!', "/");
    let device = root.join("dev").join(&node);
    let is_btrfs = content.known().is_some_and(|content| {
        content
            .get("ID_FS_TYPE")
            .is_some_and(|kind| kind == "btrfs")
    });
    let own = |names: &[&str]| names.iter().find_map(|name| text(&place, name).ok());
    Some(Block {
        number,
        name: node,
        partition: (class == Class::Partition)
            .then(|| partition(&place))
            .flatten(),
        table: is_whole.then(|| table(&device, &sectors, &logical_block_bytes)),
        btrfs_devices: is_btrfs.then(|| btrfs_devices(&device)),
        place: format!("/{}", place.strip_prefix(&sys).ok()?.display()),
        class,
        sectors,
        logical_block_bytes,
        read_only: flag(&place, "ro"),
        removable: flag(&place, "removable"),
        disk_sequence: parsed(&place, "diskseq"),
        claimed: (is_whole || class == Class::Partition).then(|| claimed(&device)),
        shows: shows(root, &place),
        holders: neighbours(&place, "holders"),
        slaves: neighbours(&place, "slaves"),
        aliases,
        model: own(&["device/model"]),
        serial: own(&["serial", "device/serial"]),
        wwid: own(&["wwid", "device/wwid"]),
        content,
    })
}

fn class(place: &Path, sys: &Path) -> Class {
    let below_sys = place.strip_prefix(sys).unwrap_or(place);
    let below_sys = format!("/{}", below_sys.display());
    if place.join("partition").exists() {
        Class::Partition
    } else if let Ok(id) = text(place, "dm/uuid") {
        if id.starts_with("mpath-") {
            Class::Multipath
        } else {
            Class::Virtual
        }
    } else if text(place, "device/type").is_ok_and(|kind| kind == OPTICAL) {
        Class::Optical
    } else if below_sys.starts_with("/devices/virtual/") && !below_sys.starts_with(NVME_HEADS) {
        Class::Virtual
    } else {
        Class::Disk
    }
}

/// The disk is the directory that the partition's own directory is in.
fn partition(place: &Path) -> Option<Place> {
    Some(Place {
        disk: place
            .parent()
            .and_then(|disk| parsed(disk, "dev").known().copied()),
        number: parsed(place, "partition").known().copied()?,
        first_sector: parsed(place, "start").known().copied()?,
    })
}

fn neighbours(place: &Path, direction: &str) -> Fact<BTreeSet<DeviceNumber>> {
    let read = || -> io::Result<BTreeSet<DeviceNumber>> {
        fs::read_dir(place.join(direction))?
            .map(|entry| {
                text(&entry?.path(), "dev")?
                    .parse()
                    .map_err(|problem: String| io::Error::new(ErrorKind::InvalidData, problem))
            })
            .collect()
    };
    match read() {
        Ok(value) => Fact::Known { value },
        // A partition rests on its disk alone, and has no such directory.
        Err(error) if error.kind() == ErrorKind::NotFound && place.join("partition").exists() => {
            Fact::Known {
                value: BTreeSet::new(),
            }
        }
        Err(error) => Fact::unknown(format!("{direction}: {error}")),
    }
}

/// Asks for the device alone, which the kernel refuses if something else has it, and gives it back
/// at once. A disk also counts as taken if one of its partitions is, and the other way round.
fn claimed(device: &Path) -> Fact<bool> {
    // A drive without a medium is opened too, and its tray stays as it is.
    let alone = OFlags::EXCL | OFlags::NONBLOCK;
    let opened = File::options()
        .read(true)
        .custom_flags(alone.bits().cast_signed())
        .open(device);
    match opened {
        Ok(_) => Fact::Known { value: false },
        Err(error) if error.kind() == ErrorKind::ResourceBusy => Fact::Known { value: true },
        Err(error) => Fact::unknown(format!("the device could not be opened alone: {error}")),
    }
}

/// The kernel says the path as it was when the loop device was set up. If nothing is there now, for
/// example because it was seen from another place, nobody can say which device it was.
fn shows(root: &Path, place: &Path) -> Option<Fact<Shown>> {
    let settings = place.join("loop");
    if !settings.exists() {
        return None;
    }
    let read = || -> io::Result<Shown> {
        let text = fs::read(settings.join("backing_file"))?;
        let path = Path::new(OsStr::from_bytes(text.strip_suffix(b"\n").unwrap_or(&text)));
        let Ok(below_root) = path.strip_prefix("/") else {
            return Err(io::Error::new(
                ErrorKind::InvalidData,
                "it is no whole path",
            ));
        };
        let found = fs::metadata(root.join(below_root))?;
        let number = found.rdev();
        let device = found.file_type().is_block_device().then(|| DeviceNumber {
            major: major(number),
            minor: minor(number),
        });
        Ok(Shown {
            path: path.to_string_lossy().into_owned(),
            device,
        })
    };
    Some(match read() {
        Ok(value) => Fact::Known { value },
        Err(error) => Fact::unknown(format!("backing_file: {error}")),
    })
}

type Properties = (
    BTreeMap<String, Option<DeviceNumber>>,
    BTreeMap<String, String>,
);

/// What udev noted about a device: its other names, and what is on it.
fn properties(root: &Path, number: DeviceNumber) -> io::Result<Properties> {
    let text = fs::read(root.join(format!("run/udev/data/b{number}")))?;
    let (mut aliases, mut content) = (BTreeMap::new(), BTreeMap::new());
    for line in String::from_utf8_lossy(&text).lines() {
        if let Some(alias) = line.strip_prefix("S:") {
            aliases.insert(format!("/dev/{alias}"), None);
        } else if let Some((name, value)) = line
            .strip_prefix("E:")
            .and_then(|field| field.split_once('='))
            && CONTENT.contains(&name)
        {
            content.insert(name.to_owned(), value.to_owned());
        }
    }
    Ok((aliases, content))
}

fn table(device: &Path, sectors: &Fact<u64>, block_bytes: &Fact<u32>) -> Fact<Copies> {
    let (Some(sectors), Some(&block_bytes @ 512..=65536)) = (sectors.known(), block_bytes.known())
    else {
        return Fact::unknown("the size of the disk or of its blocks is unknown");
    };
    let read = File::open(device)
        .and_then(|mut disk| read_copies(&mut disk, sectors.saturating_mul(512), block_bytes));
    match read {
        _ if *sectors == 0 => Fact::unavailable("the disk has no room"),
        Ok(value) => Fact::Known { value },
        Err(error) => Fact::unknown(format!("the disk could not be read: {error}")),
    }
}

/// How many devices the file system on this one says it has: a number at a fixed place of the
/// superblock, which is 64 KiB from the start. The kernel counts only those that it has seen.
fn btrfs_devices(device: &Path) -> Fact<u64> {
    let read = || -> io::Result<Option<u64>> {
        let mut superblock = [0; 0x90];
        let mut device = File::open(device)?;
        device.seek(SeekFrom::Start(64 << 10))?;
        device.read_exact(&mut superblock)?;
        let is_btrfs = superblock[0x40..0x48] == *b"_BHRfS_M";
        let count = superblock[0x88..].iter().rev();
        Ok(is_btrfs.then(|| count.fold(0, |count, &byte| count << 8 | u64::from(byte))))
    };
    match read() {
        Ok(Some(value)) => Fact::Known { value },
        Ok(None) => Fact::unknown("the superblock of Btrfs is not where it should be"),
        Err(error) => Fact::unknown(format!("the device could not be read: {error}")),
    }
}

fn flag(place: &Path, name: &str) -> Fact<bool> {
    match parsed::<u8>(place, name) {
        Fact::Known { value } => Fact::Known { value: value != 0 },
        Fact::Unavailable { reason } => Fact::Unavailable { reason },
        Fact::Unknown { reason } => Fact::Unknown { reason },
    }
}

/// A number from one file of `/sys`. Anything but a number is unknown, and never 0.
fn parsed<T: FromStr>(place: &Path, name: &str) -> Fact<T> {
    match text(place, name).map(|text| text.parse()) {
        Ok(Ok(value)) => Fact::Known { value },
        Ok(Err(_)) => Fact::unknown(format!("{name} is no valid number")),
        Err(error) => Fact::unknown(format!("{name}: {error}")),
    }
}

/// The text of a small file. An empty one says nothing.
fn text(place: &Path, name: &str) -> io::Result<String> {
    let text = fs::read(place.join(name))?;
    let text = String::from_utf8_lossy(&text);
    match text.trim_matches(|c: char| c.is_whitespace() || c == '\0') {
        "" => Err(io::Error::new(ErrorKind::InvalidData, "it is empty")),
        text => Ok(text.to_owned()),
    }
}

fn fact(root: &Path, path: &str) -> Fact<String> {
    match fs::read(root.join(path)) {
        Ok(text) => Fact::Known {
            value: String::from_utf8_lossy(&text).into_owned(),
        },
        Err(error) => Fact::unknown(format!("/{path}: {error}")),
    }
}
