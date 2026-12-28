//! Plays each written conversation of `host-protocol/`, OSI-181 to OSI-189, and compares it twice:
//! with what its author expected, and byte for byte with the recorded trace beside it.
//!
//! The provider is a recording: it says what the file says, and changes nothing. The host is the
//! real [`Session`] with real records of operations in a directory of the test. A change of the
//! trace is a change of the contract. `FEROX_RECORD=1 cargo test` writes the traces again.

use std::{collections::BTreeSet, env, fs, path::Path, time::Duration};

use ferox_core::{
    Actor, Applying, Digest, Effect, EffectKind, Facts, Journal, OperationId, Operations, Proposal,
    Provider, Redacted, RequestId, State, Target, Timestamp,
};
use ferox_scud::contract::{Change, ToProvider};
use ferox_updates::{Ending, Held, Meaning, Session, last_confirmed, settle};
use serde::Deserialize;
use serde_json::{Map, Value, json};
use tempfile::TempDir;

/// Who has which part, in every trace.
const OWNERS: &str = "Ferox owns the request, the plan and the record of the operation. The provider owns what it sent: \
                      its plan, its progress and its claim.";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct File {
    ticket: String,
    title: String,
    cases: Vec<Case>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Case {
    role: String,
    situation: String,
    steps: Vec<Value>,
    /// Places in the trace with the value that has to be there.
    expected: Map<String, Value>,
}

/// What the host does in a step. Everything else in a step is a message of the provider.
#[derive(Deserialize)]
#[serde(tag = "host", rename_all = "camelCase", deny_unknown_fields)]
enum Action {
    Preview {
        request: RequestId,
        plan: String,
        #[serde(default)]
        needs: BTreeSet<String>,
    },
    Apply {
        request: RequestId,
    },
    Cancel {
        request: RequestId,
    },
    /// The connection to the provider ends.
    Closed,
    /// Reads what the host knows without a provider.
    Inspect,
}

struct Host {
    directory: TempDir,
    session: Session,
    /// The packages that a look at the made-up root finds.
    root: BTreeSet<String>,
    work: Option<(RequestId, OperationId, Applying)>,
    last: Option<OperationId>,
}

impl Host {
    fn new() -> (Self, ToProvider) {
        let (session, hello) = Session::new("this-machine".parse().unwrap());
        let host = Self {
            directory: tempfile::tempdir().unwrap(),
            session,
            root: BTreeSet::new(),
            work: None,
            last: None,
        };
        (host, hello)
    }

    fn operations(&self) -> Operations {
        let directory = self.directory.path();
        Operations::new(
            Journal::new(directory.join("records")),
            directory.join("locks"),
        )
    }

    /// An approved operation of the host whose provider may have begun.
    fn begin(&mut self, request: RequestId) {
        let facts = Facts {
            target: Target {
                root: "host".parse().unwrap(),
                generation: "generation-7".parse().unwrap(),
            },
            provider: Provider {
                name: "scud".parse().unwrap(),
                major: 1,
                minor: 0,
            },
            policy: "1".parse().unwrap(),
            source: None,
        };
        let plan = Proposal {
            summary: "Install jq".into(),
            requester: Actor::User { uid: 1000 },
            target: facts.target.clone(),
            provider: facts.provider.clone(),
            policy: facts.policy.clone(),
            source: None,
            effects: [added("jq")].into(),
            unknown_effects: vec![],
            limitations: vec![],
        }
        .freeze()
        .unwrap();
        let (minute, root) = (Duration::from_secs(60), Actor::User { uid: 0 });
        let scope = [EffectKind::Package].into();
        let approval = plan.approve(root, scope, minute, Timestamp::now()).unwrap();
        let work = self
            .operations()
            .begin(&plan, &approval, &[], minute, || Ok(facts.clone()))
            .unwrap()
            .start(Some("before-update".parse().unwrap()), || Ok(facts.clone()))
            .unwrap();
        let id = approval.operation().clone();
        self.last = Some(id.clone());
        self.work = Some((request, id, work));
    }

    fn settle(&mut self, request: &RequestId, ending: &Ending) {
        let Some((_, _, work)) = self.work.take_if(|(of, _, _)| of == request) else {
            return;
        };
        let found = self.root.iter().map(|name| added(name)).collect();
        settle(work, ending, || Ok::<_, Redacted>(found)).unwrap();
    }

    /// The states in the durable record of the last operation.
    fn record(&self) -> Value {
        let Some(id) = &self.last else {
            return json!([]);
        };
        let record = self.operations().journal().record(id).unwrap().unwrap();
        let names = record.history().iter().map(|event| match &event.state {
            State::Approved => json!("approved"),
            State::Applying { .. } => json!("applying"),
            State::Finished { outcome } => json!({ "finished": outcome.completion }),
            State::Reconciled { .. } => json!("reconciled"),
        });
        names.collect()
    }

    fn act(&mut self, action: Action) -> Value {
        let sent = |answer: Result<ToProvider, Held>| match answer {
            Ok(message) => json!({ "sent": message }),
            Err(held) => json!({ "held": held, "says": held.to_string() }),
        };
        match action {
            Action::Preview {
                request,
                plan,
                needs,
            } => sent(self.session.preview(
                request,
                Digest::of(plan),
                "host".parse().unwrap(),
                &needs,
                Change::Install {
                    package: "jq".to_owned(),
                },
            )),
            Action::Apply { request } => {
                let answer = self.session.apply(&request);
                if answer.is_ok() {
                    self.begin(request);
                }
                sent(answer)
            }
            Action::Cancel { request } => sent(self.session.cancel(&request)),
            Action::Closed => {
                let open = self.session.close();
                for (request, ending) in &open {
                    self.settle(request, ending);
                }
                json!({ "open": open })
            }
            Action::Inspect => {
                let journal = self.operations();
                let known = last_confirmed(journal.journal(), &"host".parse().unwrap()).unwrap();
                let mut known = serde_json::to_value(known).unwrap();
                // These are different in each run.
                known["at"] = "a time".into();
                known["operation"] = "an operation".into();
                json!({ "inspected": known })
            }
        }
    }

    fn hear(&mut self, message: &Value) -> Value {
        let meaning = self.session.receive(message);
        if let Meaning::Ended {
            request, ending, ..
        } = &meaning
        {
            self.settle(request, ending);
        }
        json!({ "received": message, "meaning": meaning })
    }
}

fn added(package: &str) -> Effect {
    Effect {
        kind: EffectKind::Package,
        subject: package.to_owned(),
        before: None,
        after: Some("1.8.1-1".to_owned()),
    }
}

fn play(case: &Case) -> Vec<Value> {
    let (mut host, hello) = Host::new();
    let mut trace = vec![json!({ "sent": hello, "record": [] })];
    for step in &case.steps {
        let mut line = if let Some(message) = step.get("provider") {
            // What the provider really did before it said this.
            if let Some(packages) = step.get("root") {
                host.root = serde_json::from_value(packages.clone()).unwrap();
            }
            host.hear(message)
        } else {
            host.act(serde_json::from_value(step.clone()).unwrap())
        };
        line["record"] = host.record();
        trace.push(line);
    }
    trace
}

fn check(ticket: &str) {
    let directory = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/host-protocol");
    let text = fs::read(directory.join(format!("{ticket}.json"))).unwrap();
    let file: File = serde_json::from_slice(&text).unwrap();
    assert_eq!(file.ticket.to_lowercase(), ticket);
    let roles: Vec<_> = file.cases.iter().map(|case| case.role.as_str()).collect();
    assert_eq!(roles, ["reference", "control"]);
    let mut cases = Vec::new();
    for case in &file.cases {
        let trace = Value::from(play(case));
        assert!(!case.expected.is_empty());
        for (place, expected) in &case.expected {
            let found = trace.pointer(place).unwrap_or(&Value::Null);
            assert_eq!(
                found, expected,
                "{ticket}, {}: {place} in {trace:#}",
                case.role
            );
        }
        cases.push(json!({"role": case.role, "situation": case.situation, "trace": trace}));
    }
    let observed = json!({
        "ticket": file.ticket, "title": file.title, "owners": OWNERS, "contractVersion": 1,
        "conversation": Digest::of(&text), "provider": "a recording; no package was changed",
        "cases": cases,
    });
    let observed = format!("{observed:#}\n");
    let path = directory.join(format!("{ticket}.trace.json"));
    if env::var_os("FEROX_RECORD").is_some() {
        fs::write(&path, &observed).unwrap();
    }
    assert_eq!(
        fs::read_to_string(path).unwrap(),
        observed,
        "the trace is another one now"
    );
}

macro_rules! conversations {
    ($($name:ident: $ticket:literal;)*) => {
        $(#[test]
        fn $name() {
            check($ticket);
        })*

        #[test]
        fn every_conversation_is_played() {
            let directory = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/host-protocol");
            let files = fs::read_dir(directory).unwrap().map(|entry| entry.unwrap().file_name());
            let files: BTreeSet<_> = files.map(|name| name.into_string().unwrap()).collect();
            let played = [$($ticket),*].iter().flat_map(|ticket| {
                [format!("{ticket}.json"), format!("{ticket}.trace.json")]
            });
            assert_eq!(files, played.collect());
        }
    };
}

conversations! {
    a_version_is_agreed_on_before_any_question: "osi-181";
    a_missing_guarantee_is_named_and_a_missing_extra_is_no_problem: "osi-182";
    each_answer_finds_its_own_question: "osi-183";
    an_answer_about_another_machine_is_kept_away: "osi-184";
    without_a_provider_the_host_still_knows_what_it_knew: "osi-185";
    a_note_changes_nothing_and_an_unknown_duty_stops: "osi-186";
    progress_is_no_end: "osi-187";
    an_unknown_failure_is_never_tried_again: "osi-188";
    a_late_cancel_is_no_cancel: "osi-189";
}

fn hello(capabilities: &[&str], mandatory: &[&str]) -> Value {
    let mut hello = json!({
        "message": "hello", "provider": "scud", "versions": {"from": 1, "to": 1}, "capabilities": capabilities,
    });
    if !mandatory.is_empty() {
        hello["mandatory"] = json!(mandatory);
    }
    hello
}

/// A plan that rests on a way back, up to its preview.
fn previewed() -> (Session, RequestId) {
    let (mut session, _) = Session::new("this-machine".parse().unwrap());
    let agreed = session.receive(&hello(&["rollback", "stable-plan-id"], &[]));
    assert!(matches!(agreed, Meaning::Agreed(_)));
    let request: RequestId = "question-1".parse().unwrap();
    session
        .preview(
            request.clone(),
            Digest::of("plan A"),
            "host".parse().unwrap(),
            &["rollback".to_owned()].into(),
            Change::Update,
        )
        .unwrap();
    let previewed = session.receive(&json!({
        "message": "previewed", "version": 1, "request": request, "providerPlan": "p1",
        "scope": {"installation": "this-machine", "root": "host"},
    }));
    assert!(matches!(previewed, Meaning::Previewed { .. }));
    (session, request)
}

const NOBODY_ASKED: Meaning = Meaning::Orphan { request: None };

#[test]
fn a_guarantee_that_is_taken_back_after_the_preview_stops_the_change() {
    for other in [
        hello(&["stable-plan-id"], &[]),
        hello(&["rollback", "stable-plan-id"], &["more"]),
        hello(&["rollback", "rollforward", "stable-plan-id"], &[]),
    ] {
        let (mut session, request) = previewed();
        assert_eq!(session.receive(&other), NOBODY_ASKED);
        assert_eq!(session.apply(&request), Err(Held::TakenBack));
        // Nor does the first word count again.
        let first = hello(&["rollback", "stable-plan-id"], &[]);
        assert_eq!(session.receive(&first), NOBODY_ASKED);
        assert_eq!(session.apply(&request), Err(Held::TakenBack));
    }
    // The same word twice takes nothing back.
    let (mut session, request) = previewed();
    let same = hello(&["stable-plan-id", "rollback"], &[]);
    assert_eq!(session.receive(&same), NOBODY_ASKED);
    assert!(matches!(
        session.apply(&request),
        Ok(ToProvider::Apply { .. })
    ));
}

#[test]
fn a_hello_opens_no_session_again() {
    let good = hello(&["rollback", "stable-plan-id"], &[]);
    let (mut session, request) = previewed();
    session.close();
    assert_eq!(session.receive(&good), NOBODY_ASKED);
    assert_eq!(session.agreement(), Err(&Held::NoProvider));
    assert_eq!(session.apply(&request), Err(Held::NoProvider));

    // The first one counts, also when the host cannot use it.
    let (mut session, _) = Session::new("this-machine".parse().unwrap());
    let duty = session.receive(&hello(&["rollback"], &["more"]));
    assert!(matches!(duty, Meaning::Incompatible { .. }));
    assert_eq!(session.receive(&good), NOBODY_ASKED);
    assert_eq!(session.agreement(), Err(&Held::NoProvider));
}
