use std::{
    error::Error,
    fs,
    io::{self, ErrorKind, Write},
    path::PathBuf,
    process::ExitCode,
};

use clap::{Args, Parser, Subcommand};
use ferox_core::{Document, from_json, to_json};
use ferox_installer::{Inventory, Observation, Records, Seed};

mod human;

/// How often to look again when a disk came or went during a look.
const LOOKS: usize = 3;

/// Shows what an installation of Ferox could use. Writes nothing.
#[derive(Parser)]
#[command(name = "ferox-plan", version)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Prints what the kernel and udev say about every block device, with serial numbers
    Records,
    /// Shows the disks, and why some cannot be used
    Disks {
        #[command(flatten)]
        from: From,
        /// Prints the whole inventory as one JSON document
        #[arg(long)]
        json: bool,
        /// Prints it without serial numbers, IDs and mount points, to give away
        #[arg(long, conflicts_with = "json")]
        shareable: bool,
        /// Makes the same tokens again. Whoever knows the seed can test guesses against them
        #[arg(long, requires = "shareable")]
        seed: Option<String>,
    },
}

#[derive(Args)]
struct From {
    /// Uses records from a file, not this computer
    #[arg(long, value_name = "FILE")]
    records: Option<PathBuf>,
}

impl From {
    fn inventory(&self) -> Result<Inventory, Box<dyn Error>> {
        if let Some(file) = &self.records {
            return Ok(from_json::<Records>(&fs::read(file)?)?.reduce()?);
        }
        let mut inventory = Records::read()?.reduce()?;
        for _ in 1..LOOKS {
            if matches!(inventory.observation, Observation::Complete { .. }) {
                break;
            }
            inventory = Records::read()?.reduce()?;
        }
        Ok(inventory)
    }
}

fn main() -> ExitCode {
    // The output is made first, so that a failure never leaves half of an answer.
    let (output, complete) = match run(&Cli::parse().command) {
        Ok(done) => done,
        Err(error) => return failed(&*error),
    };
    let mut stdout = io::stdout().lock();
    match stdout.write_all(&output).and_then(|()| stdout.flush()) {
        // Whoever read the output has seen enough.
        Err(error) if error.kind() != ErrorKind::BrokenPipe => failed(&error),
        _ if complete => ExitCode::SUCCESS,
        _ => failed(&"the disks changed during the look, so none can be selected"),
    }
}

fn failed(error: &(impl ToString + ?Sized)) -> ExitCode {
    eprintln!("ferox-plan: {}", error.to_string());
    ExitCode::FAILURE
}

/// The output, and whether the observation that it is from is complete.
fn run(command: &Command) -> Result<(Vec<u8>, bool), Box<dyn Error>> {
    match command {
        Command::Records => Ok((document(&Records::read()?)?, true)),
        Command::Disks {
            from,
            json,
            shareable,
            seed,
        } => {
            let inventory = from.inventory()?;
            let output = if *shareable {
                let seed = match seed {
                    Some(text) => Seed::from_text(text),
                    None => Seed::random()?,
                };
                document(&inventory.share(&seed)?)?
            } else if *json {
                document(&inventory)?
            } else {
                human::disks(&inventory).into_bytes()
            };
            let complete = matches!(inventory.observation, Observation::Complete { .. });
            Ok((output, complete))
        }
    }
}

fn document(document: &impl Document) -> Result<Vec<u8>, serde_json::Error> {
    Ok(format!("{:#}\n", to_json(document)?).into_bytes())
}
