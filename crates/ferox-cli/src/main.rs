use std::{
    error::Error,
    io::{self, ErrorKind, Write},
    os::unix::net::UnixStream,
    path::{Path, PathBuf},
    process::ExitCode,
};

use clap::{Args, Parser, Subcommand};
use ferox_api::{
    Client, ClientError, Consent, Diagnosis, Local, PackageChange, Reconciliation, SOCKET, Stage,
    Stream, Transport,
};
use ferox_core::{Digest, Document, EffectKind, OperationId, PackageName, RootId, to_json};

mod human;
mod this_system;

/// Looks at and manages a Ferox system.
#[derive(Parser)]
#[command(name = "feroxctl", version)]
struct Cli {
    /// The socket of the daemon
    #[arg(long, global = true, default_value = SOCKET)]
    socket: PathBuf,
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Says what this system is made of. Changes nothing and needs no privilege.
    Status {
        #[command(flatten)]
        form: Form,
    },
    /// Lists what Ferox did, or explains one operation and what to do now.
    History {
        operation: Option<OperationId>,
        /// Lists only older ones than this
        #[arg(long, value_name = "OPERATION", conflicts_with = "operation")]
        before: Option<OperationId>,
        #[command(flatten)]
        form: Form,
    },
    /// Shows what a change of packages would do. Changes nothing.
    Preview {
        #[arg(long, default_value = "host")]
        root: RootId,
        #[arg(long, value_name = "PACKAGE", num_args = 1..)]
        install: Vec<PackageName>,
        #[arg(long, value_name = "PACKAGE", num_args = 1..)]
        remove: Vec<PackageName>,
        #[command(flatten)]
        form: Form,
    },
    /// Shows a plan that waits for a yes.
    Plan {
        fingerprint: Digest,
        #[command(flatten)]
        form: Form,
    },
    /// Says yes to exactly this plan and carries it out. Only root may.
    Approve {
        fingerprint: Digest,
        /// A kind of effects that you agree to, such as `package`. The plan names all that it has
        #[arg(long, value_name = "KIND", required = true, num_args = 1.., value_parser = effect_kind)]
        allow: Vec<EffectKind>,
        #[command(flatten)]
        form: Form,
    },
    /// Says that you have looked at the root of a lost or partial operation, and gives the root
    /// back. Repairs nothing. Only root may.
    Reconcile {
        operation: OperationId,
        /// What you saw or did
        #[arg(long)]
        note: String,
        #[command(flatten)]
        form: Form,
    },
}

#[derive(Args)]
struct Form {
    /// Prints the whole answer as one JSON document
    #[arg(long)]
    json: bool,
}

fn effect_kind(text: &str) -> Result<EffectKind, String> {
    serde_json::from_value(text.into()).map_err(|_| "this is no kind of effects".to_owned())
}

fn main() -> ExitCode {
    let cli = Cli::parse();
    // The output is made first, so that a failure never leaves half of an answer.
    let (output, code) = match run(cli) {
        Ok(answer) => answer,
        Err(error) => return failed(&*error),
    };
    let mut stdout = io::stdout().lock();
    match stdout.write_all(&output).and_then(|()| stdout.flush()) {
        Ok(()) => code,
        // Whoever read the output has seen enough.
        Err(error) if error.kind() == ErrorKind::BrokenPipe => code,
        Err(error) => failed(&error),
    }
}

fn failed(error: &dyn Error) -> ExitCode {
    eprintln!("feroxctl: {error}");
    ExitCode::FAILURE
}

/// The daemon, if there is one. Without it this process answers what it can.
fn transport(socket: &Path) -> io::Result<Box<dyn Transport>> {
    // A look first, so that a status without a daemon does not even open a socket.
    if socket.exists() {
        match UnixStream::connect(socket) {
            Ok(stream) => return Ok(Box::new(Stream(stream))),
            // It was killed, and its socket is still there.
            Err(error) if error.kind() == ErrorKind::ConnectionRefused => {}
            Err(error) => return Err(error),
        }
    }
    Ok(Box::new(Local(this_system::ThisSystem)))
}

fn run(cli: Cli) -> Result<(Vec<u8>, ExitCode), Box<dyn Error>> {
    let transport =
        transport(&cli.socket).map_err(|error| format!("{}: {error}", cli.socket.display()))?;
    let mut client = Client::connect(transport)?;
    let mut code = ExitCode::SUCCESS;
    let output = match cli.command {
        Command::Status { form } => form.print(&client.status()?, human::status)?,
        Command::History {
            operation: Some(id),
            form,
            ..
        } => {
            let diagnosis = client.diagnosis(&id)?;
            let diagnosis = diagnosis.ok_or("you can see no operation with this ID")?;
            form.print(&diagnosis, human::diagnosis)?
        }
        Command::History { before, form, .. } => {
            form.print(&client.history(before.as_ref())?, human::history)?
        }
        Command::Preview {
            root,
            install,
            remove,
            form,
        } => {
            let change = PackageChange {
                root,
                install: install.into_iter().collect(),
                remove: remove.into_iter().collect(),
            };
            form.print(&client.preview_packages(change)?, human::plan)?
        }
        Command::Plan { fingerprint, form } => {
            let plan = client.waiting_plan(&fingerprint)?;
            let plan = plan.ok_or("no such plan of yours is waiting for a yes")?;
            form.print(&plan, human::plan)?
        }
        Command::Approve {
            fingerprint,
            allow,
            form,
        } => {
            let scope = allow.into_iter().collect();
            let answer = client.approve(Consent { fingerprint, scope });
            let diagnosis = answer.map_err(|error| match error {
                ClientError::Connection(error) => format!(
                    "the connection was lost, and nobody can say here whether the operation goes \
                     on: {error}; look at `feroxctl history`"
                )
                .into(),
                error => Box::<dyn Error>::from(error),
            })?;
            code = exit_code(&diagnosis);
            form.print(&diagnosis, human::diagnosis)?
        }
        Command::Reconcile {
            operation,
            note,
            form,
        } => {
            let note = note.into();
            let diagnosis = client.reconcile(Reconciliation { operation, note })?;
            form.print(&diagnosis, human::diagnosis)?
        }
    };
    Ok((output, code))
}

/// A yes was carried out only if exactly the approved effects are there.
fn exit_code(diagnosis: &Diagnosis) -> ExitCode {
    match diagnosis.entry.stage {
        Stage::Committed => ExitCode::SUCCESS,
        _ => ExitCode::FAILURE,
    }
}

impl Form {
    fn print<T: Document>(
        &self,
        answer: &T,
        human: impl FnOnce(&T, &mut Vec<u8>) -> io::Result<()>,
    ) -> Result<Vec<u8>, Box<dyn Error>> {
        let mut output = Vec::new();
        if self.json {
            writeln!(output, "{:#}", to_json(answer)?)?;
        } else {
            human(answer, &mut output)?;
        }
        Ok(output)
    }
}
