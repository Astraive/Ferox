use std::collections::BTreeSet;

use jiff::Timestamp;
use serde::{Deserialize, Serialize};

use crate::{
    CompatibilityManifest, Digest, Document, PolicyRevision, Surface, Unresolved, canonical_json,
    document::to_json,
};

/// Which side of an interface a statement is about.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Role {
    /// Ferox uses the interface.
    Consumer,
}

/// Somebody's decision that a host and a provider fit together. It is no permission to change
/// anything, and it is worth nothing without its signature.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Statement {
    pub manifest: Digest,
    pub role: Role,
    pub architecture: String,
    pub surfaces: BTreeSet<Surface>,
    /// The rules that whoever signed this decides under.
    pub policy: PolicyRevision,
    pub valid_from: Timestamp,
    /// The first moment at which it no longer counts.
    pub valid_until: Timestamp,
}

impl Document for Statement {
    const KIND: &'static str = "ferox-compatibility-statement";
    const SCHEMA_VERSION: u32 = 1;
}

impl Statement {
    /// The bytes that a signature is over.
    pub fn signed_bytes(&self) -> Result<Vec<u8>, serde_json::Error> {
        Ok(canonical_json(&to_json(self)?)?.into_bytes())
    }

    /// The name of this decision in records.
    pub fn digest(&self) -> Result<Digest, serde_json::Error> {
        self.signed_bytes().map(Digest::of)
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct SignedStatement {
    pub statement: Statement,
    /// The digest of the public key.
    pub key: Digest,
    /// As lowercase hexadecimal digits.
    pub signature: String,
}

impl Document for SignedStatement {
    const KIND: &'static str = "ferox-signed-compatibility-statement";
    const SCHEMA_VERSION: u32 = 1;
}

/// Whoever knows the trusted keys. Ferox has no key of its own yet.
pub trait SignatureCheck {
    /// Whether `signature` is one over `message` by `key`, and `key` may sign under `policy`.
    fn is_valid(
        &self,
        policy: &PolicyRevision,
        key: &Digest,
        message: &[u8],
        signature: &str,
    ) -> bool;
}

/// What is on this system, each found out from the bytes there and not from the manifest.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Installed {
    pub host_image: Digest,
    pub architecture: String,
    pub provider: Digest,
    pub descriptor: Digest,
}

/// One surface fits, says one decision. This gives no right to do anything.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Compatible {
    pub declaration: Digest,
    pub policy: PolicyRevision,
    pub surface: Surface,
    pub architecture: String,
    pub valid_from: Timestamp,
    pub valid_until: Timestamp,
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum PinError {
    #[error("the statement has no signature of a trusted key")]
    Untrusted,
    #[error("the statement is about another manifest")]
    OtherManifest,
    #[error(transparent)]
    Unresolved(#[from] Unresolved),
    #[error("the host image is another one than the pinned")]
    OtherHost,
    #[error("the installed provider is another one than the pinned")]
    OtherProvider,
    #[error("the description of the interface is another one than the pinned")]
    OtherDescriptor,
    #[error("the statement is for another architecture")]
    OtherArchitecture,
    #[error("the statement does not name the surface {0}")]
    NotNamed(Surface),
    #[error("a document cannot be written as JSON")]
    Json,
}

/// Compares a signed statement with its manifest and with what is installed, for one surface. When
/// it counts is for the caller to compare, right before each use.
pub fn check_statement(
    signed: &SignedStatement,
    manifest: &CompatibilityManifest,
    installed: &Installed,
    surface: Surface,
    signatures: &impl SignatureCheck,
) -> Result<Compatible, PinError> {
    let statement = &signed.statement;
    let message = statement.signed_bytes().map_err(|_| PinError::Json)?;
    if !signatures.is_valid(&statement.policy, &signed.key, &message, &signed.signature) {
        return Err(PinError::Untrusted);
    }
    if manifest.digest().map_err(|_| PinError::Json)? != statement.manifest {
        return Err(PinError::OtherManifest);
    }
    let provider = manifest.covers(surface)?;
    let refusals = [
        (
            manifest.host_image.as_ref() == Some(&installed.host_image),
            PinError::OtherHost,
        ),
        (
            provider.artifact.as_ref() == Some(&installed.provider),
            PinError::OtherProvider,
        ),
        (
            provider.descriptor.as_ref() == Some(&installed.descriptor),
            PinError::OtherDescriptor,
        ),
        (
            [&manifest.architecture, &statement.architecture]
                .iter()
                .all(|&named| *named == installed.architecture),
            PinError::OtherArchitecture,
        ),
        (
            statement.surfaces.contains(&surface),
            PinError::NotNamed(surface),
        ),
    ];
    if let Some((_, error)) = refusals.into_iter().find(|(is_met, _)| !is_met) {
        return Err(error);
    }
    Ok(Compatible {
        declaration: Digest::of(message),
        policy: statement.policy.clone(),
        surface,
        architecture: statement.architecture.clone(),
        valid_from: statement.valid_from,
        valid_until: statement.valid_until,
    })
}
