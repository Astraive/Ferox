use std::{
    io::{self, BufRead, BufReader, Read},
    os::unix::{fs::PermissionsExt, process::CommandExt},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::mpsc::{Receiver, RecvTimeoutError, channel},
    thread,
    time::{Duration, Instant},
};

use rustix::process::{Pid, Signal, WaitId, WaitIdOptions, kill_process_group, waitid};

use super::Fact;
use crate::Redacted;

const MAX_LINE: u64 = 4096;

/// Asks the program `name` for its version, if one of the directories has it.
pub fn version(name: &str, directories: &[PathBuf], answer_time: Duration) -> Fact<Redacted> {
    let Some(program) = find(name, directories) else {
        return Fact::unavailable(format!("the command `{name}` is not on this system"));
    };
    match ask(&program, answer_time) {
        Ok(Ok(line)) => Fact::Known { value: line },
        Ok(Err(problem)) => Fact::unknown(format!("{} {problem}", program.display())),
        Err(error) => Fact::unknown(format!("{}: {error}", program.display())),
    }
}

fn find(name: &str, directories: &[PathBuf]) -> Option<PathBuf> {
    directories
        .iter()
        .map(|directory| directory.join(name))
        .find(|path| {
            path.metadata()
                .is_ok_and(|file| file.is_file() && file.permissions().mode() & 0o111 != 0)
        })
}

/// The first line that the program prints, or why there is none.
fn ask(program: &Path, answer_time: Duration) -> io::Result<Result<Redacted, String>> {
    let deadline = Instant::now() + answer_time;
    let mut child = Command::new(program)
        .arg("--version")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        // A group of its own, so that what it starts can be stopped with it.
        .process_group(0)
        .spawn()?;
    let output = child.stdout.take().map(first_line);
    let errors = child.stderr.take().map(first_line);
    let group = Pid::from_child(&child);
    let has_ended = has_ended_before(group, deadline);
    // Whatever it started goes with it. It was not waited for yet, so the number is still its own.
    kill_process_group(group, Signal::KILL)?;
    let status = child.wait()?;
    if !has_ended? {
        let seconds = answer_time.as_secs_f32();
        return Ok(Err(format!("did not answer within {seconds} seconds")));
    }
    let output = line(output, deadline);
    if status.success() {
        return Ok(output.map_err(str::to_owned));
    }
    Ok(Err(match line(errors, deadline).or(output) {
        Ok(line) => format!("ended with {status}: {line}"),
        Err(_) => format!("ended with {status}"),
    }))
}

/// The line, if there is anything in it. An empty text is no version.
fn line(from: Option<Receiver<String>>, deadline: Instant) -> Result<Redacted, &'static str> {
    let left = deadline.saturating_duration_since(Instant::now());
    match from.map(|lines| lines.recv_timeout(left)) {
        Some(Ok(line)) => Some(Redacted::new(&line))
            .filter(|line| !line.as_str().is_empty())
            .ok_or("ended without naming its version"),
        // Something that it started has left its group and keeps the output open.
        Some(Err(RecvTimeoutError::Timeout)) => Err("ended, and its output did not"),
        Some(Err(RecvTimeoutError::Disconnected)) | None => Err("ended, and its output is lost"),
    }
}

/// Reads all, so that the program never waits for a reader, and hands out the first line.
fn first_line(stream: impl Read + Send + 'static) -> Receiver<String> {
    let (sender, receiver) = channel();
    thread::spawn(move || {
        let mut stream = BufReader::new(stream);
        let mut line = Vec::new();
        // An error ends the text like its end does. Nobody may be left to take the line.
        let _ = stream.by_ref().take(MAX_LINE).read_until(b'\n', &mut line);
        let _ = sender.send(String::from_utf8_lossy(&line).into_owned());
        let _ = io::copy(&mut stream, &mut io::sink());
    });
    receiver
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
