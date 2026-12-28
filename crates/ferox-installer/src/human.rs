use std::fmt::Write;

use ferox_installer::{Inventory, Observation, Reason};

/// One line for each disk that can be written as one, and below it why it cannot be used.
pub fn disks(inventory: &Inventory, width: usize, details: bool) -> String {
    let mut text = String::new();
    if let Observation::Discarded { differences } = &inventory.observation {
        for difference in differences {
            let _ = writeln!(text, "changed: {} {}", difference.device, difference.field);
        }
        return text;
    }
    for choice in inventory.choices(width).choices {
        let _ = writeln!(text, "{}", choice.label);
        if details {
            for (kind, value) in &choice.identity {
                let _ = writeln!(text, "    {kind}: {}", value.escape_debug());
            }
            for path in &choice.paths {
                let _ = writeln!(text, "    {}", path.escape_debug());
            }
        } else if choice.details_required {
            let _ = writeln!(text, "    looks like another disk: see --details");
        }
        let mut devices = inventory.devices.iter();
        let device = devices.find(|device| device.number == choice.device);
        for reason in device.iter().flat_map(|device| &device.reasons) {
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
