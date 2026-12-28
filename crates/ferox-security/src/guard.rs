use std::time::Duration;

use ferox_api::{
    Consent, Diagnosis, ErrorCode, History, MAX_ENTRIES, PackageChange, Reconciliation, Refusal,
    Service,
};
use ferox_core::{
    Actor, Approval, Digest, Journal, OperationId, Plan, Proposal, Record, Redacted, Status,
    Timestamp,
};

use crate::{Caller, Policy, diagnose, diagnosis::entry, shown};

/// How long a yes counts. It is used at once, so this only has to outlast the wait for locks.
const VALIDITY: Duration = Duration::from_secs(5 * 60);

/// What the daemon can do. Only a [`Guard`] calls it, after it has decided that its caller may.
pub trait Host {
    fn status(&self) -> Status;
    fn journal(&self) -> &Journal;
    /// What a change would do, asked for by `requester` under the rules of [`Policy::revision`].
    fn propose(&self, change: &PackageChange, requester: Actor) -> Result<Proposal, Refusal>;
    /// Keeps a plan until somebody says yes to it.
    fn keep(&self, plan: &Plan) -> Result<(), Refusal>;
    fn waiting(&self, fingerprint: &Digest) -> Option<Plan>;
    /// Carries out a plan that waited, and returns the record of its end. A plan is carried out
    /// once, whoever asks and however it ends.
    fn carry_out(&self, plan: &Plan, approval: &Approval) -> Result<Record, Refusal>;
    fn reconcile(&self, id: &OperationId, by: Actor, note: Redacted) -> Result<Record, Refusal>;
}

/// The service that one caller gets: what the [`Policy`] allows this caller, and nothing else.
pub struct Guard<'h, H> {
    policy: &'h Policy,
    caller: Caller,
    host: &'h H,
}

impl<'h, H: Host> Guard<'h, H> {
    pub fn new(policy: &'h Policy, caller: Caller, host: &'h H) -> Self {
        Self {
            policy,
            caller,
            host,
        }
    }

    /// A plan of somebody else is not there for an ordinary user.
    fn visible_plan(&self, fingerprint: &Digest) -> Option<Plan> {
        self.host.waiting(fingerprint).filter(|plan| {
            self.policy.is_administrator(self.caller)
                || plan.proposal().requester == self.caller.actor()
        })
    }
}

fn failed(error: impl ToString) -> Refusal {
    Refusal::new(ErrorCode::Failed, shown(&error.to_string()))
}

fn hide(refusal: Refusal) -> Refusal {
    Refusal::new(refusal.code, shown(refusal.message.as_str()))
}

impl<H: Host> Service for Guard<'_, H> {
    fn status(&self) -> Result<Status, Refusal> {
        Ok(self.host.status())
    }

    fn operation_record(&self, id: &OperationId) -> Result<Option<Record>, Refusal> {
        self.policy
            .only_administrator(self.caller, "read a whole record")?;
        self.host.journal().record(id).map_err(failed)
    }

    fn history(&self, before: Option<&OperationId>) -> Result<History, Refusal> {
        let mut history = History {
            entries: Vec::new(),
            more: false,
            damaged: Vec::new(),
            hidden: 0,
        };
        for record in self.host.journal().records().map_err(failed)?.iter().rev() {
            match record {
                Err(error) => history.damaged.push(shown(&error.to_string())),
                Ok(record) if !self.policy.may_see(self.caller, record) => history.hidden += 1,
                Ok(record) if before.is_some_and(|before| record.operation() >= before) => {}
                Ok(_) if history.entries.len() == MAX_ENTRIES => history.more = true,
                Ok(record) => history.entries.push(entry(record)),
            }
        }
        // Each is a file that somebody has to look at, so the first ones are enough.
        history.damaged.truncate(MAX_ENTRIES);
        Ok(history)
    }

    fn diagnosis(&self, id: &OperationId) -> Result<Option<Diagnosis>, Refusal> {
        let record = self.host.journal().record(id).map_err(failed)?;
        Ok(record
            .filter(|record| self.policy.may_see(self.caller, record))
            .map(|record| diagnose(&record)))
    }

    fn preview_packages(&self, change: PackageChange) -> Result<Plan, Refusal> {
        Policy::may_ask(&change)?;
        let proposal = self
            .host
            .propose(&change, self.caller.actor())
            .map_err(hide)?;
        Policy::fits(self.caller, &change, &proposal)?;
        let plan = proposal.freeze().map_err(failed)?;
        self.host.keep(&plan)?;
        Ok(plan)
    }

    fn waiting_plan(&self, fingerprint: &Digest) -> Result<Option<Plan>, Refusal> {
        Ok(self.visible_plan(fingerprint))
    }

    fn approve(&self, consent: Consent) -> Result<Diagnosis, Refusal> {
        self.policy
            .only_administrator(self.caller, "say yes to a plan")?;
        let plan = self.visible_plan(&consent.fingerprint).ok_or_else(|| {
            let message = "no such plan is waiting for a yes; ask for a new one";
            Refusal::new(ErrorCode::Stale, message)
        })?;
        let now = Timestamp::now();
        let approval = plan
            .approve(self.caller.actor(), consent.scope, VALIDITY, now)
            .map_err(|error| Refusal::new(ErrorCode::NotAllowed, error.to_string()))?;
        let record = self.host.carry_out(&plan, &approval).map_err(hide)?;
        Ok(diagnose(&record))
    }

    fn reconcile(&self, looked: Reconciliation) -> Result<Diagnosis, Refusal> {
        self.policy
            .only_administrator(self.caller, "give a root back")?;
        let Reconciliation { operation, note } = looked;
        let record = self
            .host
            .reconcile(&operation, self.caller.actor(), note)
            .map_err(hide)?;
        Ok(diagnose(&record))
    }
}
