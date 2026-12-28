use std::{
    collections::BTreeMap,
    fs, io,
    io::Read,
    path::PathBuf,
    process::{Command, Stdio},
    thread,
    time::{Duration, Instant},
};

use ferox_core::{
    CompatibilityManifest, Digest, Hold, InstallReason, InstallationId, Installed, Inventory,
    Negotiation, PackageRecord, PinError, Redacted, SignedStatement, Surface, negotiate,
};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::{
    Admissions, Authority, Envelope, EnvelopeError, REQUIREMENTS, Stop, Target, TrustedTime,
    contract::{Change, FromProvider, Scope, ToProvider, VERSIONS},
};

/// Scud's name for the packages of the host, and Ferox's.
const NATIVE: &str = "native";
const HOST: &str = "host";
/// The most that an answer of Scud can have. An inventory of 5000 packages is about 1 MiB.
const MAX_ANSWER_BYTES: u64 = 64 << 20;
const PATIENCE: Duration = Duration::from_secs(120);

/// The installed Scud.
#[derive(Debug, Clone)]
pub struct Program {
    pub path: PathBuf,
    /// Where it keeps what it saw. Ferox gives it a directory of its own, so that a look changes
    /// nothing of a user's.
    pub state: PathBuf,
}

/// Everything that somebody looked at before this build of Scud may be used.
#[derive(Debug, Clone, Copy)]
pub struct Pinned<'p> {
    pub manifest: &'p CompatibilityManifest,
    /// The bytes that describe Scud's interface. Scud prints none itself, so Ferox has one for
    /// each build that it was compared with.
    pub descriptor: &'p [u8],
    pub statement: &'p SignedStatement,
    pub host_image: &'p Digest,
    pub architecture: &'p str,
}

/// Why Scud is not used, or was of no use. The packages of the host can still be managed with
/// their own package manager.
#[derive(Debug, thiserror::Error)]
pub enum UseError {
    #[error("{0} cannot be read: {1}")]
    Program(PathBuf, #[source] io::Error),
    #[error(transparent)]
    Pin(#[from] PinError),
    #[error(transparent)]
    Stopped(#[from] Stop),
    #[error("the surface {surface} is held: {holds:?}")]
    Held { surface: Surface, holds: Vec<Hold> },
    #[error("the program at {0} is not the one that was looked at any more")]
    Replaced(PathBuf),
    #[error("Scud could not be started or did not end: {0}")]
    Run(#[source] io::Error),
    #[error(transparent)]
    Answer(#[from] EnvelopeError),
    #[error("Scud refused: {code}: {message}")]
    Refused { code: String, message: Redacted },
    #[error("the answer is about something else: {0}")]
    OtherAnswer(&'static str),
    #[error("`{0}` is not the name of a package")]
    Selector(String),
}

/// One build of Scud that Ferox was compared with. Each surface that is admitted has a method, and
/// every use looks at the bytes of the program and at the time again.
#[derive(Debug)]
pub struct Connection {
    program: Program,
    digest: Digest,
    installation: InstallationId,
    admissions: Admissions,
    negotiation: Negotiation,
}

/// What a change would do, in Scud's words.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Preview {
    pub plan: String,
    pub is_blocked: bool,
}

/// A root of another distribution that Scud owns. Its ID and state are Scud's words.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct IsolatedRoot {
    pub environment_id: String,
    pub scope: String,
    pub state: String,
}

/// Scud's record of one change. Scud looked at the packages for its outcome, and Ferox has not.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Receipt {
    /// `None` when nothing had to change.
    pub operation_id: Option<String>,
    pub plan: ReceiptPlan,
    /// `None` when nobody has looked yet.
    pub outcome: Option<ReceiptOutcome>,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
pub struct ReceiptPlan {
    pub id: String,
    pub target: Target,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
pub struct ReceiptOutcome {
    pub state: String,
}

impl Connection {
    /// Compares the program with its pins. Scud is not started.
    pub fn open(
        program: Program,
        installation: InstallationId,
        pinned: Pinned<'_>,
        authority: Authority,
    ) -> Result<Self, UseError> {
        let digest = digest_of(&program)?;
        let mut admissions = Admissions::new(authority);
        let installed = Installed {
            host_image: pinned.host_image.clone(),
            architecture: pinned.architecture.to_owned(),
            provider: digest.clone(),
            descriptor: Digest::of(pinned.descriptor),
        };
        admissions.admit(pinned.statement, pinned.manifest, &installed)?;
        Ok(Self {
            negotiation: negotiate(pinned.descriptor, &REQUIREMENTS),
            program,
            digest,
            installation,
            admissions,
        })
    }

    pub fn negotiation(&self) -> &Negotiation {
        &self.negotiation
    }

    pub fn program_digest(&self) -> &Digest {
        &self.digest
    }

    /// The installed packages of the host. Changes nothing.
    pub fn inventory(&self, now: TrustedTime) -> Result<Inventory, UseError> {
        let text = self.ask(Surface::Inventory, now, &["list"])?;
        let envelope = answer(&text, "inventory", Some(NATIVE))?;
        #[derive(Deserialize)]
        struct Payload {
            current: bool,
            packages: Vec<Package>,
        }
        #[derive(Deserialize)]
        #[serde(rename_all = "camelCase")]
        struct Package {
            name: String,
            arch: String,
            version_raw: String,
            reason: Option<String>,
        }
        let payload: Payload = read(envelope.payload)?;
        if !payload.current {
            return Err(UseError::OtherAnswer("it is an old inventory"));
        }
        let record = |package: Package| {
            let record = PackageRecord {
                architecture: package.arch,
                version: package.version_raw,
                reason: match package.reason.as_deref() {
                    Some("explicit") => InstallReason::Explicit,
                    Some("dependency") => InstallReason::Dependency,
                    _ => InstallReason::Unknown,
                },
            };
            (package.name, record)
        };
        Ok(Inventory {
            source: Digest::of(&text),
            packages: payload
                .packages
                .into_iter()
                .map(record)
                .collect::<BTreeMap<_, _>>(),
        })
    }

    /// What a change of the host's packages would do. Without `--plan`, Scud only looks.
    pub fn preview(&self, now: TrustedTime, change: &Change) -> Result<Preview, UseError> {
        let (operation, package) = match change {
            Change::Install { package } => ("install", Some(package)),
            Change::Remove { package } => ("remove", Some(package)),
            Change::Update => ("update", None),
        };
        let mut arguments = vec![operation, "--dry-run"];
        if let Some(package) = package {
            // The command line would take it for an option, or for two words.
            let is_name = !package.is_empty()
                && !package.starts_with('-')
                && package.chars().all(|c| c.is_ascii_graphic());
            if !is_name {
                return Err(UseError::Selector(package.escape_debug().to_string()));
            }
            arguments.push(package);
        }
        let envelope = answer(
            &self.ask(Surface::Preview, now, &arguments)?,
            operation,
            Some(NATIVE),
        )?;
        #[derive(Deserialize)]
        struct Payload {
            plan: Plan,
        }
        #[derive(Deserialize)]
        struct Plan {
            id: String,
            blockers: Vec<Value>,
        }
        let Payload { plan } = read(envelope.payload)?;
        Ok(Preview {
            plan: plan.id,
            is_blocked: !plan.blockers.is_empty(),
        })
    }

    /// The roots that Scud made beside the host. Ferox looks at them and owns none of them.
    pub fn isolated_roots(&self, now: TrustedTime) -> Result<Vec<IsolatedRoot>, UseError> {
        let text = self.ask(Surface::IsolatedRoots, now, &["env", "list"])?;
        #[derive(Deserialize)]
        struct Payload {
            environments: Vec<IsolatedRoot>,
        }
        let payload: Payload = read(answer(&text, "environment-list", None)?.payload)?;
        Ok(payload.environments)
    }

    /// What Scud has recorded of its own changes, the newest first.
    pub fn receipts(&self, now: TrustedTime) -> Result<Vec<Receipt>, UseError> {
        let text = self.ask(Surface::RecoveryReceipts, now, &["history"])?;
        #[derive(Deserialize)]
        struct Payload {
            operations: Vec<Receipt>,
        }
        let payload: Payload = read(answer(&text, "history", None)?.payload)?;
        Ok(payload.operations)
    }

    /// Answers one message of the host by the commands of Scud. Scud answers each command by a
    /// process of its own, so an answer belongs to the request that started it, and is about this
    /// machine.
    pub fn answer(&self, now: TrustedTime, message: &ToProvider) -> Option<FromProvider> {
        match message {
            ToProvider::Hello { .. } => {
                self.admissions.at(Surface::Discovery, now).ok()?;
                let offered = REQUIREMENTS
                    .iter()
                    .filter(|requirement| self.negotiation.admits(requirement.surface));
                Some(FromProvider::Hello {
                    provider: "scud".parse().expect("this is a valid name"),
                    versions: VERSIONS,
                    capabilities: offered
                        .flat_map(|requirement| requirement.capabilities)
                        .map(|&name| name.to_owned())
                        .collect(),
                })
            }
            ToProvider::Preview {
                request,
                scope,
                change,
                ..
            } => {
                let request = request.clone();
                let answered = Scope {
                    installation: self.installation.clone(),
                    root: HOST.parse().expect("this is a valid ID"),
                };
                let result = match scope.root == answered.root {
                    true => self.preview(now, change),
                    false => Err(UseError::OtherAnswer("Ferox asks Scud only for the host")),
                };
                Some(match result {
                    Ok(Preview {
                        plan,
                        is_blocked: false,
                    }) => FromProvider::Previewed {
                        request,
                        scope: answered,
                        provider_plan: plan,
                    },
                    Ok(_) => failed(
                        request,
                        answered,
                        "plan-blocked",
                        "Scud has to settle something first",
                    ),
                    Err(UseError::Refused { code, message }) => {
                        failed(request, answered, &code, message.as_str())
                    }
                    Err(error) => {
                        failed(request, answered, "provider-unusable", &error.to_string())
                    }
                })
            }
            // Execution is held, so nothing could be cancelled either.
            ToProvider::Apply { request, scope, .. } => Some(failed(
                request.clone(),
                scope.clone(),
                "missing-capability",
                "Ferox does not let this build of Scud change the host",
            )),
            ToProvider::Cancel { .. } => None,
        }
    }

    /// Runs one command, if its surface is admitted now and the program is still the same.
    fn ask(
        &self,
        surface: Surface,
        now: TrustedTime,
        arguments: &[&str],
    ) -> Result<Vec<u8>, UseError> {
        let holds = self.negotiation.holds(surface);
        if !holds.is_empty() {
            return Err(UseError::Held { surface, holds });
        }
        self.admissions.at(surface, now)?;
        if digest_of(&self.program)? != self.digest {
            return Err(UseError::Replaced(self.program.path.clone()));
        }
        run(&self.program, arguments).map_err(UseError::Run)
    }
}

fn failed(
    request: ferox_core::RequestId,
    scope: Scope,
    category: &str,
    detail: &str,
) -> FromProvider {
    FromProvider::Failed {
        request,
        scope,
        category: category.to_owned(),
        detail: detail.into(),
    }
}

fn digest_of(program: &Program) -> Result<Digest, UseError> {
    fs::read(&program.path)
        .map(Digest::of)
        .map_err(|error| UseError::Program(program.path.clone(), error))
}

/// The result of the command that was run, about the environment that it was run for.
fn answer(text: &[u8], operation: &str, environment: Option<&str>) -> Result<Envelope, UseError> {
    let envelope = Envelope::read(text)?;
    if let Some(error) = envelope.error() {
        return Err(UseError::Refused {
            code: error.code.clone(),
            message: error.message.clone(),
        });
    }
    let target = envelope.target.as_ref();
    if envelope.operation.as_deref() != Some(operation) {
        Err(UseError::OtherAnswer("it is of another command"))
    } else if target.map(|target| target.environment_id.as_str()) != environment {
        Err(UseError::OtherAnswer("it is about another root"))
    } else {
        Ok(envelope)
    }
}

fn read<T: serde::de::DeserializeOwned>(payload: Value) -> Result<T, UseError> {
    serde_json::from_value(payload).map_err(|error| EnvelopeError::from(error).into())
}

/// Starts the program with a fixed environment and no input, and returns what it printed. It is
/// stopped when it takes too long or says too much.
fn run(program: &Program, arguments: &[&str]) -> io::Result<Vec<u8>> {
    let mut child = Command::new(&program.path)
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
        .spawn()?;
    let stdout = child.stdout.take().expect("its output is a pipe");
    let reader = thread::spawn(move || {
        let mut text = Vec::new();
        let read = stdout.take(MAX_ANSWER_BYTES + 1).read_to_end(&mut text);
        read.map(|_| text)
    });
    let deadline = Instant::now() + PATIENCE;
    while child.try_wait()?.is_none() {
        if Instant::now() >= deadline {
            child.kill()?;
            child.wait()?;
            return Err(io::Error::new(io::ErrorKind::TimedOut, "it was stopped"));
        }
        thread::sleep(Duration::from_millis(10));
    }
    let text = reader.join().map_err(|_| io::ErrorKind::Other)??;
    match u64::try_from(text.len()).is_ok_and(|length| length <= MAX_ANSWER_BYTES) {
        true => Ok(text),
        false => Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "it printed too much",
        )),
    }
}
