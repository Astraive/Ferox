use std::collections::BTreeMap;

use ferox_core::{Document, Fact, Redacted};
use serde::{Deserialize, Serialize};

use crate::inventory::{Device, DeviceNumber, Inventory};

pub const DEFAULT_WIDTH: usize = 80;
/// The fewest characters of an ID that are shown.
const SHORT: usize = 4;

/// The disks as a person chooses between them, for a screen of one width.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Choices {
    pub width: usize,
    pub choices: Vec<Choice>,
}

impl Document for Choices {
    const KIND: &'static str = "ferox-disk-choices";
    const SCHEMA_VERSION: u32 = 1;
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Choice {
    pub device: DeviceNumber,
    /// One line with the name, size and model, and with the end of the ID.
    pub label: String,
    /// Two disks look the same in this width but for their names. The names can change, so the
    /// whole IDs have to be shown before one of them is confirmed.
    pub details_required: bool,
    /// Every name in `/dev` that leads to this disk.
    pub paths: Vec<String>,
    pub identity: BTreeMap<String, String>,
    pub selectable: bool,
}

impl Inventory {
    pub fn choices(&self, width: usize) -> Choices {
        let disks: Vec<_> = self.disks().map(|disk| (disk, self.keys(disk))).collect();
        let rows: Vec<_> = disks
            .iter()
            .map(|(disk, keys)| {
                // Disks behind one controller can all have its serial number.
                let serial = keys.get("serial").filter(|&serial| {
                    let with_it = disks.iter();
                    let mut others = with_it.filter(|(_, keys)| keys.get("serial") == Some(serial));
                    others.nth(1).is_none()
                });
                let id = serial.or(keys.get("wwid")).or(keys.get("serial"));
                let id = id.map(|id| Redacted::new(id).as_str().chars().collect::<Vec<_>>());
                (disk, start_of(disk), id.unwrap_or_default(), keys)
            })
            .collect();
        // The ID gets what the longest line leaves, and all of them the same.
        let longest = rows.iter().map(|(_, start, ..)| start.chars().count());
        let room = width.saturating_sub(longest.max().unwrap_or(0) + 1);
        let end = |id: &Vec<char>, length: usize| -> String {
            match id.len().saturating_sub(length) {
                0 => id.iter().collect(),
                cut => ['…'].iter().chain(&id[cut..]).collect(),
            }
        };
        let is_alone = |row: usize, length: usize| {
            let hints: Vec<_> = rows.iter().map(|(.., id, _)| end(id, length)).collect();
            hints.iter().filter(|hint| **hint == hints[row]).count() == 1
        };
        let length = (SHORT..=room)
            .find(|&length| (0..rows.len()).all(|row| is_alone(row, length)))
            .unwrap_or(room);
        let choices = rows.iter().enumerate();
        let choices = choices.map(|(number, (disk, start, id, keys))| Choice {
            device: disk.number,
            label: match id.is_empty() {
                true => format!("{start} no serial number"),
                false => format!("{start} {}", end(id, length)),
            }
            .chars()
            .take(width)
            .collect(),
            details_required: !is_alone(number, length),
            paths: disk.paths.iter().cloned().collect(),
            identity: (*keys).clone(),
            selectable: self.selectable.contains(&disk.number),
        });
        Choices {
            width,
            choices: choices.collect(),
        }
    }
}

fn start_of(disk: &Device) -> String {
    let size = match &disk.capacity {
        Fact::Known { value } => gib(value.bytes),
        _ => "unknown size".to_owned(),
    };
    let model = disk.model.as_ref().map_or("", |model| model.as_str());
    format!("/dev/{:<10} {size:>11}  {model}", disk.name)
}

/// With one decimal, and rounded down, so that a disk never looks larger than it is.
fn gib(bytes: u64) -> String {
    let tenths = (u128::from(bytes) * 10) >> 30;
    format!("{}.{} GiB", tenths / 10, tenths % 10)
}
