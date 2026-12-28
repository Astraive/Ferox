use ferox_core::{
    Actor, CheckpointId, Document, EffectKind, OperationId, Provider, Redacted, RootId, Timestamp,
};
use serde::{Deserialize, Serialize};

/// The most entries in one [`History`].
pub const MAX_ENTRIES: usize = 100;

/// The operations of a system that the caller may see, the newest first.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct History {
    pub entries: Vec<Entry>,
    /// Whether there are older ones. Ask again with `before`, the last operation of this answer.
    pub more: bool,
    /// Records that cannot be used. They stop every change, and only a person can say why.
    pub damaged: Vec<Redacted>,
    /// How many operations only an administrator can see.
    pub hidden: usize,
}

impl Document for History {
    const KIND: &'static str = "ferox-history";
    const SCHEMA_VERSION: u32 = 1;
}

/// One operation in a line.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Entry {
    pub operation: OperationId,
    pub root: RootId,
    pub summary: Redacted,
    pub stage: Stage,
    /// When it came to this stage.
    pub at: Timestamp,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Stage {
    /// It has no end: it still runs, or it was lost.
    Open,
    Committed,
    Unchanged,
    Partial,
    /// Somebody looked at the root of a lost or partial one, and gave it back.
    Reconciled,
}

/// What became of one operation, what to do now, and nothing that names a secret or a person's
/// files. The record itself says more, and only an administrator gets it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Diagnosis {
    pub entry: Entry,
    pub requester: Actor,
    pub approver: Actor,
    pub approved_at: Timestamp,
    pub provider: Provider,
    /// What a way back would use, if one was made.
    pub checkpoint: Option<CheckpointId>,
    pub approved: Vec<ShownEffect>,
    /// What a look after the work found, or `None` if nobody has looked.
    pub observed: Option<Vec<ShownEffect>>,
    /// Why it failed, or what the person who looked wrote.
    pub message: Option<Redacted>,
    pub limitations: Vec<Redacted>,
    pub next: Option<NextStep>,
}

impl Document for Diagnosis {
    const KIND: &'static str = "ferox-diagnosis";
    const SCHEMA_VERSION: u32 = 1;
}

/// An effect for reading. It is not compared with anything: its texts may be shortened.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct ShownEffect {
    pub kind: EffectKind,
    pub subject: Redacted,
    pub before: Option<Redacted>,
    pub after: Option<Redacted>,
}

/// What Ferox supports as the next step. It never does it by itself.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum NextStep {
    /// Look at the root, and then say so with `reconcile`. Until then it takes no change.
    LookAndReconcile,
    /// Nothing has changed. Another try is a new plan with a new yes.
    PlanAgain,
}
