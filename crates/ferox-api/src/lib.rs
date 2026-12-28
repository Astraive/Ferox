//! The local protocol between a Ferox client and whoever answers it.
//!
//! A [`Client`] sends typed requests over a [`Transport`] and gets typed answers. Whoever answers
//! implements [`Service`]; [`answer`] turns one message into its reply, and [`serve`] does so for a
//! whole connection. [`Local`] joins both in one process, so that what only reads also works
//! without a daemon.
//!
//! A request to change something is a [`PackageChange`], which only gets a plan as its answer. The
//! plan is carried out by a [`Consent`] to its fingerprint. Nothing in this crate opens a socket,
//! decides who may ask, or changes a system. Whoever serves a connection has to know its caller
//! first.

mod change;
mod client;
mod frame;
mod history;
mod message;
mod service;

pub use change::{Consent, PackageChange, Reconciliation};
pub use client::{Client, ClientError, Local, Stream, Transport};
pub use frame::{FrameError, MAX_MESSAGE_BYTES, read_frame, write_frame};
pub use history::{Diagnosis, Entry, History, MAX_ENTRIES, NextStep, ShownEffect, Stage};
pub use message::{ErrorCode, Hello, PROTOCOL, Protocol, Refusal};
pub use service::{Service, answer, refuse, serve};

/// Where the daemon of a Ferox system listens.
pub const SOCKET: &str = "/run/ferox/feroxd.sock";
