use std::{
    collections::{BTreeMap, BTreeSet},
    mem,
};

use ferox_core::{
    Applying, CheckpointId, Completion, Digest, Effect, Generation, InstallationId, Journal,
    JournalError, OperationId, Outcome, ProviderName, Redacted, RequestId, RootId, State,
    Timestamp,
};
use ferox_scud::contract::{
    Change, Claim, Failure, FromProvider, Received, Scope, ToProvider, VERSIONS, Versions,
};
use serde::Serialize;
use serde_json::Value;

/// What both sides agreed on before anything else was asked.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Agreement {
    pub version: u16,
    pub provider: ProviderName,
    pub capabilities: BTreeSet<String>,
}

/// Why the host does not ask. Nothing was sent.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error, Serialize)]
#[serde(rename_all = "camelCase", rename_all_fields = "camelCase")]
pub enum Held {
    #[error("there is no provider to ask; what the host has recorded can still be read")]
    NoProvider,
    #[error("the host speaks the versions {ours:?} of the contract, and the provider {theirs:?}")]
    NoSharedVersion { ours: Versions, theirs: Versions },
    #[error("the provider does not have: {0:?}")]
    MissingCapabilities(BTreeSet<String>),
    #[error("the provider has taken back what it said about itself")]
    TakenBack,
    #[error("the request ID {0} was used before")]
    UsedRequest(RequestId),
    #[error("nothing was asked with the ID {0}, or it does not wait for this")]
    NotWaiting(RequestId),
}

/// How a question ended, as far as the provider's word goes.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Ending {
    /// The provider says that it is done. The host looks at the root and decides.
    Acknowledged(Claim),
    /// The provider says that it gave up before it changed anything. The host looks too.
    Cancelled,
    /// The host asked to give up, and the change had been made. It has to be looked at and
    /// accounted for like any other: it was not cancelled.
    CommittedBeforeCancel,
    /// The provider says that nothing began. The host looks too.
    Refused(Failure),
    /// Nobody can say. The root stays frozen until somebody has looked at it.
    Unknown,
}

/// What a message of the provider means to the host.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase", rename_all_fields = "camelCase")]
pub enum Meaning {
    Agreed(Agreement),
    NoSharedVersion {
        ours: Versions,
        theirs: Versions,
    },
    /// The host may show this now, and only this makes a later `apply` possible.
    Previewed {
        request: RequestId,
        plan: Digest,
        scope: Scope,
        provider_plan: String,
    },
    /// For people only.
    Progress {
        request: RequestId,
        percent: u8,
    },
    Ended {
        request: RequestId,
        plan: Digest,
        ending: Ending,
    },
    /// Nobody asked with this ID, or not for this. No question changes because of it. Without an ID
    /// it is a `hello` after the first one.
    Orphan {
        request: Option<RequestId>,
    },
    /// The answer is about another machine or root. It is kept away from every plan.
    Quarantined {
        request: RequestId,
        expected: Scope,
        found: Scope,
    },
    /// The provider says that the host has to understand something, and the host does not.
    Incompatible {
        request: Option<RequestId>,
        mandatory: BTreeSet<String>,
    },
    Unreadable {
        problem: Redacted,
    },
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum Stage {
    Previewing,
    Previewed {
        provider_plan: String,
    },
    Applying,
    /// A change runs, and an answer about it could not be used. No later one is believed.
    Lost,
    Over,
}

#[derive(Debug, Clone)]
struct Question {
    plan: Digest,
    scope: Scope,
    stage: Stage,
    is_cancelling: bool,
}

impl Question {
    fn is_open(&self) -> bool {
        !matches!(self.stage, Stage::Lost | Stage::Over)
    }

    /// After an answer that cannot be used, nothing further is asked for this question. A change
    /// that runs has no known end then.
    fn disbelieve(&mut self) {
        self.stage = match self.stage {
            Stage::Applying | Stage::Lost => Stage::Lost,
            _ => Stage::Over,
        };
    }
}

/// One conversation of this host with one provider.
#[derive(Debug, Clone)]
pub struct Session {
    installation: InstallationId,
    agreement: Result<Agreement, Held>,
    /// Only the first one counts, and none after the end.
    awaits_hello: bool,
    questions: BTreeMap<RequestId, Question>,
}

impl Session {
    /// The first message goes out before any question can.
    pub fn new(installation: InstallationId) -> (Self, ToProvider) {
        let session = Self {
            installation,
            agreement: Err(Held::NoProvider),
            awaits_hello: true,
            questions: BTreeMap::new(),
        };
        (session, ToProvider::Hello { versions: VERSIONS })
    }

    pub fn agreement(&self) -> Result<&Agreement, &Held> {
        self.agreement.as_ref()
    }

    /// Asks what a part of the host's plan would do. `needs` are the guarantees that this plan
    /// rests on, such as a way back. One that the provider does not have is named, and never
    /// replaced by something like it.
    pub fn preview(
        &mut self,
        request: RequestId,
        plan: Digest,
        root: RootId,
        needs: &BTreeSet<String>,
        change: Change,
    ) -> Result<ToProvider, Held> {
        let agreement = self.agreement.as_ref().map_err(Clone::clone)?;
        let missing: BTreeSet<_> = needs.difference(&agreement.capabilities).cloned().collect();
        if !missing.is_empty() {
            return Err(Held::MissingCapabilities(missing));
        }
        if self.questions.contains_key(&request) {
            return Err(Held::UsedRequest(request));
        }
        let scope = Scope {
            installation: self.installation.clone(),
            root,
        };
        let question = Question {
            plan: plan.clone(),
            scope: scope.clone(),
            stage: Stage::Previewing,
            is_cancelling: false,
        };
        self.questions.insert(request.clone(), question);
        Ok(ToProvider::Preview {
            version: agreement.version,
            request,
            plan,
            scope,
            change,
        })
    }

    /// Tells the provider to do what it showed. The host has recorded its approval before.
    pub fn apply(&mut self, request: &RequestId) -> Result<ToProvider, Held> {
        let version = self.agreement.as_ref().map_err(Clone::clone)?.version;
        let question = self.questions.get_mut(request);
        let Some(question) = question.filter(|question| !question.is_cancelling) else {
            return Err(Held::NotWaiting(request.clone()));
        };
        let Stage::Previewed { provider_plan } = question.stage.clone() else {
            return Err(Held::NotWaiting(request.clone()));
        };
        question.stage = Stage::Applying;
        Ok(ToProvider::Apply {
            version,
            request: request.clone(),
            plan: question.plan.clone(),
            scope: question.scope.clone(),
            provider_plan,
        })
    }

    /// Asks the provider to give up one question, and no other. Only its answer says whether it did.
    pub fn cancel(&mut self, request: &RequestId) -> Result<ToProvider, Held> {
        let version = self.agreement.as_ref().map_err(Clone::clone)?.version;
        match self.questions.get_mut(request) {
            Some(question) if question.is_open() => question.is_cancelling = true,
            _ => return Err(Held::NotWaiting(request.clone())),
        }
        Ok(ToProvider::Cancel {
            version,
            request: request.clone(),
        })
    }

    pub fn receive(&mut self, message: &Value) -> Meaning {
        let Received {
            message, mandatory, ..
        } = match Received::read(message) {
            Ok(received) => received,
            Err(error) => {
                return Meaning::Unreadable {
                    problem: error.to_string().into(),
                };
            }
        };
        let about = request_of(&message).cloned();
        if about.is_none() && !mem::take(&mut self.awaits_hello) {
            self.hear_another_hello(message, mandatory.is_empty());
            return Meaning::Orphan { request: None };
        }
        if !mandatory.is_empty() {
            if let Some(question) = about.as_ref().and_then(|id| self.questions.get_mut(id)) {
                question.disbelieve();
            }
            return Meaning::Incompatible {
                request: about,
                mandatory,
            };
        }
        match (message, about) {
            (
                FromProvider::Hello {
                    provider,
                    versions,
                    capabilities,
                },
                _,
            ) => self.agree(provider, versions, capabilities),
            (message, Some(request)) => self.hear(request, message),
            (_, None) => unreachable!("only the first message has no request"),
        }
    }

    fn agree(
        &mut self,
        provider: ProviderName,
        theirs: Versions,
        capabilities: BTreeSet<String>,
    ) -> Meaning {
        let ours = VERSIONS;
        let Some(version) = ours.shared(theirs) else {
            self.agreement = Err(Held::NoSharedVersion { ours, theirs });
            return Meaning::NoSharedVersion { ours, theirs };
        };
        let agreement = Agreement {
            version,
            provider,
            capabilities,
        };
        self.agreement = Ok(agreement.clone());
        Meaning::Agreed(agreement)
    }

    /// Nobody asked for it, so nothing new is agreed on. If it is not what was agreed on, the plans
    /// may rest on a guarantee that is gone, and nothing further is asked.
    fn hear_another_hello(&mut self, message: FromProvider, is_understood: bool) {
        let FromProvider::Hello {
            provider,
            versions,
            capabilities,
        } = message
        else {
            return;
        };
        let is_as_agreed = |agreement: &Agreement| {
            is_understood
                && agreement.provider == provider
                && VERSIONS.shared(versions) == Some(agreement.version)
                && agreement.capabilities == capabilities
        };
        if self
            .agreement
            .as_ref()
            .is_ok_and(|known| !is_as_agreed(known))
        {
            self.agreement = Err(Held::TakenBack);
        }
    }

    fn hear(&mut self, request: RequestId, message: FromProvider) -> Meaning {
        let question = self.questions.get_mut(&request);
        let Some(question) = question.filter(|question| question.is_open()) else {
            return Meaning::Orphan {
                request: Some(request),
            };
        };
        let found = match &message {
            FromProvider::Previewed { scope, .. }
            | FromProvider::Acknowledged { scope, .. }
            | FromProvider::Cancelled { scope, .. }
            | FromProvider::Failed { scope, .. } => Some(scope),
            FromProvider::Hello { .. } | FromProvider::Progress { .. } => None,
        };
        if let Some(found) = found.filter(|found| **found != question.scope) {
            question.disbelieve();
            return Meaning::Quarantined {
                request,
                expected: question.scope.clone(),
                found: found.clone(),
            };
        }
        let ending = match (message, &question.stage) {
            (FromProvider::Progress { percent, .. }, _) => {
                return Meaning::Progress { request, percent };
            }
            (
                FromProvider::Previewed {
                    scope,
                    provider_plan,
                    ..
                },
                Stage::Previewing,
            ) => {
                question.stage = Stage::Previewed {
                    provider_plan: provider_plan.clone(),
                };
                return Meaning::Previewed {
                    request,
                    plan: question.plan.clone(),
                    scope,
                    provider_plan,
                };
            }
            (FromProvider::Acknowledged { result, .. }, Stage::Applying) => {
                match (result, question.is_cancelling) {
                    (Claim::Committed | Claim::Partial, true) => Ending::CommittedBeforeCancel,
                    (result, _) => Ending::Acknowledged(result),
                }
            }
            (FromProvider::Cancelled { .. }, _) if question.is_cancelling => Ending::Cancelled,
            (
                FromProvider::Failed {
                    scope,
                    category,
                    detail,
                    ..
                },
                _,
            ) => Ending::Refused(Failure::new(category, scope, detail)),
            _ => {
                return Meaning::Orphan {
                    request: Some(request),
                };
            }
        };
        question.stage = Stage::Over;
        Meaning::Ended {
            request,
            plan: question.plan.clone(),
            ending,
        }
    }

    /// The provider is gone. Returns the changes that nobody knows the end of, whatever their last
    /// progress was. Nothing more can be asked.
    pub fn close(&mut self) -> Vec<(RequestId, Ending)> {
        self.agreement = Err(Held::NoProvider);
        self.awaits_hello = false;
        let mut open = Vec::new();
        for (request, question) in &mut self.questions {
            if matches!(question.stage, Stage::Applying | Stage::Lost) {
                open.push((request.clone(), Ending::Unknown));
            }
            question.stage = Stage::Over;
        }
        open
    }
}

fn request_of(message: &FromProvider) -> Option<&RequestId> {
    match message {
        FromProvider::Hello { .. } => None,
        FromProvider::Previewed { request, .. }
        | FromProvider::Progress { request, .. }
        | FromProvider::Acknowledged { request, .. }
        | FromProvider::Cancelled { request, .. }
        | FromProvider::Failed { request, .. } => Some(request),
    }
}

impl Ending {
    /// Whether the provider has come to an end that a look at the root can settle.
    fn is_known(&self) -> bool {
        use ferox_scud::contract::Next;
        match self {
            Self::Acknowledged(_) | Self::Cancelled | Self::CommittedBeforeCancel => true,
            Self::Refused(failure) => failure.next != Next::Look,
            Self::Unknown => false,
        }
    }

    fn note(&self) -> Redacted {
        match self {
            Self::Acknowledged(claim) => format!("the provider says: {claim:?}").into(),
            Self::Cancelled => "cancelled before anything changed, says the provider".into(),
            Self::CommittedBeforeCancel => "it was too late to cancel".into(),
            Self::Refused(failure) => format!("{}: {}", failure.category, failure.detail).into(),
            Self::Unknown => "nobody knows how it ended".into(),
        }
    }
}

/// Ends an operation in the host's records with what a look at the root finds now. The provider's
/// word only says whether there is an end: without one, or if nobody can look, the record stays
/// open and the root frozen, and the answer is `None`.
pub fn settle(
    work: Applying,
    ending: &Ending,
    look: impl FnOnce() -> Result<BTreeSet<Effect>, Redacted>,
) -> Result<Option<Outcome>, JournalError> {
    if !ending.is_known() {
        return Ok(None);
    }
    match look() {
        Ok(observed) => work.finish(observed, Some(ending.note())).map(Some),
        Err(_) => Ok(None),
    }
}

/// What the host itself last knew for sure about a root, with the way back from what came after.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Confirmed {
    /// The state of the root right before the newest operation, seen under its locks.
    pub generation: Generation,
    pub at: Timestamp,
    pub operation: OperationId,
    /// How that operation ended, or `None` if nobody knows.
    pub completion: Option<Completion>,
    pub checkpoint: Option<CheckpointId>,
}

/// Reads the newest record of a root. It asks no provider and changes nothing.
pub fn last_confirmed(journal: &Journal, root: &RootId) -> Result<Option<Confirmed>, JournalError> {
    for record in journal.records()?.into_iter().rev() {
        let record = record?;
        if record.root() != root {
            continue;
        }
        let began = record.history().first().expect("a record has a history");
        let checkpoint = record
            .history()
            .iter()
            .find_map(|event| match &event.state {
                State::Applying { checkpoint } => checkpoint.clone(),
                State::Approved | State::Finished { .. } | State::Reconciled { .. } => None,
            });
        return Ok(Some(Confirmed {
            generation: record.plan().proposal().target.generation.clone(),
            at: began.at,
            operation: record.operation().clone(),
            completion: record.outcome().map(|outcome| outcome.completion),
            checkpoint,
        }));
    }
    Ok(None)
}
