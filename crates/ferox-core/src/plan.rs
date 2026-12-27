use std::collections::BTreeSet;

use serde::{Deserialize, Serialize};

use crate::{
    Digest, Document, Generation, PolicyRevision, ProviderName, Redacted, RootId, ServiceName,
    SnapshotId, SourceName,
};

/// Who asked for or approved something. Whoever takes the request finds this out, for example from
/// the socket. A message never says it about itself.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase", deny_unknown_fields)]
pub enum Actor {
    User { uid: u32 },
    Service { name: ServiceName },
}

/// One root in one state.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Target {
    pub root: RootId,
    pub generation: Generation,
}

/// Who applies the plan, and by which version of its contract with Ferox.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Provider {
    pub name: ProviderName,
    pub major: u16,
    pub minor: u16,
}

impl Provider {
    /// Whether this provider can apply what was planned with `planned`.
    pub(crate) fn supports(&self, planned: &Self) -> bool {
        self.name == planned.name && self.major == planned.major && self.minor >= planned.minor
    }
}

/// The trusted place that new content comes from, in one exact state.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Source {
    pub name: SourceName,
    pub snapshot: SnapshotId,
}

/// What an effect is about. An approval names the kinds that it allows, so that a yes to a package
/// is no yes to a restart.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum EffectKind {
    Download,
    Checkpoint,
    Package,
    /// Who wants a package, apart from whether it is installed.
    PackageIntent,
    File,
    Storage,
    Boot,
    Network,
    /// Installed content that begins to have an effect, such as an export or a new default.
    Activation,
    Service,
    Reboot,
}

/// One exact change of one thing: from a state to a state. `None` means that it is not there, so
/// an installation has no `before` and a removal no `after`.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Effect {
    pub kind: EffectKind,
    /// The changed thing in the words of its owner: a package, a path, a unit.
    pub subject: String,
    /// A version, digest or state.
    pub before: Option<String>,
    pub after: Option<String>,
}

impl Effect {
    fn check(&self) -> Result<(), PlanError> {
        let texts = [
            Some(&self.subject),
            self.before.as_ref(),
            self.after.as_ref(),
        ];
        let is_readable = texts
            .into_iter()
            .flatten()
            .all(|text| !text.is_empty() && !text.contains(char::is_control));
        // What a person approves has to be what is shown.
        if !is_readable {
            Err(PlanError::Unreadable)
        } else if self.before == self.after {
            Err(PlanError::NoChange(self.subject.clone()))
        } else {
            Ok(())
        }
    }
}

/// What someone wants to do to one root, before it is frozen. A request for several roots has a
/// proposal for each, because nothing can commit them together.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Proposal {
    pub summary: Redacted,
    pub requester: Actor,
    pub target: Target,
    pub provider: Provider,
    pub policy: PolicyRevision,
    /// `None` if nothing new comes to the system.
    pub source: Option<Source>,
    pub effects: BTreeSet<Effect>,
    /// What could happen as well and cannot be said exactly. A plan with any of these can be shown,
    /// and never approved.
    pub unknown_effects: Vec<Redacted>,
    /// What the person has to know before a yes, such as what no checkpoint covers.
    pub limitations: Vec<Redacted>,
}

/// A proposal that can no longer change, with the fingerprint of everything in it.
///
/// It is only in memory. Making, showing and dropping one writes nothing.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "Stored", rename_all = "camelCase")]
pub struct Plan {
    fingerprint: Digest,
    proposal: Proposal,
}

impl Document for Plan {
    const KIND: &'static str = "ferox-plan";
    const SCHEMA_VERSION: u32 = 1;
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Stored {
    fingerprint: Digest,
    proposal: Proposal,
}

impl TryFrom<Stored> for Plan {
    type Error = PlanError;

    fn try_from(stored: Stored) -> Result<Self, Self::Error> {
        let plan = stored.proposal.freeze()?;
        if plan.fingerprint == stored.fingerprint {
            Ok(plan)
        } else {
            Err(PlanError::OtherFingerprint)
        }
    }
}

#[derive(Debug, thiserror::Error)]
pub enum PlanError {
    #[error("the plan changes nothing")]
    NoEffects,
    #[error("the state of `{0}` before and after is the same")]
    NoChange(String),
    #[error("an effect has an empty text or one with control characters")]
    Unreadable,
    #[error("the plan does not match its fingerprint")]
    OtherFingerprint,
    #[error("the plan cannot be written as JSON: {0}")]
    Json(#[from] serde_json::Error),
}

impl Proposal {
    pub fn freeze(self) -> Result<Plan, PlanError> {
        if self.effects.is_empty() && self.unknown_effects.is_empty() {
            return Err(PlanError::NoEffects);
        }
        self.effects.iter().try_for_each(Effect::check)?;
        // The version is part of it: the same fields can mean something else in another one.
        let fingerprint = Digest::of_value(&(Plan::KIND, Plan::SCHEMA_VERSION, &self))?;
        Ok(Plan {
            fingerprint,
            proposal: self,
        })
    }
}

impl Plan {
    pub fn fingerprint(&self) -> &Digest {
        &self.fingerprint
    }

    pub fn proposal(&self) -> &Proposal {
        &self.proposal
    }
}
