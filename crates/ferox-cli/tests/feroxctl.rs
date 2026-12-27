use std::{
    env, fs,
    path::Path,
    process::{Command, Output},
};

use serde_json::Value;

fn feroxctl(search_path: &Path, arguments: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_feroxctl"))
        .args(arguments)
        .env("PATH", search_path)
        .output()
        .unwrap()
}

#[test]
fn status_describes_this_system_without_the_optional_parts() {
    let programs = tempfile::tempdir().unwrap();
    let output = feroxctl(programs.path(), &["status", "--json"]);
    assert!(output.status.success(), "{output:?}");
    let status: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(
        (&status["kind"], &status["schemaVersion"]),
        (&"ferox-status".into(), &1.into())
    );
    let release = fs::read_to_string("/proc/sys/kernel/osrelease").unwrap();
    assert_eq!(status["kernel"]["value"]["release"], release.trim_end());
    for (index, name) in ["scud", "glint"].into_iter().enumerate() {
        let component = &status["components"][index];
        assert_eq!(component["name"], name);
        assert_eq!(component["version"]["state"], "unavailable");
    }

    let output = feroxctl(programs.path(), &["status"]);
    assert!(output.status.success(), "{output:?}");
    let text = String::from_utf8(output.stdout).unwrap();
    assert!(text.starts_with(&format!("kernel    {} on ", release.trim_end())));
    assert!(text.contains("scud      unavailable: the command `scud` is not on this system\n"));
}

#[test]
fn an_optional_part_names_its_version() {
    let programs = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/programs");
    let output = feroxctl(&programs, &["status"]);
    let text = String::from_utf8(output.stdout).unwrap();
    assert!(text.contains("scud      scud 0.3.0\n"), "{text}");
}

#[test]
fn an_unknown_command_is_refused() {
    let nowhere = Path::new("/nonexistent");
    for arguments in [&["apply"][..], &["status", "--write"], &[]] {
        let output = feroxctl(nowhere, arguments);
        assert_eq!(output.status.code(), Some(2), "{output:?}");
        assert!(output.stdout.is_empty());
    }
}

#[test]
fn output_that_cannot_be_written_is_an_error() {
    let status = Command::new(env!("CARGO_BIN_EXE_feroxctl"))
        .args(["status", "--json"])
        .stdout(fs::File::options().write(true).open("/dev/full").unwrap())
        .status()
        .unwrap();
    assert_eq!(status.code(), Some(1));
}
