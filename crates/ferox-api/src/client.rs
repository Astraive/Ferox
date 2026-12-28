use std::io::{ErrorKind, Read, Write};

use ferox_core::{Digest, Document, DocumentError, OperationId, Plan, Record, Status, from_value};
use serde::de::DeserializeOwned;
use serde_json::Value;

use crate::{
    Consent, Diagnosis, FrameError, Hello, History, PROTOCOL, PackageChange, Protocol,
    Reconciliation, Refusal, Service, answer,
    message::{Reply, ReplyMessage, Request, Version},
    read_frame, write_frame,
};

/// Brings one message to a service and its reply back.
pub trait Transport {
    fn exchange(&mut self, message: &[u8]) -> Result<Vec<u8>, FrameError>;
}

/// So that a program can choose the way at run time.
impl Transport for Box<dyn Transport> {
    fn exchange(&mut self, message: &[u8]) -> Result<Vec<u8>, FrameError> {
        (**self).exchange(message)
    }
}

/// A connection, such as a Unix socket. Its timeouts are the client's.
pub struct Stream<S>(pub S);

impl<S: Read + Write> Transport for Stream<S> {
    fn exchange(&mut self, message: &[u8]) -> Result<Vec<u8>, FrameError> {
        match write_frame(&mut self.0, message) {
            // A server that takes no more connections says so without reading.
            Err(FrameError::Io(error)) if error.kind() == ErrorKind::BrokenPipe => {}
            written => written?,
        }
        read_frame(&mut self.0)?
            .ok_or_else(|| std::io::Error::from(ErrorKind::UnexpectedEof).into())
    }
}

/// A service in this process. It has no more rights than the process has.
pub struct Local<S>(pub S);

impl<S: Service> Transport for Local<S> {
    fn exchange(&mut self, message: &[u8]) -> Result<Vec<u8>, FrameError> {
        Ok(answer(&self.0, message))
    }
}

/// Asks a service. It only sends operations that the service said it has.
pub struct Client<T> {
    transport: T,
    server: Hello,
    last_id: u64,
}

#[derive(Debug, thiserror::Error)]
pub enum ClientError {
    #[error(transparent)]
    Refused(#[from] Refusal),
    #[error("the service speaks protocol {0}, and this program {PROTOCOL}")]
    UnsupportedProtocol(Protocol),
    #[error("the service has no operation `{0}`")]
    NotOffered(&'static str),
    #[error("the reply does not belong to the request")]
    OtherReply,
    #[error("the reply cannot be read: {0}")]
    Malformed(#[from] serde_json::Error),
    /// The service has a later version of this document. Its other answers can still be read.
    #[error("the answer cannot be used: {0}")]
    UnsupportedDocument(#[source] DocumentError),
    #[error("the connection failed: {0}")]
    Connection(#[from] FrameError),
}

impl From<DocumentError> for ClientError {
    fn from(error: DocumentError) -> Self {
        match error {
            DocumentError::Invalid(error) => Self::Malformed(error),
            error => Self::UnsupportedDocument(error),
        }
    }
}

impl<T: Transport> Client<T> {
    /// Agrees with the service on the protocol.
    pub fn connect(mut transport: T) -> Result<Self, ClientError> {
        let server = ask(&mut transport, 0, &Request::Hello)?;
        Ok(Self {
            transport,
            server,
            last_id: 0,
        })
    }

    pub fn server(&self) -> &Hello {
        &self.server
    }

    pub fn status(&mut self) -> Result<Status, ClientError> {
        self.document(&Request::Status)
    }

    /// The record of an operation, or `None` if there is none with this ID.
    pub fn operation_record(&mut self, id: &OperationId) -> Result<Option<Record>, ClientError> {
        self.optional(&Request::OperationRecord { id: id.clone() })
    }

    /// The newest operations, or the newest of those before one.
    pub fn history(&mut self, before: Option<&OperationId>) -> Result<History, ClientError> {
        self.document(&Request::History {
            before: before.cloned(),
        })
    }

    /// What became of an operation, or `None` if the caller can see none with this ID.
    pub fn diagnosis(&mut self, id: &OperationId) -> Result<Option<Diagnosis>, ClientError> {
        self.optional(&Request::Diagnosis { id: id.clone() })
    }

    /// Asks for the plan of a change. It waits at the service for a yes, and changes nothing.
    pub fn preview_packages(&mut self, change: PackageChange) -> Result<Plan, ClientError> {
        self.document(&Request::PreviewPackages(change))
    }

    pub fn waiting_plan(&mut self, fingerprint: &Digest) -> Result<Option<Plan>, ClientError> {
        self.optional(&Request::WaitingPlan {
            fingerprint: fingerprint.clone(),
        })
    }

    /// Says yes to a waiting plan, and waits for its end. If the connection is lost, the operation
    /// goes on, and [`Client::history`] has it.
    pub fn approve(&mut self, consent: Consent) -> Result<Diagnosis, ClientError> {
        self.document(&Request::Approve(consent))
    }

    pub fn reconcile(&mut self, looked: Reconciliation) -> Result<Diagnosis, ClientError> {
        self.document(&Request::Reconcile(looked))
    }

    fn document<A: Document>(&mut self, request: &Request) -> Result<A, ClientError> {
        let answer = self.request(request)?;
        Ok(from_value(answer)?)
    }

    fn optional<A: Document>(&mut self, request: &Request) -> Result<Option<A>, ClientError> {
        let answer: Option<Value> = self.request(request)?;
        Ok(answer.map(from_value).transpose()?)
    }

    fn request<A: DeserializeOwned>(&mut self, request: &Request) -> Result<A, ClientError> {
        let name = request.name();
        if !self.server.operations.iter().any(|offered| offered == name) {
            return Err(ClientError::NotOffered(name));
        }
        self.last_id += 1;
        ask(&mut self.transport, self.last_id, request)
    }
}

fn ask<A: DeserializeOwned>(
    transport: &mut impl Transport,
    id: u64,
    request: &Request,
) -> Result<A, ClientError> {
    let reply = transport.exchange(&request.encode(id)?)?;
    // The rest of a message of another major version can look different.
    let Version { protocol } = serde_json::from_slice(&reply)?;
    if protocol.major != PROTOCOL.major {
        return Err(ClientError::UnsupportedProtocol(protocol));
    }
    let reply: ReplyMessage = serde_json::from_slice(&reply)?;
    match reply.result {
        // Without a number it is about a message that could not be read, such as this one.
        Reply::Error(refusal) if reply.id.is_none_or(|of| of == id) => Err(refusal.into()),
        Reply::Answer(answer) if reply.id == Some(id) => Ok(serde_json::from_value(answer)?),
        Reply::Answer(_) | Reply::Error(_) => Err(ClientError::OtherReply),
    }
}
