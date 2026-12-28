use std::io::{self, Write};

use ferox_core::{Fact, Firmware, Image, ImageOrigin, Status, Storage};

/// One line for each part. The first word after the name says how much is known.
pub fn status(status: &Status, output: &mut impl Write) -> io::Result<()> {
    let mut line = |name: &str, fact: String| writeln!(output, "{name:<9} {fact}");
    line(
        "kernel",
        describe(&status.kernel, |kernel| {
            format!("{} on {}", kernel.release, kernel.architecture)
        }),
    )?;
    line("image", describe(&status.image, image))?;
    line("firmware", describe(&status.firmware, firmware))?;
    line("storage", describe(&status.storage, storage))?;
    for component in &status.components {
        line(
            &component.name,
            describe(&component.version, ToString::to_string),
        )?;
    }
    Ok(())
}

fn describe<T>(fact: &Fact<T>, known: impl Fn(&T) -> String) -> String {
    match fact {
        Fact::Known { value } => known(value),
        Fact::Unavailable { reason } => format!("unavailable: {reason}"),
        Fact::Unknown { reason } => format!("unknown: {reason}"),
    }
}

fn image(image: &Image) -> String {
    let build = describe(&image.build, |build| {
        let origin = match build.origin {
            ImageOrigin::Live => "live from",
            ImageOrigin::Installed => "installed from",
        };
        format!("{origin} build {}", build.identity)
    });
    let version = match &image.version {
        Fact::Known { value } => value.clone(),
        version => format!("version {}", describe(version, String::clone)),
    };
    format!("{} {version}, {build}", image.name)
}

fn firmware(firmware: &Firmware) -> String {
    match firmware {
        Firmware::Bios => "BIOS".to_owned(),
        Firmware::Uefi { secure_boot } => {
            let state = describe(secure_boot, |&on| if on { "on" } else { "off" }.to_owned());
            format!("UEFI, Secure Boot {state}")
        }
    }
}

fn storage(storage: &Storage) -> String {
    const MIB: u64 = 1 << 20;
    let Storage {
        file_system,
        source,
        subtree,
        read_only,
        size_bytes,
        available_bytes,
    } = storage;
    let access = if *read_only { "read-only, " } else { "" };
    format!(
        "{file_system} on {source} at {subtree}, {access}{} of {} MiB available",
        available_bytes / MIB,
        size_bytes / MIB
    )
}
