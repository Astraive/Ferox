use std::{
    error::Error,
    fs,
    io::{self, ErrorKind, Write},
    path::PathBuf,
    process::ExitCode,
};

use clap::{Args, Parser, Subcommand};
use ferox_core::{Document, from_json, to_json};
use ferox_installer::{DEFAULT_WIDTH, Inventory, Key, Observation, Records, Reviewed, Seed};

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
        #[command(flatten)]
        width: Width,
        /// Shows every name and the whole IDs below each disk
        #[arg(long)]
        details: bool,
    },
    /// Prints the disks as a person chooses between them, as one JSON document
    Choices {
        #[command(flatten)]
        from: From,
        #[command(flatten)]
        width: Width,
    },
    /// Prints a note of one disk or partition, to find the same one again
    Choose {
        /// A path in /dev, or an identity with its kind, such as serial:S4EVNF0M
        key: Key,
        #[command(flatten)]
        from: From,
        #[command(flatten)]
        width: Width,
        /// Says that the whole IDs were on the screen
        #[arg(long)]
        details_shown: bool,
    },
    /// Looks for the disk of such a note, and says whether nothing changed since
    Check {
        /// The output of `choose`
        note: PathBuf,
        #[command(flatten)]
        from: From,
    },
}

#[derive(Args)]
struct Width {
    /// How many characters a line of the screen has
    #[arg(long, value_name = "COLUMNS", default_value_t = DEFAULT_WIDTH)]
    width: usize,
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
    let (output, outcome) = match run(&Cli::parse().command) {
        Ok(done) => done,
        Err(error) => return failed(&*error),
    };
    let mut stdout = io::stdout().lock();
    match stdout.write_all(&output).and_then(|()| stdout.flush()) {
        // Whoever read the output has seen enough.
        Err(error) if error.kind() != ErrorKind::BrokenPipe => failed(&error),
        _ => outcome.map_or_else(failed, |()| ExitCode::SUCCESS),
    }
}

fn failed(error: &(impl ToString + ?Sized)) -> ExitCode {
    eprintln!("ferox-plan: {}", error.to_string());
    ExitCode::FAILURE
}

/// What to say after the output, if it is no good news.
type Outcome = Result<(), &'static str>;

fn outcome(inventory: &Inventory) -> Outcome {
    match inventory.observation {
        Observation::Complete { .. } => Ok(()),
        Observation::Discarded { .. } => {
            Err("the disks changed during the look, so none can be selected")
        }
    }
}

fn run(command: &Command) -> Result<(Vec<u8>, Outcome), Box<dyn Error>> {
    match command {
        Command::Records => Ok((document(&Records::read()?)?, Ok(()))),
        Command::Disks {
            from,
            json,
            shareable,
            seed,
            width,
            details,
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
                human::disks(&inventory, width.width, *details).into_bytes()
            };
            Ok((output, outcome(&inventory)))
        }
        Command::Choices { from, width } => {
            let inventory = from.inventory()?;
            let output = document(&inventory.choices(width.width))?;
            Ok((output, outcome(&inventory)))
        }
        Command::Choose {
            key,
            from,
            width,
            details_shown,
        } => {
            let note = from.inventory()?.choose(key, width.width, *details_shown)?;
            Ok((document(&note)?, Ok(())))
        }
        Command::Check { note, from } => {
            let note = from_json::<Reviewed>(&fs::read(note)?)?;
            let inventory = from.inventory()?;
            let bound = inventory.bind(&note);
            let outcome = bound.map_or(Err("this is not the reviewed disk any more"), |_| Ok(()));
            Ok((document(&inventory.find(&note))?, outcome))
        }
    }
}

fn document(document: &impl Document) -> Result<Vec<u8>, serde_json::Error> {
    Ok(format!("{:#}\n", to_json(document)?).into_bytes())
}
