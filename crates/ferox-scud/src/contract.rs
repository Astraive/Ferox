//! What the host and a provider of packages say to each other about one update.
//!
//! Every answer names the request that it belongs to and the machine and root that it is about, so
//! that nothing has to be guessed from the order in which answers come. A field that the host does
//! not know is a note and changes nothing; an extension that a reader has to understand is named in
//! `mandatory`.

use std::collections::BTreeSet;

use ferox_core::{Digest, InstallationId, ProviderName, Redacted, RequestId, RootId};
use serde::{Deserialize, Serialize};
use serde_json::Value;

/// The versions of this contract that the host speaks.
pub const VERSIONS: Versions = Versions { from: 1, to: 1 };

/// All versions from one to another, with both.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Versions {
    pub from: u16,
    pub to: u16,
}

impl Versions {
    /// The highest version that both have.
    pub fn shared(self, other: Self) -> Option<u16> {
        let version = self.to.min(other.to);
        (version >= self.from.max(other.from)).then_some(version)
    }
}

/// One root of one machine.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Scope {
    pub installation: InstallationId,
    pub root: RootId,
}

/// What the packages of the root should become.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase", deny_unknown_fields)]
pub enum Change {
    Install { package: String },
    Remove { package: String },
    Update,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "message", rename_all = "camelCase", deny_unknown_fields)]
pub enum ToProvider {
    Hello {
        versions: Versions,
    },
    /// Asks what a change would do. Nothing changes.
    Preview {
        version: u16,
        request: RequestId,
        /// The plan of the host that this is a part of.
        plan: Digest,
        scope: Scope,
        change: Change,
    },
    /// Says that the host has approved exactly this plan of the provider.
    #[serde(rename_all = "camelCase")]
    Apply {
        version: u16,
        request: RequestId,
        plan: Digest,
        scope: Scope,
        provider_plan: String,
    },
    /// Asks to give up one request, if it is not too late.
    Cancel {
        version: u16,
        request: RequestId,
    },
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "message", rename_all = "camelCase")]
pub enum FromProvider {
    Hello {
        provider: ProviderName,
        versions: Versions,
        capabilities: BTreeSet<String>,
    },
    #[serde(rename_all = "camelCase")]
    Previewed {
        request: RequestId,
        scope: Scope,
        /// The provider's own name for what it would do. It means nothing to the host, and comes
        /// back unchanged in `apply`.
        provider_plan: String,
    },
    /// For people. It decides nothing, whatever it says.
    Progress { request: RequestId, percent: u8 },
    /// The provider has come to the end of a change, and says what it thinks came of it.
    Acknowledged {
        request: RequestId,
        scope: Scope,
        result: Claim,
    },
    /// The provider gave the request up before it changed anything.
    Cancelled { request: RequestId, scope: Scope },
    Failed {
        request: RequestId,
        scope: Scope,
        category: String,
        detail: Redacted,
    },
}

/// What a provider says about its own work. The host looks for itself.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Claim {
    Committed,
    Unchanged,
    Partial,
}

/// One message of a provider with everything that is not part of this version.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Received {
    pub message: FromProvider,
    /// Fields that the host does not know, by name.
    pub notes: BTreeSet<String>,
    /// Extensions that the provider says a reader has to understand. Ferox knows none yet.
    pub mandatory: BTreeSet<String>,
}

impl Received {
    pub fn read(message: &Value) -> Result<Self, serde_json::Error> {
        let mandatory = match message.get("mandatory") {
            Some(names) => serde_json::from_value(names.clone())?,
            None => BTreeSet::new(),
        };
        let read: FromProvider = serde_json::from_value(message.clone())?;
        let known = serde_json::to_value(&read)?;
        let names = message
            .as_object()
            .into_iter()
            .flat_map(|fields| fields.keys());
        let notes = names
            .filter(|name| *name != "mandatory" && known.get(name).is_none())
            .cloned()
            .collect();
        Ok(Self {
            message: read,
            notes,
            mandatory,
        })
    }
}

/// Why a provider could not do something, in a closed list that the host knows how to go on from.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Failure {
    /// As the provider wrote it.
    pub category: String,
    /// Whether this version of the host knows the category.
    pub is_known: bool,
    pub next: Next,
    pub scope: Scope,
    pub detail: Redacted,
}

/// What the host may do after a failure. None of these happens by itself.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Next {
    /// Nothing changed, and the reason can go away. A person can ask for the same again.
    AskAgainLater,
    /// Nothing changed. The system or the request has to change first, and then a new plan.
    PlanAgain,
    /// Nobody knows what changed. Look at the root before anything else.
    Look,
}

/// The categories of version 1, with the names that Scud has for them.
const CATEGORIES: [(&str, Next); 18] = [
    ("backend-busy", Next::AskAgainLater),
    ("backend-unavailable", Next::AskAgainLater),
    ("no-space-left", Next::AskAgainLater),
    ("source-timeout", Next::AskAgainLater),
    ("source-unavailable", Next::AskAgainLater),
    ("invalid-selector", Next::PlanAgain),
    ("missing-capability", Next::PlanAgain),
    ("not-applied", Next::PlanAgain),
    ("package-ambiguous", Next::PlanAgain),
    ("package-not-found", Next::PlanAgain),
    ("package-not-installed", Next::PlanAgain),
    ("permission-denied", Next::PlanAgain),
    ("plan-blocked", Next::PlanAgain),
    ("stale-plan", Next::PlanAgain),
    ("target-not-configured", Next::PlanAgain),
    ("needs-repair", Next::Look),
    ("operation-unresolved", Next::Look),
    ("partial-change", Next::Look),
];

impl Failure {
    /// A category that this version does not know can mean anything, also that something changed.
    /// So the host never tries the same again because of one.
    pub fn new(category: String, scope: Scope, detail: Redacted) -> Self {
        let known = CATEGORIES.iter().find(|(name, _)| *name == category);
        Self {
            is_known: known.is_some(),
            next: known.map_or(Next::Look, |(_, next)| *next),
            category,
            scope,
            detail,
        }
    }
}
