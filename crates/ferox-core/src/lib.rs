//! What every Ferox crate shares. It depends on no other crate of Ferox.
//!
//! [`Status::read`] says what the running system is made of and changes nothing. Each part of the
//! answer is a [`Fact`]: known, not there, or unknown with a reason.
//!
//! A change takes a longer way. A [`Proposal`] is frozen into a [`Plan`], which has a fingerprint
//! and is only in memory. A person's yes makes an [`Approval`] of it, for one use and a limited
//! time. [`Operations::begin`] takes the locks, looks at the system again and writes the
//! [`Record`]; before that, nothing is written. [`Operation::start`] looks once more. The operation
//! ends with what was observed, and one without such an end freezes its root until somebody has
//! looked at it ([`Operations::reconcile`]).
//!
//! Another program is used only through an interface that Ferox has looked at. A
//! [`CompatibilityManifest`] pins both sides by their digests, [`negotiate`] says which surfaces of
//! an [`InterfaceDescriptor`] fit, and [`check_statement`] compares a signed decision with what is
//! installed. None of these allows a change: that still takes a plan and an approval.
//!
//! What leaves the process as JSON is a [`Document`] with a kind and a schema version, and free
//! text from other programs passes through [`Redacted`] first.

mod approval;
mod compatibility_manifest;
mod digest;
mod document;
mod identifier;
mod inventory_rejoin;
mod journal;
mod lock;
mod operation;
mod plan;
mod record;
mod redact;
mod signed_interface_pin;
mod status;
mod surface_negotiation;

pub use approval::{Approval, ApprovalError, Facts, MAX_VALIDITY, NotAuthorized};
pub use compatibility_manifest::{CompatibilityManifest, Pin, ProviderPin, Surface, Unresolved};
pub use digest::{Digest, DigestError, canonical_json};
pub use document::{Document, DocumentError, from_json, from_value, to_json};
pub use identifier::{
    CheckpointId, Generation, IdentifierError, InstallationId, OperationId, PackageName,
    PolicyRevision, ProviderName, RequestId, RootId, ServiceName, SnapshotId, SourceName,
};
pub use inventory_rejoin::{
    Comparison, Difference, InstallReason, Inventory, PackageRecord, compare_inventories,
};
pub use jiff::Timestamp;
pub use journal::{Journal, JournalError, OPERATIONS_DIRECTORY};
pub use lock::{LOCKS_DIRECTORY, NativeLock};
pub use operation::{Applying, BeginError, Operation, Operations};
pub use plan::{Actor, Effect, EffectKind, Plan, PlanError, Proposal, Provider, Source, Target};
pub use record::{Completion, Event, Outcome, Record, State};
pub use redact::Redacted;
pub use signed_interface_pin::{
    Compatible, Installed, PinError, Role, SignatureCheck, SignedStatement, Statement,
    check_statement,
};
pub use status::{
    Component, Fact, Firmware, Image, ImageBuild, ImageOrigin, Kernel, OPTIONAL_COMPONENTS, Status,
    Storage,
};
pub use surface_negotiation::{
    ApiVersion, Hold, InterfaceDescriptor, Negotiation, Requirement, SurfaceOffer, negotiate,
};
