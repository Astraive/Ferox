use std::{
    collections::BTreeSet,
    io,
    path::PathBuf,
    time::{Duration, Instant},
};

use jiff::Timestamp;

use crate::{
    Actor, Approval, CheckpointId, Effect, Facts, Journal, JournalError, LOCKS_DIRECTORY,
    MAX_VALIDITY, NativeLock, NotAuthorized, OPERATIONS_DIRECTORY, OperationId, Outcome, Plan,
    Record, Redacted, RootId, State,
    lock::{RootLock, first_held, wait_for},
};

/// The one way to begin a change of a system.
#[derive(Debug, Clone)]
pub struct Operations {
    journal: Journal,
    locks: PathBuf,
}

/// Why an operation did not begin, did not start, or was not reconciled. The system was not changed.
///
/// No record was made either, except after [`BeginError::Journal`]: a write that failed at its last
/// step can have left one. Then the root is frozen, like after a crash.
#[derive(Debug, thiserror::Error)]
pub enum BeginError {
    #[error(transparent)]
    NotAuthorized(#[from] NotAuthorized),
    #[error("another operation of Ferox works on `{0}`")]
    Busy(RootId),
    #[error("{} is held by another program", .0.display())]
    NativeBusy(PathBuf),
    #[error(
        "operation {operation} left `{root}` in a state that nobody has looked at; repair it first"
    )]
    Frozen {
        root: RootId,
        operation: OperationId,
    },
    #[error("operation {0} left nothing uncertain, or has no record")]
    NotFrozen(OperationId),
    #[error("the records of earlier operations cannot be used: {0}")]
    Journal(#[from] JournalError),
    #[error("a lock cannot be used: {0}")]
    Lock(#[source] io::Error),
    #[error("the system cannot be looked at: {0}")]
    Observation(Redacted),
}

/// An approved operation that holds its root and has changed nothing. It has to be started or
/// abandoned. Dropped, or lost with its process, it leaves the root frozen.
#[derive(Debug)]
#[must_use = "a dropped operation leaves its root frozen: start or abandon it"]
pub struct Operation {
    journal: Journal,
    native_locks: Vec<NativeLock>,
    record: Record,
    _lock: RootLock,
}

/// An operation whose provider may have begun. Dropped, or lost with its process, it leaves the
/// root frozen.
#[derive(Debug)]
#[must_use = "a dropped operation leaves its root frozen: finish it"]
pub struct Applying(Operation);

impl Operations {
    /// Creates nothing. Changes of the same system have to use the same two directories.
    pub fn new(journal: Journal, locks: impl Into<PathBuf>) -> Self {
        Self {
            journal,
            locks: locks.into(),
        }
    }

    pub fn of_this_system() -> Self {
        Self::new(Journal::new(OPERATIONS_DIRECTORY), LOCKS_DIRECTORY)
    }

    pub fn journal(&self) -> &Journal {
        &self.journal
    }

    /// Takes the locks, looks at the system again and records the approval, in this order. Only
    /// after that may a checkpoint be taken and the provider begin.
    ///
    /// `observe` is called when nobody else can begin a change any more. It has to look at the
    /// system itself, not at what the plan was made from. `native_locks` are those that the
    /// provider will need; one that is held after the look ends it. `patience` limits the wait for
    /// all locks together. No approval outlasts a day of it, so more counts as a day.
    pub fn begin(
        &self,
        plan: &Plan,
        approval: &Approval,
        native_locks: &[NativeLock],
        patience: Duration,
        observe: impl FnOnce() -> Result<Facts, Redacted>,
    ) -> Result<Operation, BeginError> {
        // Before the first write, which is the file of the lock.
        approval.check(plan, Timestamp::now())?;
        let root = &plan.proposal().target.root;
        let lock = self.hold(root, native_locks, patience)?;
        for record in self.journal.records()? {
            let record = record?;
            if record.operation() == approval.operation() {
                return Err(NotAuthorized::Used(approval.operation().clone()).into());
            }
            if record.root() == root && !record.is_settled() {
                return Err(BeginError::Frozen {
                    root: root.clone(),
                    operation: record.operation().clone(),
                });
            }
        }
        let now = look(plan, approval, native_locks, observe)?;
        let record = Record::new(plan.clone(), approval.clone(), now);
        self.journal.create(&record)?;
        Ok(Operation {
            journal: self.journal.clone(),
            native_locks: native_locks.to_vec(),
            record,
            _lock: lock,
        })
    }

    /// Records that `by` looked at the root that operation `id` left uncertain, and gives the root
    /// back. It changes nothing else and continues nothing: a repair or another try is a new plan
    /// with a new approval.
    ///
    /// `observe` gets the record, and finds out which of its effects are there now. The locks are
    /// those of [`Operations::begin`], so an operation that still runs ends this with "busy".
    pub fn reconcile(
        &self,
        id: &OperationId,
        by: Actor,
        note: Redacted,
        native_locks: &[NativeLock],
        patience: Duration,
        observe: impl FnOnce(&Record) -> Result<BTreeSet<Effect>, Redacted>,
    ) -> Result<Record, BeginError> {
        let frozen = || match self.journal.record(id)? {
            Some(record) if !record.is_settled() => Ok(record),
            _ => Err(BeginError::NotFrozen(id.clone())),
        };
        let _lock = self.hold(frozen()?.root(), native_locks, patience)?;
        // It can have come to its end while this waited.
        let mut record = frozen()?;
        let observed = observe(&record).map_err(BeginError::Observation)?;
        all_free(native_locks)?;
        let state = State::Reconciled { by, observed, note };
        record.add(state, Timestamp::now());
        self.journal.replace(&record)?;
        Ok(record)
    }

    fn hold(
        &self,
        root: &RootId,
        native_locks: &[NativeLock],
        patience: Duration,
    ) -> Result<RootLock, BeginError> {
        let deadline = Instant::now() + patience.min(MAX_VALIDITY);
        let lock = RootLock::acquire(&self.locks, root, deadline)
            .map_err(BeginError::Lock)?
            .ok_or_else(|| BeginError::Busy(root.clone()))?;
        match wait_for(native_locks, deadline).map_err(BeginError::Lock)? {
            Some(held) => Err(BeginError::NativeBusy(held)),
            None => Ok(lock),
        }
    }
}

/// Looks at the system, and whether the approval still holds after that.
fn look(
    plan: &Plan,
    approval: &Approval,
    native_locks: &[NativeLock],
    observe: impl FnOnce() -> Result<Facts, Redacted>,
) -> Result<Timestamp, BeginError> {
    let facts = observe().map_err(BeginError::Observation)?;
    // The facts could come from the middle of someone else's change that began since.
    all_free(native_locks)?;
    approval.check_facts(plan, &facts)?;
    // Waiting and looking take time.
    let now = Timestamp::now();
    approval.check(plan, now)?;
    Ok(now)
}

fn all_free(native_locks: &[NativeLock]) -> Result<(), BeginError> {
    match first_held(native_locks).map_err(BeginError::Lock)? {
        Some(held) => Err(BeginError::NativeBusy(held)),
        None => Ok(()),
    }
}

impl Operation {
    pub fn record(&self) -> &Record {
        &self.record
    }

    /// Looks once more, and records that the provider is about to begin and what a way back would
    /// use. Call it after the checkpoint and before the first change.
    ///
    /// `observe` is the same look as in [`Operations::begin`]: someone may have changed the system
    /// while the checkpoint was made. If so, the operation ends here as unchanged, and its approval
    /// is used. After this, the provider takes its own lock, and has to compare the generation with
    /// the plan under it before it changes anything. Nobody else can close that last gap.
    pub fn start(
        mut self,
        checkpoint: Option<CheckpointId>,
        observe: impl FnOnce() -> Result<Facts, Redacted>,
    ) -> Result<Applying, BeginError> {
        let (plan, approval) = (self.record.plan(), self.record.approval());
        if let Err(error) = look(plan, approval, &self.native_locks, observe) {
            self.abandon(error.to_string().into())?;
            return Err(error);
        }
        self.add(State::Applying { checkpoint })?;
        Ok(Applying(self))
    }

    /// Ends an operation before the provider began, with the reason.
    pub fn abandon(self, reason: Redacted) -> Result<Outcome, JournalError> {
        self.end(BTreeSet::new(), Some(reason))
    }

    fn end(
        mut self,
        observed: BTreeSet<Effect>,
        message: Option<Redacted>,
    ) -> Result<Outcome, JournalError> {
        let outcome = self.record.judge(observed, message);
        self.add(State::Finished {
            outcome: outcome.clone(),
        })?;
        Ok(outcome)
    }

    fn add(&mut self, state: State) -> Result<(), JournalError> {
        self.record.add(state, Timestamp::now());
        self.journal.replace(&self.record)
    }
}

impl Applying {
    pub fn record(&self) -> &Record {
        self.0.record()
    }

    /// Records what a fresh look at the system found, and gives the root back. The provider's own
    /// word is no observation. After an error the root stays frozen.
    pub fn finish(
        self,
        observed: BTreeSet<Effect>,
        message: Option<Redacted>,
    ) -> Result<Outcome, JournalError> {
        self.0.end(observed, message)
    }
}
