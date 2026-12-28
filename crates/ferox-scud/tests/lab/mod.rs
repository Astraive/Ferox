//! What the tests of this crate share: a stand-in for Scud, a made-up authority, and the files in
//! which a reviewer finds both decisions of a ticket.

use std::{
    collections::BTreeSet,
    env, fs,
    os::unix::fs::PermissionsExt,
    path::{Path, PathBuf},
};

use ed25519_dalek::{Signer, SigningKey};
use ferox_core::{
    CompatibilityManifest, Digest, ProviderPin, Role, SignedStatement, Statement, Surface,
    Timestamp,
};
use ferox_scud::{Authority, Connection, Pinned, Program, TrustedTime, UseError};
use serde_json::{Value, json};
use tempfile::TempDir;

pub const ARCHITECTURE: &str = "x86_64";

pub fn file(name: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests")
        .join(name)
}

pub fn bytes(name: &str) -> Vec<u8> {
    fs::read(file(name)).unwrap()
}

pub fn read(name: &str) -> Value {
    serde_json::from_slice(&bytes(name)).unwrap()
}

pub fn time(text: &str) -> Timestamp {
    text.parse().unwrap()
}

pub fn now() -> TrustedTime {
    TrustedTime::Known(time("2026-12-28T12:00:00Z"))
}

/// A key that is only a number in this file. Nobody trusts it outside of a test.
pub fn key(number: u8) -> SigningKey {
    SigningKey::from_bytes(&[number; 32])
}

pub fn authority(policy: &str, key: &SigningKey) -> Authority {
    Authority::new(policy.parse().unwrap(), &[key.verifying_key().to_bytes()])
}

pub fn host_image() -> Digest {
    Digest::of("a made-up host image")
}

/// A decision about this manifest for one day.
pub fn statement(manifest: &CompatibilityManifest, policy: &str) -> Statement {
    Statement {
        manifest: manifest.digest().unwrap(),
        role: Role::Consumer,
        architecture: manifest.architecture.clone(),
        surfaces: manifest.surfaces.clone(),
        policy: policy.parse().unwrap(),
        valid_from: time("2026-12-28T00:00:00Z"),
        valid_until: time("2026-12-29T00:00:00Z"),
    }
}

pub fn sign(statement: Statement, key: &SigningKey) -> SignedStatement {
    let signature = key.sign(&statement.signed_bytes().unwrap());
    let digits = signature
        .to_bytes()
        .into_iter()
        .map(|byte| format!("{byte:02x}"));
    SignedStatement {
        statement,
        key: Digest::of(key.verifying_key().to_bytes()),
        signature: digits.collect(),
    }
}

pub fn manifest(
    artifact: Digest,
    descriptor: &[u8],
    surfaces: BTreeSet<Surface>,
) -> CompatibilityManifest {
    CompatibilityManifest {
        host_image: Some(host_image()),
        architecture: ARCHITECTURE.to_owned(),
        provider: Some(ProviderPin {
            name: "scud".parse().unwrap(),
            display_version: "scud 1.0.0".into(),
            artifact: Some(artifact),
            descriptor: Some(Digest::of(descriptor)),
        }),
        surfaces,
        fixture_revision: Some(Digest::of(bytes("corpus/index.json"))),
        extensions: serde_json::Map::new(),
    }
}

/// A program that answers for Scud, in a directory of its own.
pub struct StandIn {
    directory: TempDir,
    pub descriptor: Vec<u8>,
}

impl StandIn {
    pub fn new(descriptor: &str) -> Self {
        let directory = tempfile::tempdir().unwrap();
        fs::create_dir(directory.path().join("answers")).unwrap();
        let program = directory.path().join("scud");
        fs::write(&program, bytes("fixtures/scud-stand-in.sh")).unwrap();
        fs::set_permissions(&program, fs::Permissions::from_mode(0o755)).unwrap();
        Self {
            directory,
            descriptor: bytes(descriptor),
        }
    }

    pub fn program(&self) -> Program {
        Program {
            path: self.directory.path().join("scud"),
            state: self.directory.path().to_owned(),
        }
    }

    pub fn artifact(&self) -> Digest {
        Digest::of(fs::read(self.program().path).unwrap())
    }

    pub fn answers(&self, command: &[&str], answer: &[u8]) {
        let name = format!("--json-{}.json", command.join("-"));
        fs::write(self.directory.path().join("answers").join(name), answer).unwrap();
    }

    /// Every command that it was started with.
    pub fn calls(&self) -> Vec<String> {
        let calls = fs::read_to_string(self.directory.path().join("calls"));
        calls
            .unwrap_or_default()
            .lines()
            .map(str::to_owned)
            .collect()
    }

    pub fn manifest(&self) -> CompatibilityManifest {
        manifest(self.artifact(), &self.descriptor, Surface::ALL.into())
    }

    /// Opens it with a decision that fits.
    pub fn connect(&self) -> Result<Connection, UseError> {
        let manifest = self.manifest();
        let signed = sign(statement(&manifest, "test-1"), &key(1));
        self.connect_with(&manifest, &signed)
    }

    pub fn connect_with(
        &self,
        manifest: &CompatibilityManifest,
        statement: &SignedStatement,
    ) -> Result<Connection, UseError> {
        let pinned = Pinned {
            manifest,
            descriptor: &self.descriptor,
            statement,
            host_image: &host_image(),
            architecture: ARCHITECTURE,
        };
        let installation = "this-machine".parse().unwrap();
        Connection::open(
            self.program(),
            installation,
            pinned,
            authority("test-1", &key(1)),
        )
    }

    /// Both digests, as every comparison names them.
    pub fn identity(&self) -> Value {
        json!({ "artifact": self.artifact(), "descriptor": Digest::of(&self.descriptor) })
    }
}

/// Compares both decisions of a ticket with the file that a reviewer reads. `FEROX_RECORD=1 cargo
/// test` writes it again.
pub fn compare(ticket: &str, name: &str, control: Value, negative: Value) {
    let comparison =
        json!({"ticket": ticket, "comparison": name, "control": control, "negative": negative});
    let text = format!("{comparison:#}\n");
    let path = file("comparisons").join(format!("{name}-comparison.json"));
    if env::var_os("FEROX_RECORD").is_some() {
        fs::write(&path, &text).unwrap();
    }
    assert_eq!(
        fs::read_to_string(path).unwrap(),
        text,
        "the decision is another one now"
    );
}
