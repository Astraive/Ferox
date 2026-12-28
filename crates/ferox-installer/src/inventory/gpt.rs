use std::io::{self, Read, Seek, SeekFrom};

use serde::{Deserialize, Serialize};

const HEADER_BYTES: usize = 92;
const MAX_ENTRIES: u32 = 1024;
const MAX_ENTRY_BYTES: u32 = 4096;

/// A GPT is on a disk twice: at its start and at its end.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Copies {
    pub primary: TableCopy,
    pub backup: TableCopy,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "state", rename_all = "camelCase", deny_unknown_fields)]
pub enum TableCopy {
    /// There is no GPT at this place.
    Absent,
    /// There was one. Nothing in it can be relied on.
    Damaged {
        reason: String,
    },
    Valid {
        scheme: Scheme,
    },
}

/// What one copy says. Block numbers are in units of the disk's own logical blocks.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Scheme {
    pub id: String,
    pub first_usable_block: u64,
    pub last_usable_block: u64,
    pub partitions: Vec<Entry>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Entry {
    pub number: u32,
    pub kind: String,
    pub id: String,
    pub first_block: u64,
    pub last_block: u64,
    pub name: String,
}

/// Reads both copies and compares nothing. An error means that the disk could not be read, which
/// says nothing about a table.
pub fn read_copies(
    disk: &mut (impl Read + Seek),
    bytes: u64,
    block_bytes: u32,
) -> io::Result<Copies> {
    let last_block = (bytes / u64::from(block_bytes)).saturating_sub(1);
    let mut copy = |block| -> io::Result<TableCopy> {
        if block == 0 || block > last_block {
            return Ok(TableCopy::Absent);
        }
        Ok(match read_copy(disk, block, last_block, block_bytes)? {
            None => TableCopy::Absent,
            Some(Ok(scheme)) => TableCopy::Valid { scheme },
            Some(Err(reason)) => TableCopy::Damaged {
                reason: reason.to_owned(),
            },
        })
    };
    Ok(Copies {
        primary: copy(1)?,
        backup: copy(last_block)?,
    })
}

type Found = Option<Result<Scheme, &'static str>>;

fn read_copy(
    disk: &mut (impl Read + Seek),
    block: u64,
    last_block: u64,
    block_bytes: u32,
) -> io::Result<Found> {
    let start = |block: u64| SeekFrom::Start(block.saturating_mul(block_bytes.into()));
    let mut header = vec![0; block_bytes as usize];
    disk.seek(start(block))?;
    disk.read_exact(&mut header)?;
    if !header.starts_with(b"EFI PART") {
        return Ok(None);
    }
    let damaged = |reason| Ok(Some(Err(reason)));
    let header_bytes = u32_at(&header, 12) as usize;
    if !(HEADER_BYTES..=header.len()).contains(&header_bytes) {
        return damaged("its header has an impossible length");
    }
    let checksum = u32_at(&header, 16);
    header[16..20].fill(0);
    if crc32(&header[..header_bytes]) != checksum {
        return damaged("the checksum of its header is wrong");
    }
    if u64_at(&header, 24) != block {
        return damaged("its header is for another place");
    }
    let (first, count, entry_bytes) = (
        u64_at(&header, 72),
        u32_at(&header, 80),
        u32_at(&header, 84),
    );
    if count > MAX_ENTRIES || !(128..=MAX_ENTRY_BYTES).contains(&entry_bytes) || first > last_block
    {
        return damaged("its list of partitions has an impossible form");
    }
    let mut entries = vec![0; count as usize * entry_bytes as usize];
    disk.seek(start(first))?;
    match disk.read_exact(&mut entries) {
        Err(error) if error.kind() == io::ErrorKind::UnexpectedEof => {
            return damaged("its list of partitions is not on the disk");
        }
        read => read?,
    }
    if crc32(&entries) != u32_at(&header, 88) {
        return damaged("the checksum of its list of partitions is wrong");
    }
    Ok(Some(Ok(Scheme {
        id: guid(&header[56..72]),
        first_usable_block: u64_at(&header, 40),
        last_usable_block: u64_at(&header, 48),
        partitions: entries
            .chunks_exact(entry_bytes as usize)
            .zip(1..)
            .filter(|(entry, _)| entry[..16] != [0; 16])
            .map(|(entry, number)| Entry {
                number,
                kind: guid(&entry[..16]),
                id: guid(&entry[16..32]),
                first_block: u64_at(entry, 32),
                last_block: u64_at(entry, 40),
                name: name(&entry[56..128]),
            })
            .collect(),
    })))
}

fn u32_at(bytes: &[u8], at: usize) -> u32 {
    (0..4).fold(0, |value, n| value | u32::from(bytes[at + n]) << (8 * n))
}

fn u64_at(bytes: &[u8], at: usize) -> u64 {
    u64::from(u32_at(bytes, at)) | u64::from(u32_at(bytes, at + 4)) << 32
}

/// The first three parts of a GUID are stored with their last byte first.
fn guid(bytes: &[u8]) -> String {
    [3, 2, 1, 0, 5, 4, 7, 6, 8, 9, 10, 11, 12, 13, 14, 15]
        .iter()
        .enumerate()
        .fold(String::new(), |text, (place, &from)| {
            let dash = if matches!(place, 4 | 6 | 8 | 10) {
                "-"
            } else {
                ""
            };
            format!("{text}{dash}{:02x}", bytes[from])
        })
}

fn name(bytes: &[u8]) -> String {
    let letters = bytes
        .chunks_exact(2)
        .map(|pair| u16::from_le_bytes([pair[0], pair[1]]))
        .take_while(|&letter| letter != 0);
    char::decode_utf16(letters)
        .map(|letter| letter.unwrap_or(char::REPLACEMENT_CHARACTER))
        .collect()
}

fn crc32(bytes: &[u8]) -> u32 {
    !bytes.iter().fold(!0, |crc, &byte| {
        (0..8).fold(crc ^ u32::from(byte), |crc, _| {
            (crc >> 1) ^ (0xedb8_8320 & (crc & 1).wrapping_neg())
        })
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_checksum_is_the_usual_one() {
        assert_eq!(crc32(b"123456789"), 0xcbf4_3926);
    }

    /// Damage in any byte of the header or the list is seen, and never ends the program.
    #[test]
    fn a_short_disk_and_noise_after_the_signature_are_no_table() {
        let mut disk = vec![0xff_u8; 4096];
        disk[512..520].copy_from_slice(b"EFI PART");
        let copies = read_copies(&mut io::Cursor::new(&disk), 4096, 512).unwrap();
        assert!(matches!(copies.primary, TableCopy::Damaged { .. }));
        assert_eq!(copies.backup, TableCopy::Absent);
        for bytes in [0, 511, 512] {
            let copies = read_copies(&mut io::Cursor::new(&disk), bytes, 512).unwrap();
            assert_eq!(copies.primary, TableCopy::Absent, "{bytes}");
        }
        assert!(read_copies(&mut io::Cursor::new(&disk), 1 << 20, 512).is_err());
    }
}
