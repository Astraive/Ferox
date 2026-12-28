use std::io::{Read, Write};

use ferox_core::{Document, OperationId, Record, Status, to_json};
use serde_json::Value;

use crate::{
    ErrorCode, FrameError, Hello, MAX_MESSAGE_BYTES, PROTOCOL, Refusal,
    message::{OPERATIONS, Reply, ReplyMessage, Request},
    read_frame, write_frame,
};

/// Whoever answers requests. The caller has been let in before any of these is called.
pub trait Service {
    fn status(&self) -> Result<Status, Refusal>;
    fn operation_record(&self, id: &OperationId) -> Result<Option<Record>, Refusal>;
}

/// The reply to one message, whatever is in it.
pub fn answer(service: &impl Service, message: &[u8]) -> Vec<u8> {
    let (id, result) = match Request::decode(message) {
        Ok((id, request)) => (Some(id), dispatch(service, &request)),
        Err((id, refusal)) => (id, Err(refusal)),
    };
    let reply = encode(id, result);
    if reply.len() > MAX_MESSAGE_BYTES {
        let refusal = Refusal::new(ErrorCode::TooLarge, "the answer is too long for a message");
        return encode(id, Err(refusal));
    }
    reply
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
                    write_frame(stream, &encode(None, Err(refusal)))?;
                }
                return Err(error);
            }
        };
        write_frame(stream, &answer(service, &message))?;
    }
}

fn dispatch(service: &impl Service, request: &Request) -> Result<Value, Refusal> {
    match request {
        Request::Hello => made(serde_json::to_value(Hello {
            protocol: PROTOCOL,
            operations: OPERATIONS.map(str::to_owned).to_vec(),
        })),
        Request::Status => document(&service.status()?),
        Request::OperationRecord { id } => service
            .operation_record(id)?
            .as_ref()
            .map_or(Ok(Value::Null), document),
    }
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
