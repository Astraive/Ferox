use std::{
    io::{self, BufRead, BufReader, Read},
    os::unix::{fs::PermissionsExt, process::CommandExt},
    path::{Path, PathBuf},
    process::{Child, Command, ExitStatus, Stdio},
    sync::mpsc::{Receiver, channel},
    thread,
    time::{Duration, Instant},
};

use rustix::process::{Pid, Signal, kill_process_group};

use super::Fact;
use crate::Redacted;

const MAX_LINE: u64 = 4096;

/// Asks the program `name` for its version, if one of the directories has it.
pub fn version(name: &str, directories: &[PathBuf], answer_time: Duration) -> Fact<Redacted> {
    let Some(program) = find(name, directories) else {
        return Fact::unavailable(format!("the command `{name}` is not on this system"));
    };
    match ask(&program, answer_time) {
        Ok(Answer::Version(line)) => Fact::Known { value: line },
        Ok(Answer::Failed(status, line)) => {
            Fact::unknown(format!("{} ended with {status}: {line}", program.display()))
        }
        Ok(Answer::TooLate) => Fact::unknown(format!(
            "{} did not answer within {} seconds",
            program.display(),
            answer_time.as_secs_f32()
        )),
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

enum Answer {
    Version(Redacted),
    Failed(ExitStatus, Redacted),
    TooLate,
}

fn ask(program: &Path, answer_time: Duration) -> io::Result<Answer> {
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
    let Some(status) = wait_until(&mut child, deadline)? else {
        // Not waited for yet, so the number still belongs to this child.
        let stopped = kill_process_group(Pid::from_child(&child), Signal::KILL);
        child.wait()?;
        stopped?;
        return Ok(Answer::TooLate);
    };
    let line = |from: Option<Receiver<String>>| {
        let left = deadline.saturating_duration_since(Instant::now());
        from.and_then(|lines| lines.recv_timeout(left).ok())
            .unwrap_or_default()
    };
    let output = line(output);
    if status.success() {
        return Ok(Answer::Version(Redacted::new(&output)));
    }
    let errors = line(errors);
    let said = if errors.is_empty() { output } else { errors };
    Ok(Answer::Failed(status, Redacted::new(&said)))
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

fn wait_until(child: &mut Child, deadline: Instant) -> io::Result<Option<ExitStatus>> {
    loop {
        if let Some(status) = child.try_wait()? {
            return Ok(Some(status));
        }
        if Instant::now() >= deadline {
            return Ok(None);
        }
        thread::sleep(Duration::from_millis(10));
    }
}
