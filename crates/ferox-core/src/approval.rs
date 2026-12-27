use std::{collections::BTreeSet, io, time::Duration};

use jiff::Timestamp;
use serde::{Deserialize, Serialize};

use crate::{
    Actor, Digest, EffectKind, Generation, OperationId, Plan, PolicyRevision, Provider, Source,
    Target,
};

/// The longest time between a yes and the start of the work.
pub const MAX_VALIDITY: Duration = Duration::from_secs(24 * 60 * 60);

/// One person's yes to one exact plan, for one use.
///
/// The fingerprint binds everything in the plan, down to each effect, the source and the provider.
/// The operation ID makes the yes usable once: the record of the operation has the same. Whoever
/// takes the yes from the person makes this. Never take one from a message.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Approval {
    operation: OperationId,
    approver: Actor,
    fingerprint: Digest,
    target: Target,
    policy: PolicyRevision,
    /// The kinds of effects that the person agreed to.
    scope: BTreeSet<EffectKind>,
    approved_at: Timestamp,
    expires_at: Timestamp,
}

#[derive(Debug, thiserror::Error)]
pub enum ApprovalError {
    #[error("the plan has effects that nobody can say exactly")]
    UnknownEffects,
    #[error("the plan has effects of the kind {0:?}, which were not agreed to")]
    OutsideScope(EffectKind),
    #[error("an approval is valid for more than nothing and at most 24 hours")]
    Validity,
    #[error("there is no random number for the operation ID: {0}")]
    Random(#[from] io::Error),
}

/// What is true now, looked up again right before the work starts.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Facts {
    pub target: Target,
    pub provider: Provider,
    pub policy: PolicyRevision,
    pub source: Option<Source>,
}

/// Why an approval does not allow the work. Each needs a new plan and a new approval.
#[derive(Debug, PartialEq, Eq, thiserror::Error)]
pub enum NotAuthorized {
    #[error("the approval belongs to another plan")]
    OtherPlan,
    #[error("the approval begins in the future; was the clock changed?")]
    NotYetValid,
    #[error("the approval expired at {0}")]
    Expired(Timestamp),
    #[error("operation {0} was started before; an approval counts once")]
    Used(OperationId),
    #[error("the root here is another one than the approved")]
    OtherRoot,
    #[error("the inventory changed from {approved} to {found}")]
    StaleInventory {
        approved: Generation,
        found: Generation,
    },
    #[error("the host policy changed since the plan was made")]
    ChangedPolicy,
    #[error("the source changed since the plan was made")]
    ChangedSource,
    #[error("the provider is another one, or no longer supports the contract of the plan")]
    UnsupportedProvider,
}

impl Plan {
    /// Records that `approver` agreed to the effects of the kinds in `scope`. It has to hold every
    /// kind in the plan, so that nobody agrees to one without having been asked for it.
    pub fn approve(
        &self,
        approver: Actor,
        scope: BTreeSet<EffectKind>,
        valid_for: Duration,
        now: Timestamp,
    ) -> Result<Approval, ApprovalError> {
        let proposal = self.proposal();
        if !proposal.unknown_effects.is_empty() {
            return Err(ApprovalError::UnknownEffects);
        }
        if let Some(effect) = proposal
            .effects
            .iter()
            .find(|effect| !scope.contains(&effect.kind))
        {
            return Err(ApprovalError::OutsideScope(effect.kind));
        }
        if valid_for.is_zero() || valid_for > MAX_VALIDITY {
            return Err(ApprovalError::Validity);
        }
        Ok(Approval {
            operation: OperationId::new(now)?,
            approver,
            fingerprint: self.fingerprint().clone(),
            target: proposal.target.clone(),
            policy: proposal.policy.clone(),
            scope,
            approved_at: now,
            expires_at: now
                .checked_add(valid_for)
                .map_err(|_| ApprovalError::Validity)?,
        })
    }
}

impl Approval {
    pub fn operation(&self) -> &OperationId {
        &self.operation
    }

    pub fn approver(&self) -> &Actor {
        &self.approver
    }

    pub fn approved_at(&self) -> Timestamp {
        self.approved_at
    }

    pub fn expires_at(&self) -> Timestamp {
        self.expires_at
    }

    /// Whether this approval was given for `plan`, whatever the time.
    pub(crate) fn is_for(&self, plan: &Plan) -> bool {
        let proposal = plan.proposal();
        self.fingerprint == *plan.fingerprint()
            && self.target == proposal.target
            && self.policy == proposal.policy
            && proposal
                .effects
                .iter()
                .all(|effect| self.scope.contains(&effect.kind))
    }

    /// What can be checked without a look at the system.
    pub(crate) fn check(&self, plan: &Plan, now: Timestamp) -> Result<(), NotAuthorized> {
        if !self.is_for(plan) || !plan.proposal().unknown_effects.is_empty() {
            Err(NotAuthorized::OtherPlan)
        } else if now < self.approved_at {
            Err(NotAuthorized::NotYetValid)
        } else if now >= self.expires_at {
            Err(NotAuthorized::Expired(self.expires_at))
        } else {
            Ok(())
        }
    }

    pub(crate) fn check_facts(&self, plan: &Plan, facts: &Facts) -> Result<(), NotAuthorized> {
        let proposal = plan.proposal();
        if facts.target.root != self.target.root {
            Err(NotAuthorized::OtherRoot)
        } else if facts.target.generation != self.target.generation {
            Err(NotAuthorized::StaleInventory {
                approved: self.target.generation.clone(),
                found: facts.target.generation.clone(),
            })
        } else if facts.policy != self.policy {
            Err(NotAuthorized::ChangedPolicy)
        } else if facts.source != proposal.source {
            Err(NotAuthorized::ChangedSource)
        } else if !facts.provider.supports(&proposal.provider) {
            Err(NotAuthorized::UnsupportedProvider)
        } else {
            Ok(())
        }
    }
}
