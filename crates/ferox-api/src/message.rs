use std::fmt;

use ferox_core::{Digest, OperationId, Redacted};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::Value;

use crate::{Consent, PackageChange, Reconciliation};

/// The version of the protocol that this crate speaks.
pub const PROTOCOL: Protocol = Protocol { major: 1, minor: 1 };

/// Another `major` is another protocol. A higher `minor` has more operations or more fields in
/// `hello`, and changes nothing that was there. An answer that is a document, such as a status or a
/// record, follows its own schema version instead.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct Protocol {
    pub major: u16,
    pub minor: u16,
}

impl fmt::Display for Protocol {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}.{}", self.major, self.minor)
    }
}

/// What a server is, for a client that begins a connection.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Hello {
    pub protocol: Protocol,
    /// The names of all operations that the server has.
    pub operations: Vec<String>,
}

/// Why a server did not do what was asked.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, thiserror::Error)]
#[serde(rename_all = "camelCase")]
#[error("{message}")]
pub struct Refusal {
    pub code: ErrorCode,
    pub message: Redacted,
}

impl Refusal {
    pub fn new(code: ErrorCode, message: impl Into<Redacted>) -> Self {
        Self {
            code,
            message: message.into(),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum ErrorCode {
    /// The major version is another one. The reply names the server's.
    UnsupportedProtocol,
    Malformed,
    TooLarge,
    UnknownOperation,
    NotAllowed,
    /// The server has too much to do, or another program works on the same root. Ask again later.
    Busy,
    /// The plan is not waiting for a yes, or the system changed since it was made. Make a new one.
    Stale,
    /// The request was understood and could not be answered.
    Failed,
    /// A code of a later minor version.
    #[serde(other)]
    Other,
}

/// All operations of this version.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) enum Request {
    Hello,
    Status,
    OperationRecord { id: OperationId },
    History { before: Option<OperationId> },
    Diagnosis { id: OperationId },
    PreviewPackages(PackageChange),
    WaitingPlan { fingerprint: Digest },
    Approve(Consent),
    Reconcile(Reconciliation),
}

pub(crate) const HELLO: &str = "hello";
pub(crate) const STATUS: &str = "status";
pub(crate) const OPERATION_RECORD: &str = "operationRecord";
pub(crate) const HISTORY: &str = "history";
pub(crate) const DIAGNOSIS: &str = "diagnosis";
pub(crate) const PREVIEW_PACKAGES: &str = "previewPackages";
pub(crate) const WAITING_PLAN: &str = "waitingPlan";
pub(crate) const APPROVE: &str = "approve";
pub(crate) const RECONCILE: &str = "reconcile";
pub(crate) const OPERATIONS: [&str; 9] = [
    HELLO,
    STATUS,
    OPERATION_RECORD,
    HISTORY,
    DIAGNOSIS,
    PREVIEW_PACKAGES,
    WAITING_PLAN,
    APPROVE,
    RECONCILE,
];

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct NoParameters {}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct OfOperation {
    id: OperationId,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct HistoryParameters {
    before: Option<OperationId>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct PlanParameters {
    fingerprint: Digest,
}

impl Request {
    pub fn name(&self) -> &'static str {
        match self {
            Self::Hello => HELLO,
            Self::Status => STATUS,
            Self::OperationRecord { .. } => OPERATION_RECORD,
            Self::History { .. } => HISTORY,
            Self::Diagnosis { .. } => DIAGNOSIS,
            Self::PreviewPackages(_) => PREVIEW_PACKAGES,
            Self::WaitingPlan { .. } => WAITING_PLAN,
            Self::Approve(_) => APPROVE,
            Self::Reconcile(_) => RECONCILE,
        }
    }

    pub fn encode(&self, id: u64) -> Result<Vec<u8>, serde_json::Error> {
        let parameters = match self {
            Self::Hello | Self::Status => serde_json::to_value(NoParameters {}),
            Self::OperationRecord { id } | Self::Diagnosis { id } => {
                serde_json::to_value(OfOperation { id: id.clone() })
            }
            Self::History { before } => serde_json::to_value(HistoryParameters {
                before: before.clone(),
            }),
            Self::PreviewPackages(change) => serde_json::to_value(change),
            Self::WaitingPlan { fingerprint } => serde_json::to_value(PlanParameters {
                fingerprint: fingerprint.clone(),
            }),
            Self::Approve(consent) => serde_json::to_value(consent),
            Self::Reconcile(reconciliation) => serde_json::to_value(reconciliation),
        }?;
        serde_json::to_vec(&RequestMessage {
            protocol: PROTOCOL,
            id,
            operation: self.name().to_owned(),
            parameters,
        })
    }

    /// The request with its number, or the refusal with the number if there is one.
    pub fn decode(message: &[u8]) -> Result<(u64, Self), (Option<u64>, Refusal)> {
        let malformed = |id, error: serde_json::Error| {
            (id, Refusal::new(ErrorCode::Malformed, error.to_string()))
        };
        // These two fields are in every version, so they come first and alone.
        let Envelope { protocol, id } =
            serde_json::from_slice(message).map_err(|error| malformed(None, error))?;
        if protocol.major != PROTOCOL.major {
            let message = format!("protocol {protocol} is not supported; this is {PROTOCOL}");
            let refusal = Refusal::new(ErrorCode::UnsupportedProtocol, message);
            return Err((Some(id), refusal));
        }
        let malformed = |error| malformed(Some(id), error);
        let request: RequestMessage = serde_json::from_slice(message).map_err(malformed)?;
        let parameters = request.parameters;
        let request = match request.operation.as_str() {
            HELLO => parse::<NoParameters>(parameters).map(|_| Self::Hello),
            STATUS => parse::<NoParameters>(parameters).map(|_| Self::Status),
            OPERATION_RECORD => {
                parse(parameters).map(|OfOperation { id }| Self::OperationRecord { id })
            }
            HISTORY => {
                parse(parameters).map(|HistoryParameters { before }| Self::History { before })
            }
            DIAGNOSIS => parse(parameters).map(|OfOperation { id }| Self::Diagnosis { id }),
            PREVIEW_PACKAGES => parse(parameters).map(Self::PreviewPackages),
            WAITING_PLAN => parse(parameters)
                .map(|PlanParameters { fingerprint }| Self::WaitingPlan { fingerprint }),
            APPROVE => parse(parameters).map(Self::Approve),
            RECONCILE => parse(parameters).map(Self::Reconcile),
            other => {
                let message = format!("there is no operation `{other}`");
                return Err((Some(id), Refusal::new(ErrorCode::UnknownOperation, message)));
            }
        };
        Ok((id, request.map_err(malformed)?))
    }
}

fn parse<T: DeserializeOwned>(parameters: Value) -> Result<T, serde_json::Error> {
    serde_json::from_value(parameters)
}

/// What every message has in every version.
#[derive(Deserialize)]
pub(crate) struct Version {
    pub protocol: Protocol,
}

#[derive(Deserialize)]
struct Envelope {
    protocol: Protocol,
    id: u64,
}

/// A field that the server does not know could be a limit of the request, so it is refused.
#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct RequestMessage {
    protocol: Protocol,
    id: u64,
    operation: String,
    parameters: Value,
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ReplyMessage {
    pub protocol: Protocol,
    /// The number of the request, if it could be read.
    pub id: Option<u64>,
    #[serde(flatten)]
    pub result: Reply,
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) enum Reply {
    Answer(Value),
    Error(Refusal),
}
