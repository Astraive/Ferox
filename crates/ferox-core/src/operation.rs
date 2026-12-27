use std::{
    collections::BTreeSet,
    io,
    path::PathBuf,
    time::{Duration, Instant},
};

use jiff::Timestamp;

use crate::{
    Approval, CheckpointId, Effect, Facts, Journal, JournalError, LOCKS_DIRECTORY, NativeLock,
    NotAuthorized, OPERATIONS_DIRECTORY, OperationId, Outcome, Plan, Record, Redacted, RootId,
    State, lock::RootLock,
};

/// The one way to begin a change of a system.
#[derive(Debug, Clone)]
pub struct Operations {
    journal: Journal,
    locks: PathBuf,
}

/// Why an operation did not begin. Nothing was changed, and no record was made.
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
    #[error("a record cannot be read, so nobody knows what it left unfinished: {0}")]
    Journal(#[from] JournalError),
    #[error("a lock cannot be used: {0}")]
    Lock(#[source] io::Error),
    #[error("the system cannot be looked at: {0}")]
    Observation(Redacted),
}

/// An approved operation that holds its root and has changed nothing. It has to be started or
/// abandoned. Dropped, or lost with its process, it leaves the root frozen.
#[derive(Debug)]
pub struct Operation {
    journal: Journal,
    record: Record,
    _lock: RootLock,
}

/// An operation whose provider may have begun. Dropped, or lost with its process, it leaves the
/// root frozen.
#[derive(Debug)]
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
    /// provider will need. `patience` limits the wait for all locks together.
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
        let deadline = Instant::now() + patience;
        let root = &plan.proposal().target.root;
        let lock = RootLock::acquire(&self.locks, root, deadline)
            .map_err(BeginError::Lock)?
            .ok_or_else(|| BeginError::Busy(root.clone()))?;
        for native in native_locks {
            if !native.wait(deadline).map_err(BeginError::Lock)? {
                return Err(BeginError::NativeBusy(native.path().to_owned()));
            }
        }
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
        let facts = observe().map_err(BeginError::Observation)?;
        approval.check_facts(plan, &facts)?;
        // Once more, because waiting and looking take time.
        let now = Timestamp::now();
        approval.check(plan, now)?;
        let record = Record::new(plan.clone(), approval.clone(), now);
        self.journal.create(&record)?;
        Ok(Operation {
            journal: self.journal.clone(),
            record,
            _lock: lock,
        })
    }
}

impl Operation {
    pub fn record(&self) -> &Record {
        &self.record
    }

    /// Records that the provider is about to begin, and what a way back would use. Call it after
    /// the checkpoint and before the first change.
    pub fn start(mut self, checkpoint: Option<CheckpointId>) -> Result<Applying, JournalError> {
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
