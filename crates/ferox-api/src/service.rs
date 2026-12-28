use std::io::{Read, Write};

use ferox_core::{Digest, Document, OperationId, Plan, Record, Status, to_json};
use serde_json::Value;

use crate::{
    Consent, Diagnosis, ErrorCode, FrameError, Hello, History, MAX_MESSAGE_BYTES, PROTOCOL,
    PackageChange, Reconciliation, Refusal,
    message::{OPERATIONS, Reply, ReplyMessage, Request},
    read_frame, write_frame,
};

/// Whoever answers requests, for one caller that it knows. Nothing here decides whether the caller
/// may ask, so an implementation has to.
pub trait Service {
    fn status(&self) -> Result<Status, Refusal>;
    /// The whole record, with everything that a plan names.
    fn operation_record(&self, id: &OperationId) -> Result<Option<Record>, Refusal>;
    fn history(&self, before: Option<&OperationId>) -> Result<History, Refusal>;
    fn diagnosis(&self, id: &OperationId) -> Result<Option<Diagnosis>, Refusal>;
    /// Makes a plan, which then waits for a yes in the memory of the service. Changes nothing.
    fn preview_packages(&self, change: PackageChange) -> Result<Plan, Refusal>;
    fn waiting_plan(&self, fingerprint: &Digest) -> Result<Option<Plan>, Refusal>;
    /// Carries out a waiting plan, and answers when it has ended.
    fn approve(&self, consent: Consent) -> Result<Diagnosis, Refusal>;
    fn reconcile(&self, reconciliation: Reconciliation) -> Result<Diagnosis, Refusal>;
}

/// The reply to one message, whatever is in it.
pub fn answer(service: &impl Service, message: &[u8]) -> Vec<u8> {
    let (id, result) = match Request::decode(message) {
        Ok((id, request)) => (Some(id), dispatch(service, request)),
        Err((id, refusal)) => (id, Err(refusal)),
    };
    let reply = encode(id, result);
    if reply.len() > MAX_MESSAGE_BYTES {
        let refusal = Refusal::new(ErrorCode::TooLarge, "the answer is too long for a message");
        return encode(id, Err(refusal));
    }
    reply
}

/// Tells a client why nothing on this connection will be answered. End the connection after it.
pub fn refuse(stream: &mut impl Write, refusal: Refusal) -> Result<(), FrameError> {
    write_frame(stream, &encode(None, Err(refusal)))
}

/// Answers the requests of one connection until the other side ends it.
///
/// The stream decides how long a silent client is waited for, so give it a timeout.
pub fn serve(service: &impl Service, stream: &mut (impl Read + Write)) -> Result<(), FrameError> {
    loop {
        let message = match read_frame(stream) {
            Ok(Some(message)) => message,
            Ok(None) => return Ok(()),
            Err(error) => {
                if matches!(error, FrameError::TooLarge(_)) {
                    let refusal = Refusal::new(ErrorCode::TooLarge, error.to_string());
                    refuse(stream, refusal)?;
                }
                return Err(error);
            }
        };
        write_frame(stream, &answer(service, &message))?;
    }
}

fn dispatch(service: &impl Service, request: Request) -> Result<Value, Refusal> {
    match request {
        Request::Hello => made(serde_json::to_value(Hello {
            protocol: PROTOCOL,
            operations: OPERATIONS.map(str::to_owned).to_vec(),
        })),
        Request::Status => document(&service.status()?),
        Request::OperationRecord { id } => optional(service.operation_record(&id)?),
        Request::History { before } => document(&service.history(before.as_ref())?),
        Request::Diagnosis { id } => optional(service.diagnosis(&id)?),
        Request::PreviewPackages(change) => document(&service.preview_packages(change)?),
        Request::WaitingPlan { fingerprint } => optional(service.waiting_plan(&fingerprint)?),
        Request::Approve(consent) => document(&service.approve(consent)?),
        Request::Reconcile(reconciliation) => document(&service.reconcile(reconciliation)?),
    }
}

fn optional(answer: Option<impl Document>) -> Result<Value, Refusal> {
    answer.as_ref().map_or(Ok(Value::Null), document)
}

/// With its kind and schema version, so that a client can tell a later one from a damaged one.
fn document(answer: &impl Document) -> Result<Value, Refusal> {
    made(to_json(answer))
}

fn made(answer: serde_json::Result<Value>) -> Result<Value, Refusal> {
    answer.map_err(|error| Refusal::new(ErrorCode::Failed, error.to_string()))
}

fn encode(id: Option<u64>, result: Result<Value, Refusal>) -> Vec<u8> {
    let reply = ReplyMessage {
        protocol: PROTOCOL,
        id,
        result: result.map_or_else(Reply::Error, Reply::Answer),
    };
    // It holds only text, numbers and a JSON value.
    serde_json::to_vec(&reply).expect("a reply is always JSON")
}
