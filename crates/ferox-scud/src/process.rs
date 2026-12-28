use std::{
    fs::File,
    io::{self, ErrorKind, Read},
    os::{
        fd::AsRawFd,
        unix::process::{CommandExt, ExitStatusExt},
    },
    process::{Command, Stdio},
    sync::mpsc::channel,
    thread,
    time::{Duration, Instant},
};

use rustix::{
    io::{FdFlags, fcntl_setfd},
    process::{Pid, Signal, WaitId, WaitIdOptions, kill_process_group, waitid},
};

use crate::Program;

/// The most that an answer of Scud can have. An inventory of 5000 packages is about 1 MiB.
const MAX_ANSWER_BYTES: u64 = 64 << 20;

/// What a program printed before it ended by itself.
pub struct Ended {
    pub text: Vec<u8>,
    pub code: i32,
}

/// Starts exactly the open `file` of the program, with a fixed environment and no input. All that
/// it starts is stopped with it, and nothing makes the call last longer than the program may take.
pub fn run(program: &Program, file: &File, arguments: &[&str]) -> io::Result<Ended> {
    // The interpreter of a script opens it once more, so it stays open for the new process.
    fcntl_setfd(file, FdFlags::empty())?;
    let deadline = Instant::now() + program.patience;
    let mut child = Command::new(format!("/proc/self/fd/{}", file.as_raw_fd()))
        .arg0(&program.path)
        .arg("--json")
        .args(arguments)
        .env_clear()
        .env("LC_ALL", "C.UTF-8")
        .env("PATH", "/usr/bin")
        .env("HOME", &program.state)
        .env("XDG_STATE_HOME", program.state.join("state"))
        .env("XDG_DATA_HOME", program.state.join("data"))
        .env("XDG_CONFIG_HOME", program.state.join("config"))
        .env("XDG_CACHE_HOME", program.state.join("cache"))
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .process_group(0)
        .spawn()?;
    let stdout = child.stdout.take().expect("its output is a pipe");
    let (sender, receiver) = channel();
    thread::spawn(move || {
        let mut text = Vec::new();
        let read = stdout.take(MAX_ANSWER_BYTES + 1).read_to_end(&mut text);
        // Nobody may be left to take it.
        let _ = sender.send(read.map(|_| text));
    });
    let group = Pid::from_child(&child);
    let has_ended = has_ended_before(group, deadline);
    // It was not waited for yet, so the number is still its own.
    kill_process_group(group, Signal::KILL)?;
    let status = child.wait()?;
    if !has_ended? {
        return Err(io::Error::new(ErrorKind::TimedOut, "it was stopped"));
    }
    // A process that has left the group can still keep the output open.
    let left = deadline.saturating_duration_since(Instant::now());
    let text = receiver
        .recv_timeout(left)
        .map_err(|_| io::Error::new(ErrorKind::TimedOut, "it ended, and its output did not"))??;
    if u64::try_from(text.len()).is_ok_and(|length| length > MAX_ANSWER_BYTES) {
        return Err(io::Error::new(
            ErrorKind::InvalidData,
            "it printed too much",
        ));
    }
    let code = status.code().ok_or_else(|| {
        let signal = status.signal().unwrap_or_default();
        io::Error::other(format!("the signal {signal} ended it"))
    })?;
    Ok(Ended { text, code })
}

/// Looks at the end of a child and leaves it to be waited for.
fn has_ended_before(child: Pid, deadline: Instant) -> io::Result<bool> {
    let look = WaitIdOptions::EXITED | WaitIdOptions::NOWAIT | WaitIdOptions::NOHANG;
    loop {
        if waitid(WaitId::Pid(child), look)?.is_some() {
            return Ok(true);
        }
        if Instant::now() >= deadline {
            return Ok(false);
        }
        thread::sleep(Duration::from_millis(10));
    }
}
