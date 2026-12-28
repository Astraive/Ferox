//! The look at a computer, on made-up `sys`, `proc`, `run` and `dev` directories. The disks in it
//! are files, partitioned by `sfdisk`, so that another program says what the GPT has to be.

use std::{
    fs::{self, File},
    io::{Seek, SeekFrom, Write},
    os::unix::fs::symlink,
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

use ferox_core::Fact;
use ferox_installer::{Class, Code, Device, Inventory, Records, Table, TableCopy};
use serde_json::Value;
use tempfile::TempDir;

const MIB: u64 = 1 << 20;
const SIZE: u64 = 64 * MIB;

struct Computer(TempDir);

impl Computer {
    fn new() -> Self {
        let computer = Self(tempfile::tempdir().unwrap());
        computer.file("proc/sys/kernel/random/boot_id", "made-up-start\n");
        computer.file("proc/filesystems", "nodev\tproc\n\text4\n");
        computer.file("proc/swaps", "Filename Type Size Used Priority\n");
        computer.file(
            "proc/self/mountinfo",
            "20 1 0:20 / /proc rw - proc proc rw\n",
        );
        fs::create_dir_all(computer.path("sys/class/block")).unwrap();
        fs::create_dir_all(computer.path("dev/disk/by-id")).unwrap();
        computer
    }

    fn path(&self, path: &str) -> PathBuf {
        self.0.path().join(path)
    }

    fn file(&self, path: &str, content: &str) {
        let path = self.path(path);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, content).unwrap();
    }

    fn block(&self, place: &str, number: &str, files: &[(&str, &str)], udev: &str) {
        let place = format!("sys/devices/{place}");
        for (name, content) in [("dev", number), ("ro", "0")].iter().chain(files) {
            self.file(&format!("{place}/{name}"), content);
        }
        for directory in ["holders", "slaves"] {
            fs::create_dir_all(self.path(&format!("{place}/{directory}"))).unwrap();
        }
        let name = place.rsplit('/').next().unwrap();
        symlink(
            self.path(&place),
            self.path(&format!("sys/class/block/{name}")),
        )
        .unwrap();
        self.file(&format!("run/udev/data/b{number}"), udev);
    }

    /// A disk with two partitions made by `sfdisk`.
    fn disk(&self, name: &str, number: &str, udev: &str) {
        let sectors = (SIZE / 512).to_string();
        let files = [
            ("size", &*sectors),
            ("queue/logical_block_size", "512"),
            ("diskseq", "9"),
            ("removable", "0"),
        ];
        self.block(&format!("pci0/block/{name}"), number, &files, udev);
        let image = self.path(&format!("dev/{name}"));
        File::create(&image).unwrap().set_len(SIZE).unwrap();
        let mut sfdisk = Command::new("sfdisk")
            .arg("--quiet")
            .arg(&image)
            .stdin(Stdio::piped())
            .spawn()
            .unwrap();
        let script = "label: gpt\n size=8MiB, type=uefi, name=\"first é\"\n size=16MiB\n";
        let mut stdin = sfdisk.stdin.take().unwrap();
        stdin.write_all(script.as_bytes()).unwrap();
        drop(stdin);
        assert!(sfdisk.wait().unwrap().success());
    }

    fn inventory(&self) -> Inventory {
        Records::read_from(self.0.path()).unwrap().reduce().unwrap()
    }
}

fn device<'i>(inventory: &'i Inventory, name: &str) -> &'i Device {
    let mut devices = inventory.devices.iter();
    devices.find(|device| device.name == name).unwrap()
}

fn table(device: &Device) -> &Table {
    device.table.as_ref().unwrap().known().unwrap()
}

fn overwrite(image: &Path, at: u64, bytes: &[u8]) {
    let mut image = File::options().write(true).open(image).unwrap();
    image.seek(SeekFrom::Start(at)).unwrap();
    image.write_all(bytes).unwrap();
}

/// The table as `sfdisk` reads it back, in the words of the inventory.
fn by_sfdisk(image: &Path) -> Value {
    let output = Command::new("sfdisk")
        .arg("--json")
        .arg(image)
        .output()
        .unwrap();
    let table = serde_json::from_slice::<Value>(&output.stdout).unwrap()["partitiontable"].take();
    let lower = |value: &Value| value.as_str().unwrap().to_lowercase();
    let partitions = table["partitions"].as_array().unwrap();
    let partitions: Vec<_> = partitions
        .iter()
        .zip(1..)
        .map(|(entry, number)| {
            let start = entry["start"].as_u64().unwrap();
            serde_json::json!({
                "number": number, "kind": lower(&entry["type"]), "id": lower(&entry["uuid"]),
                "firstBlock": start, "lastBlock": start + entry["size"].as_u64().unwrap() - 1,
                "name": entry.get("name").and_then(Value::as_str).unwrap_or_default(),
            })
        })
        .collect();
    serde_json::json!({
        "id": lower(&table["id"]), "firstUsableBlock": table["firstlba"],
        "lastUsableBlock": table["lastlba"], "partitions": partitions,
    })
}

#[test]
fn both_copies_of_a_table_are_read_as_sfdisk_reads_them() {
    let computer = Computer::new();
    computer.disk("sda", "8:0", "");
    let inventory = computer.inventory();
    let Table::Agreed { scheme } = table(device(&inventory, "sda")) else {
        panic!("{inventory:#?}");
    };
    let expected = by_sfdisk(&computer.path("dev/sda"));
    assert_eq!(serde_json::to_value(scheme).unwrap(), expected);
    assert_eq!(scheme.partitions.len(), 2);
    assert_eq!(inventory.selectable, [device(&inventory, "sda").number]);
}

#[test]
fn a_damaged_copy_is_kept_beside_the_other_and_the_disk_stays_as_it_is() {
    let computer = Computer::new();
    computer.disk("sda", "8:0", "");
    let image = computer.path("dev/sda");
    // The ID of the first partition in the backup, whose list is in the 32 blocks before its header.
    overwrite(&image, SIZE - 33 * 512 + 16, &[0xaa]);
    let before = fs::read(&image).unwrap();
    let inventory = computer.inventory();
    let Table::Conflict { copies, .. } = table(device(&inventory, "sda")) else {
        panic!("{inventory:#?}");
    };
    assert!(matches!(copies.primary, TableCopy::Valid { .. }));
    assert!(matches!(&copies.backup, TableCopy::Damaged { reason } if reason.contains("list")));

    overwrite(&image, 512, &[0; 512]);
    let inventory = computer.inventory();
    let Table::Conflict { copies, .. } = table(device(&inventory, "sda")) else {
        panic!("{inventory:#?}");
    };
    assert_eq!(copies.primary, TableCopy::Absent);
    overwrite(&image, 512, &before[512..1024]);
    assert!(fs::read(&image).unwrap() == before);
}

#[test]
fn what_cannot_be_read_is_unknown_and_holds_the_disk_back() {
    let computer = Computer::new();
    computer.disk("sda", "8:0", "");
    let reasons = || {
        let inventory = computer.inventory();
        assert!(inventory.selectable.is_empty());
        let reasons = device(&inventory, "sda").reasons.iter();
        reasons.map(|reason| reason.code).collect::<Vec<_>>()
    };
    let size = "sys/devices/pci0/block/sda/size";
    computer.file(size, "0\n");
    assert_eq!(reasons(), [Code::NoCapacity]);
    for unreadable in ["", "\n", "-1", "many"] {
        computer.file(size, unreadable);
        assert_eq!(reasons(), [Code::CapacityUnknown], "{unreadable:?}");
    }
    computer.file(size, "131072");
    fs::remove_file(computer.path("sys/devices/pci0/block/sda/ro")).unwrap();
    assert_eq!(reasons(), [Code::WriteCapabilityUnknown]);
    computer.file("sys/devices/pci0/block/sda/ro", "0");
    fs::remove_file(computer.path("run/udev/data/b8:0")).unwrap();
    assert_eq!(reasons(), [Code::ContentUnknown]);
    computer.file("run/udev/data/b8:0", "");
    fs::remove_file(computer.path("dev/sda")).unwrap();
    assert_eq!(reasons(), [Code::ClaimUnknown]);
}

#[test]
fn a_loop_device_whose_file_is_not_there_holds_every_disk_back() {
    let computer = Computer::new();
    computer.disk("sda", "8:0", "");
    computer.block("virtual/block/loop0", "7:0", &[("size", "8")], "");
    let free = [device(&computer.inventory(), "sda").number];
    // Without a file it shows nothing.
    assert_eq!(computer.inventory().selectable, free);
    let shows = "sys/devices/virtual/block/loop0/loop/backing_file";
    for path in ["/gone.img", "/gone.img (deleted)", "gone.img", ""] {
        computer.file(shows, &format!("{path}\n"));
        let inventory = computer.inventory();
        assert_eq!(inventory.selectable, [], "{path}");
        let [held] = &inventory.held[..] else {
            panic!("{inventory:#?}");
        };
        assert_eq!((held.code, &*held.subject), (Code::RelationUnknown, "7:0"));
    }
    computer.file("home/a file ", "");
    computer.file(shows, "/home/a file \n");
    assert_eq!(computer.inventory().selectable, free);
}

#[test]
fn a_device_is_known_by_its_place_and_not_by_its_name() {
    let computer = Computer::new();
    computer.disk("sda", "8:0", "S:disk/by-id/one\nS:disk/by-id/gone\n");
    symlink("../../sda", computer.path("dev/disk/by-id/one")).unwrap();
    let part = [("partition", "1"), ("start", "2048"), ("size", "16384")];
    computer.block("pci0/block/sda/odd", "259:1", &part, "");
    // A loop device, an NVMe disk with two ways to it, and a CD drive.
    let whole = [
        ("size", "8"),
        ("queue/logical_block_size", "512"),
        ("diskseq", "1"),
    ];
    let optical = [&whole[..], &[("device/type", "5\n")]].concat();
    computer.block("virtual/block/loop0", "7:0", &whole, "");
    let nvme = "virtual/nvme-subsystem/nvme-subsys0/nvme0n1";
    computer.block(nvme, "259:0", &whole, "");
    computer.block("pci0/block/sr0", "11:0", &optical, "");

    let inventory = computer.inventory();
    let class = |name| device(&inventory, name).class;
    assert_eq!(class("odd"), Class::Partition);
    assert_eq!(class("loop0"), Class::Virtual);
    assert_eq!(class("nvme0n1"), Class::Disk);
    assert_eq!(class("sr0"), Class::Optical);
    let [disk, part] = ["sda", "odd"].map(|name| device(&inventory, name));
    assert!(part.rests_on.iter().eq([&disk.number]));
    // The alias that leads nowhere is no name of the disk.
    assert!(disk.paths.iter().eq(["/dev/disk/by-id/one", "/dev/sda"]));
    // There is no file for this disk, so nobody can say what its table is.
    let table = device(&inventory, "nvme0n1").table.as_ref().unwrap();
    assert!(matches!(table, Fact::Unknown { .. }));
}

#[test]
fn a_btrfs_member_says_how_many_there_are() {
    let computer = Computer::new();
    let udev = "E:ID_FS_TYPE=btrfs\nE:ID_FS_UUID=a\nE:ID_FS_UUID_SUB=b\n";
    computer.disk("sda", "8:0", udev);
    let image = computer.path("dev/sda");
    let codes = || {
        let inventory = computer.inventory();
        let reasons = device(&inventory, "sda").reasons.iter();
        reasons.map(|reason| reason.code).collect::<Vec<_>>()
    };
    assert_eq!(codes(), [Code::SetIncomplete]);
    overwrite(&image, (64 << 10) + 0x40, b"_BHRfS_M");
    for (count, expected) in [
        (1_u64, vec![]),
        (2, vec![Code::SetIncomplete]),
        (0x0100_0000_0001, vec![Code::SetIncomplete]),
    ] {
        overwrite(&image, (64 << 10) + 0x88, &count.to_le_bytes());
        assert_eq!(codes(), expected, "{count}");
    }
}
