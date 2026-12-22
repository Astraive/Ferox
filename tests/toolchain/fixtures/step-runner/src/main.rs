//! Runs one command with an empty environment and passes on its exit status, as a build step would.
use std::env;
use std::process::{Command, ExitCode};

fn main() -> ExitCode {
    let mut arguments = env::args_os().skip(1);
    let Some(program) = arguments.next() else {
        eprintln!("usage: step-runner COMMAND [ARGUMENT]...");
        return ExitCode::from(2);
    };
    match Command::new(&program).args(arguments).env_clear().status() {
        Ok(status) => ExitCode::from(
            status
                .code()
                .and_then(|code| u8::try_from(code).ok())
                .unwrap_or(1),
        ),
        Err(error) => {
            eprintln!("step-runner: {}: {error}", program.display());
            ExitCode::from(127)
        }
    }
}
