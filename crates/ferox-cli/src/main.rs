use std::{
    error::Error,
    io::{self, ErrorKind, Write},
    process::ExitCode,
};

use clap::{Parser, Subcommand};
use ferox_api::{Client, Local};
use ferox_core::to_json;

mod human;
mod this_system;

/// Looks at and manages a Ferox system.
#[derive(Parser)]
#[command(name = "feroxctl", version)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Says what this system is made of. Changes nothing and needs no privilege.
    Status {
        /// Prints the whole answer as one JSON document
        #[arg(long)]
        json: bool,
    },
}

fn main() -> ExitCode {
    let command = Cli::parse().command;
    // The output is made first, so that a failure never leaves half of an answer.
    let output = match run(&command) {
        Ok(output) => output,
        Err(error) => return failed(&*error),
    };
    let mut stdout = io::stdout().lock();
    match stdout.write_all(&output).and_then(|()| stdout.flush()) {
        Ok(()) => ExitCode::SUCCESS,
        // Whoever read the output has seen enough.
        Err(error) if error.kind() == ErrorKind::BrokenPipe => ExitCode::SUCCESS,
        Err(error) => failed(&error),
    }
}

fn failed(error: &dyn Error) -> ExitCode {
    eprintln!("feroxctl: {error}");
    ExitCode::FAILURE
}

fn run(command: &Command) -> Result<Vec<u8>, Box<dyn Error>> {
    // There is no daemon yet. What only reads needs none.
    let mut client = Client::connect(Local(this_system::ThisSystem))?;
    let mut output = Vec::new();
    match command {
        Command::Status { json: true } => {
            writeln!(output, "{:#}", to_json(&client.status()?)?)?;
        }
        Command::Status { json: false } => human::status(&client.status()?, &mut output)?,
    }
    Ok(output)
}
