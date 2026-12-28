//! Which local caller may do what on a Ferox system, and what it may see.
//!
//! The daemon can do much, and its callers only what the [`Policy`] says. A [`Guard`] stands
//! between them: it is the one [`Service`](ferox_api::Service) that the daemon offers to a
//! connection, and the only code that calls the daemon's [`Host`]. Who the caller is comes from the
//! connection, never from a message.
//!
//! What a person reads about an operation is a [`Diagnosis`](ferox_api::Diagnosis), and
//! [`diagnose`] leaves secrets and the names of a person's files out of it.

mod diagnosis;
mod guard;
mod policy;
mod shown;

pub use diagnosis::diagnose;
pub use guard::{Guard, Host};
pub use policy::{Caller, Policy};
pub use shown::shown;
