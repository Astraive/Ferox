//! The local protocol between a Ferox client and whoever answers it.
//!
//! A [`Client`] sends typed requests over a [`Transport`] and gets typed answers. Whoever answers
//! implements [`Service`]; [`answer`] turns one message into its reply, and [`serve`] does so for a
//! whole connection. [`Local`] joins both in one process, so that what only reads also works
//! without a daemon.
//!
//! Every operation here only reads. Nothing in this crate opens a socket, decides who may ask, or
//! changes a system. Whoever serves a connection has to know its caller first.

mod client;
mod frame;
mod message;
mod service;

pub use client::{Client, ClientError, Local, Stream, Transport};
pub use frame::{FrameError, MAX_MESSAGE_BYTES, read_frame, write_frame};
pub use message::{ErrorCode, Hello, PROTOCOL, Protocol, Refusal};
pub use service::{Service, answer, serve};
