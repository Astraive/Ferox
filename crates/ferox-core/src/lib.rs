//! What every Ferox crate shares. It depends on no other crate of Ferox.
//!
//! [`Status::read`] says what the running system is made of and changes nothing. Each part of the
//! answer is a [`Fact`]: known, not there, or unknown with a reason. What leaves the process as
//! JSON is a [`Document`] with a kind and a schema version, and free text from other programs
//! passes through [`Redacted`] first.

mod document;
mod redact;
mod status;

pub use document::{Document, DocumentError, from_json, to_json};
pub use redact::Redacted;
pub use status::{
    Component, Fact, Firmware, Image, ImageBuild, ImageOrigin, Kernel, OPTIONAL_COMPONENTS, Status,
    Storage,
};
