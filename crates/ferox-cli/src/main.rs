use std::{
    io::{self, ErrorKind, Write},
    process::ExitCode,
};

use clap::{Parser, Subcommand};
use ferox_core::{Status, to_json};

mod human;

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
    match run(&Cli::parse().command, &mut io::stdout().lock()) {
        Ok(()) => ExitCode::SUCCESS,
        // Whoever read the output has seen enough.
        Err(error) if error.kind() == ErrorKind::BrokenPipe => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("feroxctl: {error}");
            ExitCode::FAILURE
        }
    }
}

fn run(command: &Command, output: &mut impl Write) -> io::Result<()> {
    match command {
        Command::Status { json: true } => {
            let document = to_json(&Status::read())?;
            writeln!(output, "{document:#}")?;
        }
        Command::Status { json: false } => human::status(&Status::read(), output)?,
    }
    output.flush()
}
