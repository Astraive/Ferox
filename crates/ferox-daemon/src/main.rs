//! `feroxd`, the privileged service of Ferox: it knows its callers, and joins the other crates.

use std::{
    fs,
    io::{self, Write},
    path::PathBuf,
    process::{self, ExitCode},
    sync::Arc,
};

use clap::Parser;
use ferox_core::{Journal, LOCKS_DIRECTORY, OPERATIONS_DIRECTORY, Operations};
use ferox_security::Policy;
use rustix::process::geteuid;
use signal_hook::{consts::SIGTERM, iterator::Signals};

mod host;
mod listener;
mod provider;
mod waiting;

use host::System;
use listener::Listener;
use provider::{Fixture, Providers};

/// Carries out approved changes of a Ferox system, for local callers.
///
/// It listens on one Unix socket and on nothing else. Everybody may connect; what a caller may do
/// depends on the user that the kernel names.
#[derive(Parser)]
#[command(name = "feroxd", version)]
struct Cli {
    /// Where to listen
    #[arg(long, default_value = ferox_api::SOCKET)]
    socket: PathBuf,
    /// Where the records of operations are
    #[arg(long, default_value = OPERATIONS_DIRECTORY)]
    records: PathBuf,
    /// Where the locks of the roots are
    #[arg(long, default_value = LOCKS_DIRECTORY)]
    locks: PathBuf,
    /// Also serves the root `fixture`, for tests: a directory in which each package is one file
    #[arg(long, value_name = "DIRECTORY")]
    fixture: Option<PathBuf>,
}

fn main() -> ExitCode {
    match run(Cli::parse()) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("feroxd: {error}");
            ExitCode::FAILURE
        }
    }
}

fn run(cli: Cli) -> io::Result<()> {
    let mut providers = Providers::new();
    if let Some(directory) = cli.fixture {
        providers.insert(Fixture::root(), Box::new(Fixture::new(directory)));
    }
    let operations = Operations::new(Journal::new(cli.records), cli.locks);
    let policy = Policy::for_daemon_of(geteuid().as_raw());
    let system = Arc::new(System::new(operations, providers, policy.clone()));
    // Before the socket, so that this process is told about a stop from its first caller on.
    let mut signals = Signals::new([SIGTERM])?;
    let listener = Listener::open(&cli.socket)?;
    let mut log = io::stderr().lock();
    for line in system.uncertain() {
        writeln!(log, "feroxd: {line}")?;
    }
    drop(log);
    listener::notify_ready()?;

    let stopping = Arc::clone(&system);
    std::thread::spawn(move || {
        if signals.forever().next().is_some() {
            // An operation that has begun comes to its end first, and none begins after this.
            let _stopped = stopping.stop();
            // The next daemon would remove it too, but until then clients would find it.
            let _ = fs::remove_file(&cli.socket);
            process::exit(0);
        }
    });
    listener.serve(&policy, &system)
}
