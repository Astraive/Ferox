use std::{collections::BTreeMap, fs, io, path::Path};

use ferox_core::{Digest, InstallReason, Inventory, PackageRecord};

/// What pacman has recorded about its installed packages, read from its own files in
/// `/var/lib/pacman/local`. It starts no program and takes no lock, so a transaction that runs can
/// be seen half: compare it with a second look.
pub fn pacman_inventory(local: &Path) -> io::Result<Inventory> {
    let mut packages = BTreeMap::new();
    let mut files = Vec::new();
    for entry in fs::read_dir(local)? {
        let path = entry?.path();
        if path.is_dir() {
            files.push(path.join("desc"));
        }
    }
    files.sort();
    let mut everything = String::new();
    for file in files {
        let text = fs::read_to_string(&file)?;
        let (name, record) = package(&text).ok_or_else(|| {
            let message = format!("{}: no name, version or architecture", file.display());
            io::Error::new(io::ErrorKind::InvalidData, message)
        })?;
        everything.push_str(&text);
        if let Some(other) = packages.insert(name, record) {
            let message = format!(
                "{}: another entry has this package too, in version {}",
                file.display(),
                other.version
            );
            return Err(io::Error::new(io::ErrorKind::InvalidData, message));
        }
    }
    Ok(Inventory {
        source: Digest::of(everything),
        packages,
    })
}

/// Each field is its name between two `%`, and then its lines up to an empty one.
fn package(desc: &str) -> Option<(String, PackageRecord)> {
    let field = |name: &str| {
        let mut lines = desc.lines().skip_while(|line| *line != name);
        lines.next()?;
        lines
            .next()
            .filter(|line| !line.is_empty())
            .map(str::to_owned)
    };
    let reason = match field("%REASON%").as_deref() {
        // pacman leaves it out for a package that somebody asked for.
        None | Some("0") => InstallReason::Explicit,
        Some("1") => InstallReason::Dependency,
        Some(_) => InstallReason::Unknown,
    };
    let record = PackageRecord {
        architecture: field("%ARCH%")?,
        version: field("%VERSION%")?,
        reason,
    };
    Some((field("%NAME%")?, record))
}
