//! The typed connection to Scud. Nothing else in Ferox starts Scud or reads what it prints.
//!
//! Ferox only uses a build of Scud that it was compared with. A [`Connection`] is opened with that
//! decision, looks at the program again before each use, and has a typed client for each surface
//! that [`REQUIREMENTS`] admits, and none for the others. Scud keeps its solver, its adapters and
//! its receipts: what it answers is one side of a comparison, never a permission.
//!
//! The [messages](contract) of the coordination say the same for any provider, so that a recorded
//! one can stand in for a program.

mod connection;
mod consumer;
pub mod contract;
mod envelope;
mod native;
mod pin_validity;
mod process;

pub use connection::{
    Connection, IsolatedRoot, Pinned, Preview, Program, Receipt, ReceiptOutcome, ReceiptPlan,
    UseError,
};
pub use consumer::REQUIREMENTS;
pub use envelope::{Diagnostic, Envelope, EnvelopeError, Target};
pub use native::pacman_inventory;
pub use pin_validity::{Admissions, Authority, Stop, TrustedTime};
