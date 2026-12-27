use std::collections::BTreeSet;

use jiff::Timestamp;
use serde::{Deserialize, Serialize};

use crate::{
    Approval, CheckpointId, Digest, Document, Effect, OperationId, Plan, Redacted, RootId,
};

/// One approved operation: what was agreed to, and what became of it. The history only grows. One
/// whose parts do not belong together cannot be read.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "Stored", rename_all = "camelCase")]
pub struct Record {
    plan: Plan,
    approval: Approval,
    history: Vec<Event>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Stored {
    plan: Plan,
    approval: Approval,
    history: Vec<Event>,
}

impl TryFrom<Stored> for Record {
    type Error = &'static str;

    fn try_from(stored: Stored) -> Result<Self, Self::Error> {
        let record = Self {
            plan: stored.plan,
            approval: stored.approval,
            history: stored.history,
        };
        record.problem().map_or(Ok(record), Err)
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Event {
    pub at: Timestamp,
    pub state: State,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "name", rename_all = "camelCase", deny_unknown_fields)]
pub enum State {
    /// Recorded, with the locks held and the facts checked. Nothing has changed yet.
    Approved,
    /// The provider may have begun. `None` says that no checkpoint was taken.
    Applying {
        checkpoint: Option<CheckpointId>,
    },
    Finished {
        outcome: Outcome,
    },
}

/// What a fresh look at the system found after the work.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Outcome {
    pub completion: Completion,
    pub observed: BTreeSet<Effect>,
    pub message: Option<Redacted>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Completion {
    /// Exactly the approved effects were observed.
    Committed,
    /// None was, and nothing else either.
    Unchanged,
    /// Some are missing or others appeared. The root takes no new operation until someone has
    /// looked at it.
    Partial,
}

impl Record {
    pub(crate) fn new(plan: Plan, approval: Approval, now: Timestamp) -> Self {
        Self {
            plan,
            approval,
            history: vec![Event {
                at: now,
                state: State::Approved,
            }],
        }
    }

    pub fn operation(&self) -> &OperationId {
        self.approval.operation()
    }

    pub fn root(&self) -> &RootId {
        &self.plan.proposal().target.root
    }

    pub fn plan(&self) -> &Plan {
        &self.plan
    }

    pub fn approval(&self) -> &Approval {
        &self.approval
    }

    /// Oldest first, and never empty.
    pub fn history(&self) -> &[Event] {
        &self.history
    }

    pub fn outcome(&self) -> Option<&Outcome> {
        match &self.history.last()?.state {
            State::Finished { outcome } => Some(outcome),
            State::Approved | State::Applying { .. } => None,
        }
    }

    /// Whether the state of the root is certain. An operation that was interrupted has no outcome.
    pub fn is_settled(&self) -> bool {
        self.outcome()
            .is_some_and(|outcome| outcome.completion != Completion::Partial)
    }

    pub(crate) fn add(&mut self, state: State, now: Timestamp) {
        self.history.push(Event { at: now, state });
    }

    /// Compares what was observed with what was approved. What a provider says about its own
    /// success does not count.
    pub(crate) fn judge(&self, observed: BTreeSet<Effect>, message: Option<Redacted>) -> Outcome {
        let completion = if observed.is_empty() {
            Completion::Unchanged
        } else if observed == self.plan.proposal().effects {
            Completion::Committed
        } else {
            Completion::Partial
        };
        Outcome {
            completion,
            observed,
            message,
        }
    }

    /// Whether the parts belong together and the history is a possible one.
    fn problem(&self) -> Option<&'static str> {
        let states: Vec<_> = self.history.iter().map(|event| &event.state).collect();
        let is_possible = matches!(
            states[..],
            [State::Approved]
                | [
                    State::Approved,
                    State::Applying { .. } | State::Finished { .. }
                ]
                | [
                    State::Approved,
                    State::Applying { .. },
                    State::Finished { .. }
                ]
        );
        let is_judged = self.outcome().is_none_or(|outcome| {
            *outcome == self.judge(outcome.observed.clone(), outcome.message.clone())
        });
        if !self.approval.is_for(&self.plan) {
            Some("the approval belongs to another plan")
        } else if !is_possible {
            Some("the history is not a possible one")
        } else if !is_judged {
            Some("the outcome does not follow from what was observed")
        } else {
            None
        }
    }
}

/// The form of a record in its file. The digest finds what a damaged file could hide: a text that
/// still reads as a record, and says something else.
#[derive(Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct RecordFile {
    digest: Digest,
    record: Record,
}

impl Document for RecordFile {
    const KIND: &'static str = "ferox-operation";
    const SCHEMA_VERSION: u32 = 1;
}

impl RecordFile {
    pub fn new(record: Record) -> Result<Self, serde_json::Error> {
        Ok(Self {
            digest: Digest::of_value(&record)?,
            record,
        })
    }

    pub fn open(self) -> Result<Record, &'static str> {
        if Digest::of_value(&self.record).ok() == Some(self.digest) {
            Ok(self.record)
        } else {
            Err("its content does not match its digest")
        }
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use std::time::Duration;

    use super::*;
    use crate::{Actor, EffectKind, Proposal, Provider, Target, from_json, to_json};

    pub(crate) fn example() -> Record {
        let plan = Proposal {
            summary: "Install jq".into(),
            requester: Actor::User { uid: 1000 },
            target: Target {
                root: "host".parse().unwrap(),
                generation: "H0".parse().unwrap(),
            },
            provider: Provider {
                name: "fixture".parse().unwrap(),
                major: 1,
                minor: 0,
            },
            policy: "1".parse().unwrap(),
            source: None,
            effects: [Effect {
                kind: EffectKind::Package,
                subject: "jq".to_owned(),
                before: None,
                after: Some("1.8.1-1".to_owned()),
            }]
            .into(),
            unknown_effects: vec![],
            limitations: vec![],
        }
        .freeze()
        .unwrap();
        let now = Timestamp::now();
        let approval = plan
            .approve(
                Actor::User { uid: 0 },
                [EffectKind::Package].into(),
                Duration::from_secs(60),
                now,
            )
            .unwrap();
        Record::new(plan, approval, now)
    }

    fn reopen(record: &Record) -> Result<Record, String> {
        let json = to_json(&RecordFile::new(record.clone()).unwrap()).unwrap();
        from_json::<RecordFile>(json.to_string().as_bytes())
            .map_err(|error| error.to_string())
            .and_then(|file| Ok(file.open()?))
    }

    fn is_refused(record: &Record, problem: &str) -> bool {
        reopen(record).is_err_and(|error| error.contains(problem))
    }

    #[test]
    fn only_a_possible_history_with_a_true_outcome_is_read() {
        let now = Timestamp::now();
        let applying = State::Applying {
            checkpoint: Some("before-1".parse().unwrap()),
        };
        let mut record = example();
        assert_eq!(reopen(&record).as_ref(), Ok(&record));
        record.add(applying.clone(), now);
        let effects = record.plan().proposal().effects.clone();
        let committed = record.judge(effects, None);
        assert_eq!(committed.completion, Completion::Committed);
        let mut finished = record.clone();
        finished.add(
            State::Finished {
                outcome: committed.clone(),
            },
            now,
        );
        assert_eq!(reopen(&finished).as_ref(), Ok(&finished));

        record.add(applying, now);
        assert!(is_refused(&record, "the history is not a possible one"));

        // Nothing was observed, and still it says that all was done.
        let mut record = example();
        let outcome = Outcome {
            observed: BTreeSet::new(),
            ..committed
        };
        record.add(State::Finished { outcome }, now);
        assert!(is_refused(
            &record,
            "the outcome does not follow from what was observed"
        ));

        let mut record = example();
        record.approval = Proposal {
            summary: "Something else".into(),
            ..record.plan.proposal().clone()
        }
        .freeze()
        .unwrap()
        .approve(
            Actor::User { uid: 0 },
            [EffectKind::Package].into(),
            Duration::from_secs(60),
            now,
        )
        .unwrap();
        assert!(is_refused(&record, "the approval belongs to another plan"));
    }
}
