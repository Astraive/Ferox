use std::fmt::Write;

use ferox_core::Fact;
use ferox_installer::{Class, Device, Inventory, Observation, Reason};

/// One line for each whole disk, and below it why it cannot be used.
pub fn disks(inventory: &Inventory) -> String {
    let mut text = String::new();
    if let Observation::Discarded { differences } = &inventory.observation {
        for difference in differences {
            let _ = writeln!(text, "changed: {} {}", difference.device, difference.field);
        }
        return text;
    }
    let whole = |device: &&Device| matches!(device.class, Class::Disk | Class::Multipath);
    for device in inventory.devices.iter().filter(whole) {
        let size = match &device.capacity {
            Fact::Known { value } => gib(value.bytes),
            _ => "unknown size".to_owned(),
        };
        let model = device.model.as_ref().map_or("", |model| model.as_str());
        let _ = writeln!(text, "/dev/{:<12} {size:<14} {model}", device.name);
        for reason in &device.reasons {
            let _ = writeln!(text, "    cannot be used: {}", explain(reason));
        }
    }
    for reason in &inventory.held {
        let _ = writeln!(text, "no disk can be used: {}", explain(reason));
    }
    text
}

fn explain(reason: &Reason) -> String {
    format!("{} ({})", reason.code.meaning(), reason.subject)
}

/// With one decimal, and rounded down, so that a disk never looks larger than it is.
fn gib(bytes: u64) -> String {
    let tenths = (u128::from(bytes) * 10) >> 30;
    format!("{}.{} GiB", tenths / 10, tenths % 10)
}
