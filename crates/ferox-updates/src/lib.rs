//! Updates of a Ferox host. The packages belong to a provider, and the update to Ferox.
//!
//! A [`Session`] is the host's side of the [contract](ferox_scud::contract) with a provider. It
//! holds which question belongs to which plan, and says what an answer means. It starts nothing and
//! stores nothing: [`settle`] ends the operation in the host's own records, and [`last_confirmed`]
//! reads them without any provider.

mod host_protocol;

pub use host_protocol::{
    Agreement, Confirmed, Ending, Held, Meaning, Session, last_confirmed, settle,
};
