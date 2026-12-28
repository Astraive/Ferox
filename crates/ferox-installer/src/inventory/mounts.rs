use serde::{Deserialize, Serialize};

use super::records::DeviceNumber;

/// One line of `/proc/self/mountinfo`. See proc_pid_mountinfo(5).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Mount {
    pub id: u32,
    pub device: DeviceNumber,
    /// The part of the file system that is mounted: a directory for a bind mount, or a subvolume.
    pub root: String,
    pub target: String,
    pub file_system: String,
    pub source: String,
}

/// A line that cannot be read. It could be about any disk.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct UnreadableRow {
    /// `mounts` or `swaps`.
    pub list: String,
    /// The first line is 1.
    pub line: usize,
    pub reason: String,
}

pub fn read_mounts(text: &str) -> Vec<Result<Mount, UnreadableRow>> {
    text.lines()
        .zip(1..)
        .map(|(row, line)| mount(row).map_err(|reason| unreadable("mounts", line, reason)))
        .collect()
}

/// The devices of `/proc/swaps`. A swap file is on a mounted file system, which is found by itself.
pub fn read_swaps(text: &str) -> Vec<Result<String, UnreadableRow>> {
    text.lines()
        .zip(1..)
        .skip(1)
        .filter_map(|(row, line)| {
            let mut fields = row.split_ascii_whitespace();
            match (fields.next(), fields.next()) {
                (Some(_), Some("file")) => None,
                (Some(path), Some(_)) => Some(decode(path)),
                _ => Some(Err("it has too few fields".to_owned())),
            }
            .map(|path| path.map_err(|reason| unreadable("swaps", line, reason)))
        })
        .collect()
}

fn unreadable(list: &str, line: usize, reason: String) -> UnreadableRow {
    UnreadableRow {
        list: list.to_owned(),
        line,
        reason,
    }
}

fn mount(row: &str) -> Result<Mount, String> {
    // Neither side can hold this by itself: the kernel writes a space in a name as `\040`.
    let (mount, device) = row.split_once(" - ").ok_or("it has no ` - `")?;
    let [id, _, number, root, target, _, ..] = mount.split(' ').collect::<Vec<_>>()[..] else {
        return Err("it has too few fields before ` - `".to_owned());
    };
    let [file_system, source, _] = device.splitn(3, ' ').collect::<Vec<_>>()[..] else {
        return Err("it has too few fields after ` - `".to_owned());
    };
    let named = |field: &str, text| decode(text).map_err(|problem| format!("{field}: {problem}"));
    Ok(Mount {
        id: id.parse().map_err(|_| "its ID is no number")?,
        device: number.parse()?,
        root: named("root", root)?,
        target: named("target", target)?,
        file_system: named("file system", file_system)?,
        source: named("source", source)?,
    })
}

/// The kernel writes white space, `\` and `#` as `\` and three octal digits. So a `\` that stands
/// for anything else is damage, and no guess is made about what it meant.
fn decode(text: &str) -> Result<String, String> {
    let mut parts = text.split('\\');
    let mut bytes = parts.next().unwrap_or_default().as_bytes().to_vec();
    for part in parts {
        let (byte, rest) = part
            .split_at_checked(3)
            .filter(|(digits, _)| digits.bytes().all(|digit| matches!(digit, b'0'..=b'7')))
            .and_then(|(digits, rest)| Some((u8::from_str_radix(digits, 8).ok()?, rest)))
            .ok_or_else(|| "a `\\` without three octal digits after it".to_owned())?;
        bytes.push(byte);
        bytes.extend(rest.bytes());
    }
    Ok(String::from_utf8_lossy(&bytes).into_owned())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_three_octal_digits_after_a_backslash_are_an_escape() {
        assert_eq!(decode(r"/a\040b\134040\011").unwrap(), "/a b\\040\t");
        assert_eq!(decode("/é").unwrap(), "/é");
        for damaged in [r"/a\", r"/a\04", r"/a\048", r"/a\400", r"/a\x20", r"\é1"] {
            assert!(decode(damaged).is_err(), "{damaged}");
        }
    }

    #[test]
    fn swap_files_are_left_to_their_file_system() {
        let text = "Filename Type Size Used Priority\n/dev/vdb1 partition 1 0 -2\n\
                    /swap\\040file file 1 0 -3\n/dev/a\\9 partition 1 0 -4\n\n";
        let rows = read_swaps(text);
        assert_eq!(rows.len(), 3);
        assert_eq!(rows[0].as_deref(), Ok("/dev/vdb1"));
        assert_eq!(rows[1].as_ref().unwrap_err().line, 4);
        assert_eq!(rows[2].as_ref().unwrap_err().line, 5);
    }
}
