use std::collections::BTreeSet;

use ferox_api::{Diagnosis, Entry, NextStep, ShownEffect, Stage};
use ferox_core::{Completion, Effect, Record, Redacted, State};

use crate::shown;

/// What a person may read about an operation. The record stays as it is.
pub fn diagnose(record: &Record) -> Diagnosis {
    let proposal = record.plan().proposal();
    let approval = record.approval();
    let entry = entry(record);
    let mut observed = record.outcome().map(|outcome| &outcome.observed);
    let mut message = record
        .outcome()
        .and_then(|outcome| outcome.message.as_ref());
    let mut checkpoint = None;
    for event in record.history() {
        match &event.state {
            State::Applying { checkpoint: made } => checkpoint = made.clone(),
            State::Reconciled {
                observed: found,
                note,
                ..
            } => (observed, message) = (Some(found), Some(note)),
            State::Approved | State::Finished { .. } => {}
        }
    }
    Diagnosis {
        next: match entry.stage {
            Stage::Open | Stage::Partial => Some(NextStep::LookAndReconcile),
            Stage::Unchanged => Some(NextStep::PlanAgain),
            Stage::Committed | Stage::Reconciled => None,
        },
        entry,
        requester: proposal.requester.clone(),
        approver: approval.approver().clone(),
        approved_at: approval.approved_at(),
        provider: proposal.provider.clone(),
        checkpoint,
        approved: effects(&proposal.effects),
        observed: observed.map(effects),
        message: message.map(again),
        limitations: proposal.limitations.iter().map(again).collect(),
    }
}

pub(crate) fn entry(record: &Record) -> Entry {
    let last = record.history().last().expect("a record has a history");
    Entry {
        operation: record.operation().clone(),
        root: record.root().clone(),
        summary: again(&record.plan().proposal().summary),
        stage: match &last.state {
            State::Approved | State::Applying { .. } => Stage::Open,
            State::Reconciled { .. } => Stage::Reconciled,
            State::Finished { outcome } => match outcome.completion {
                Completion::Committed => Stage::Committed,
                Completion::Unchanged => Stage::Unchanged,
                Completion::Partial => Stage::Partial,
            },
        },
        at: last.at,
    }
}

fn again(text: &Redacted) -> Redacted {
    shown(text.as_str())
}

fn effects(effects: &BTreeSet<Effect>) -> Vec<ShownEffect> {
    effects
        .iter()
        .map(|effect| ShownEffect {
            kind: effect.kind,
            subject: shown(&effect.subject),
            before: effect.before.as_deref().map(shown),
            after: effect.after.as_deref().map(shown),
        })
        .collect()
}
