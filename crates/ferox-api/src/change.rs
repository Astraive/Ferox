use std::collections::BTreeSet;

use ferox_core::{Digest, EffectKind, OperationId, PackageName, Redacted, RootId};
use serde::{Deserialize, Serialize};

/// Packages that someone wants to come or go on one root. It only says what is wanted: the
/// provider of the root finds out what has to happen for it, and nothing in it is a command, an
/// option or a path.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct PackageChange {
    pub root: RootId,
    pub install: BTreeSet<PackageName>,
    pub remove: BTreeSet<PackageName>,
}

/// A yes to one plan that the server has shown. It names the plan and the kinds of effects, and
/// nothing about who says yes: the server knows that from the connection.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Consent {
    pub fingerprint: Digest,
    pub scope: BTreeSet<EffectKind>,
}

/// Gives back the root that an operation left uncertain, after somebody has looked at it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Reconciliation {
    pub operation: OperationId,
    /// What the person saw or did.
    pub note: Redacted,
}
