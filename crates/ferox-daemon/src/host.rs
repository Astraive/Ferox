use std::{
    collections::BTreeSet,
    sync::{Mutex, MutexGuard, PoisonError, RwLock, RwLockWriteGuard},
    time::{Duration, Instant},
};

use ferox_api::{ErrorCode, PackageChange, Refusal};
use ferox_core::{
    Actor, Approval, BeginError, Digest, Facts, Journal, JournalError, OperationId, Operations,
    Plan, Proposal, Record, Redacted, RootId, Status,
};
use ferox_security::{Caller, Host, Policy};

use crate::{
    provider::{Provider, Providers, Seen},
    waiting::{Full, Waiting},
};

/// How long an operation waits for the locks of others.
const PATIENCE: Duration = Duration::from_secs(10);

/// This system, with the providers of its roots.
pub struct System {
    operations: Operations,
    providers: Providers,
    policy: Policy,
    waiting: Mutex<Waiting>,
    /// Read by everything that changes the system, written by the end of the daemon.
    changing: RwLock<()>,
}

impl System {
    pub fn new(operations: Operations, providers: Providers, policy: Policy) -> Self {
        Self {
            operations,
            providers,
            policy,
            waiting: Mutex::default(),
            changing: RwLock::new(()),
        }
    }

    /// What an earlier daemon or a crash left, in words for the log. Nothing is repaired,
    /// continued or repeated here: each of these roots waits for a person.
    pub fn uncertain(&self) -> Vec<String> {
        let records = match self.operations.journal().records() {
            Ok(records) => records,
            Err(error) => return vec![format!("no change is possible: {error}")],
        };
        records
            .iter()
            .filter_map(|record| match record {
                Ok(record) if record.is_settled() => None,
                Ok(record) => Some(format!(
                    "operation {} left `{}` uncertain; look at it, and then use `feroxctl reconcile`",
                    record.operation(),
                    record.root()
                )),
                Err(error) => Some(format!("no change is possible: {error}")),
            })
            .collect()
    }

    /// Waits for the operations that have begun. None begins while the answer is held.
    pub fn stop(&self) -> RwLockWriteGuard<'_, ()> {
        self.changing
            .write()
            .unwrap_or_else(PoisonError::into_inner)
    }

    fn waiting(&self) -> MutexGuard<'_, Waiting> {
        self.waiting.lock().unwrap_or_else(PoisonError::into_inner)
    }

    fn provider(&self, root: &RootId) -> Result<&dyn Provider, Refusal> {
        self.providers.get(root).ok_or_else(|| {
            let message = format!("this feroxd changes no root with the name `{root}`");
            Refusal::new(ErrorCode::Failed, message)
        })
    }

    fn work(&self, plan: &Plan, approval: &Approval) -> Result<Record, Refusal> {
        let _changing = self.changing.read().unwrap_or_else(PoisonError::into_inner);
        let provider = self.provider(&plan.proposal().target.root)?;
        let locks = provider.native_locks();
        let look = || provider.look().map(|seen| facts(&seen));
        let operation = self
            .operations
            .begin(plan, approval, &locks, PATIENCE, look)
            .map_err(refused)?;
        let id = operation.record().operation().clone();
        let before = match provider.look() {
            Ok(before) => before,
            Err(error) => {
                operation.abandon(error.clone()).map_err(unusable)?;
                return Err(Refusal::new(ErrorCode::Failed, error));
            }
        };
        let operation = operation.start(None, look).map_err(refused)?;
        let done = provider.apply(plan);
        // Without a look nobody knows the end, so the root stays frozen.
        let after = provider.look().map_err(|error| {
            let message = format!("nobody can say how operation {id} ended: {error}");
            Refusal::new(ErrorCode::Failed, message)
        })?;
        operation
            .finish(before.changes_to(&after), done.err())
            .map_err(unusable)?;
        self.record(&id)
    }

    fn record(&self, id: &OperationId) -> Result<Record, Refusal> {
        self.operations
            .journal()
            .record(id)
            .map_err(unusable)?
            .ok_or_else(|| Refusal::new(ErrorCode::Failed, format!("the record of {id} is gone")))
    }
}

/// What an approval is compared with, under the rules of this program.
fn facts(seen: &Seen) -> Facts {
    Facts {
        target: seen.target.clone(),
        provider: seen.provider.clone(),
        policy: Policy::revision(),
        source: seen.source.clone(),
    }
}

fn unusable(error: JournalError) -> Refusal {
    Refusal::new(ErrorCode::Failed, error.to_string())
}

fn refused(error: BeginError) -> Refusal {
    let code = match error {
        BeginError::Busy(_) | BeginError::NativeBusy(_) => ErrorCode::Busy,
        BeginError::NotAuthorized(_) => ErrorCode::Stale,
        _ => ErrorCode::Failed,
    };
    Refusal::new(code, error.to_string())
}

fn say(id: &OperationId, record: &Result<Record, Refusal>) {
    match record {
        Ok(record) => {
            let end = record.outcome().map(|outcome| outcome.completion);
            eprintln!(
                "feroxd: operation {id} on `{}` ended: {end:?}",
                record.root()
            );
        }
        Err(refusal) => eprintln!("feroxd: operation {id}: {refusal}"),
    }
}

impl Host for System {
    fn status(&self) -> Status {
        Status::read()
    }

    fn journal(&self) -> &Journal {
        self.operations.journal()
    }

    fn propose(&self, change: &PackageChange, requester: Actor) -> Result<Proposal, Refusal> {
        let provider = self.provider(&change.root)?;
        let failed = |error: Redacted| Refusal::new(ErrorCode::Failed, error);
        let seen = provider.look().map_err(failed)?;
        let wanted = provider.resolve(change, &seen).map_err(failed)?;
        let list = |names: &BTreeSet<_>| {
            let names: Vec<_> = names.iter().map(ToString::to_string).collect();
            names.join(", ")
        };
        let summary = match (change.install.is_empty(), change.remove.is_empty()) {
            (_, true) => format!("Install {}", list(&change.install)),
            (true, _) => format!("Remove {}", list(&change.remove)),
            _ => format!(
                "Install {} and remove {}",
                list(&change.install),
                list(&change.remove)
            ),
        };
        let facts = facts(&seen);
        Ok(Proposal {
            summary: summary.into(),
            requester,
            target: facts.target,
            provider: facts.provider,
            policy: Policy::revision(),
            source: facts.source,
            effects: wanted.effects,
            unknown_effects: wanted.unknown,
            limitations: wanted.limitations,
        })
    }

    fn keep(&self, plan: &Plan) -> Result<(), Refusal> {
        let is_privileged = match plan.proposal().requester {
            Actor::User { uid } => self.policy.is_administrator(Caller::new(uid)),
            _ => false,
        };
        self.waiting()
            .keep(plan.clone(), is_privileged, Instant::now())
            .map_err(|Full| {
                let message = "too many plans are waiting for a yes; try again later";
                Refusal::new(ErrorCode::Busy, message)
            })
    }

    fn waiting(&self, fingerprint: &Digest) -> Option<Plan> {
        self.waiting().find(fingerprint, Instant::now())
    }

    fn carry_out(&self, plan: &Plan, approval: &Approval) -> Result<Record, Refusal> {
        if !self.waiting().take(plan, Instant::now()) {
            let message = "this plan does not wait any more; ask for a new one";
            return Err(Refusal::new(ErrorCode::Stale, message));
        }
        let record = self.work(plan, approval);
        say(approval.operation(), &record);
        // Nothing has begun, so the same plan can be said yes to again.
        if matches!(&record, Err(refusal) if refusal.code == ErrorCode::Busy) {
            self.keep(plan)?;
        }
        record
    }

    fn reconcile(&self, id: &OperationId, by: Actor, note: Redacted) -> Result<Record, Refusal> {
        let _changing = self.changing.read().unwrap_or_else(PoisonError::into_inner);
        let not_frozen = || refused(BeginError::NotFrozen(id.clone()));
        let record = self.operations.journal().record(id).map_err(unusable)?;
        let root = record.ok_or_else(not_frozen)?.root().clone();
        let provider = self.provider(&root)?;
        let locks = provider.native_locks();
        self.operations
            .reconcile(id, by, note, &locks, PATIENCE, |record| {
                Ok(provider.look()?.effects_of(record.plan()))
            })
            .map_err(refused)
    }
}
