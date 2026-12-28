//! Watches every file and network call of `feroxctl status` and of the programs that it starts.

use std::{fs, path::Path, process::Command};

/// The calls in `trace` that change a file or use the network.
fn effects(trace: &str) -> Vec<&str> {
    const CALLS: [&str; 15] = [
        "mkdir", "mknod", "unlink", "rmdir", "rename", "link", "symlink", "chmod", "chown",
        "truncate", "utime", "setxattr", "mount", "socket", "connect",
    ];
    trace
        .lines()
        .filter(|line| {
            // Each line is a process number and a call.
            let call = line
                .split_once(' ')
                .map_or("", |(_, call)| call.trim_start());
            let name = call.split('(').next().unwrap_or_default();
            let opens_to_write = ["O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC"]
                .iter()
                .any(|flag| call.contains(flag))
                && !call.contains("\"/dev/null\"");
            opens_to_write
                || name != "readlink"
                    && name != "readlinkat"
                    && CALLS.iter().any(|effect| name.contains(effect))
        })
        .collect()
}

fn trace(command: &[&str], search_path: &str) -> String {
    let file = tempfile::NamedTempFile::new().unwrap();
    let output = Command::new("/usr/bin/strace")
        .args([
            "-f",
            "-qq",
            "-e",
            "trace=%file,%network",
            "-e",
            "signal=none",
            "-o",
        ])
        .arg(file.path())
        .args(command)
        .env("PATH", search_path)
        .output()
        .unwrap();
    assert!(output.status.success(), "{output:?}");
    fs::read_to_string(file.path()).unwrap()
}

#[test]
#[ignore = "needs strace"]
fn status_opens_nothing_for_writing_and_uses_no_network() {
    let programs = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/programs");
    let status = [env!("CARGO_BIN_EXE_feroxctl"), "status"];
    let calls = trace(&status, programs.to_str().unwrap());
    // Both the look at the kernel and the start of the optional part are in it.
    assert!(calls.contains("/proc/sys/kernel/osrelease") && calls.contains("programs/scud"));
    assert_eq!(effects(&calls), Vec::<&str>::new());

    // The same look finds a program that does write.
    let directory = tempfile::tempdir().unwrap();
    let written = directory.path().join("written");
    let calls = trace(&["/usr/bin/touch", written.to_str().unwrap()], "/usr/bin");
    assert_ne!(effects(&calls), Vec::<&str>::new());
}
