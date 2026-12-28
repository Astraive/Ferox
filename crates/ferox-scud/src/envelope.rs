use ferox_core::Redacted;
use serde::{Deserialize, Serialize};
use serde_json::Value;

/// The version of Scud's results that this crate reads.
const SCHEMA_VERSION: u64 = 1;

/// What a command of Scud prints with `--json`: schemas/result-envelope.schema.json in Scud.
#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Envelope {
    pub operation: Option<String>,
    pub status: String,
    pub target: Option<Target>,
    pub payload: Value,
    pub diagnostics: Vec<Diagnostic>,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Target {
    pub environment_id: String,
    pub backend: String,
    pub scope: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Diagnostic {
    pub severity: String,
    pub code: String,
    pub message: Redacted,
}

#[derive(Debug, thiserror::Error)]
pub enum EnvelopeError {
    #[error("this result has schema version {0}, and Ferox reads version {SCHEMA_VERSION}")]
    OtherVersion(Value),
    #[error("this is no result of Scud: {0}")]
    Invalid(#[from] serde_json::Error),
    #[error("Scud ended with `{0}` and did not say why")]
    NoReason(String),
}

impl Envelope {
    /// The version comes first: another one can look different in everything else.
    pub fn read(text: &[u8]) -> Result<Self, EnvelopeError> {
        let result: Value = serde_json::from_slice(text)?;
        let version = &result["schemaVersion"];
        if version.as_u64() != Some(SCHEMA_VERSION) {
            return Err(EnvelopeError::OtherVersion(version.clone()));
        }
        let envelope: Self = serde_json::from_value(result)?;
        if !envelope.is_done() && envelope.error().is_none() {
            return Err(EnvelopeError::NoReason(envelope.status));
        }
        Ok(envelope)
    }

    fn is_done(&self) -> bool {
        matches!(self.status.as_str(), "success" | "unchanged")
    }

    /// The exit status that belongs to this result, as `scud --help` lists them.
    pub fn exit_status(&self) -> i32 {
        match self.status.as_str() {
            "success" => 0,
            "rejected" => 2,
            "unchanged" => 3,
            "unauthorized" => 4,
            "verification-failed" => 5,
            "partial" => 6,
            "failed" => 7,
            _ => 1,
        }
    }

    /// The first reason why the command did not do what was asked.
    pub fn error(&self) -> Option<&Diagnostic> {
        if self.is_done() {
            return None;
        }
        self.diagnostics
            .iter()
            .find(|diagnostic| diagnostic.severity == "error")
    }
}
