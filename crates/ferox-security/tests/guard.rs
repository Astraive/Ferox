//! What each caller gets from a made-up host. The host does whatever it is told, and counts it, so
//! a call that arrives there is one that the guard let through.

use std::{
    cell::{Cell, RefCell},
    collections::BTreeSet,
    time::Duration,
};

use ferox_api::{
    Consent, Diagnosis, ErrorCode, NextStep, PackageChange, Reconciliation, Refusal, Service, Stage,
};
use ferox_core::{
    Actor, Approval, Digest, Effect, EffectKind, Facts, Journal, OperationId, Operations, Plan,
    Proposal, Provider, Record, Redacted, Status, Target, to_json,
};
use ferox_security::{Caller, Guard, Host, Policy};
use tempfile::TempDir;

const ROOT: u32 = 0;
const DAEMON: u32 = 990;
const ADA: u32 = 1000;
const BOB: u32 = 1001;

struct MadeUp {
    _directory: TempDir,
    operations: Operations,
    waiting: RefCell<Vec<Plan>>,
    /// Changes what the provider proposes.
    twist: Cell<fn(&mut Proposal)>,
    /// What the work leaves behind.
    end: Cell<fn(&Plan) -> Option<BTreeSet<Effect>>>,
    message: &'static str,
    calls: Cell<usize>,
}

impl MadeUp {
    fn new() -> Self {
        let directory = tempfile::tempdir().unwrap();
        let journal = Journal::new(directory.path().join("operations"));
        Self {
            operations: Operations::new(journal, directory.path().join("locks")),
            _directory: directory,
            waiting: RefCell::default(),
            twist: Cell::new(|_| {}),
            end: Cell::new(|plan| Some(plan.proposal().effects.clone())),
            message: "all good",
            calls: Cell::new(0),
        }
    }

    fn call(&self) {
        self.calls.set(self.calls.get() + 1);
    }
}

fn target() -> Target {
    Target {
        root: "host".parse().unwrap(),
        generation: "H0".parse().unwrap(),
    }
}

fn provider() -> Provider {
    Provider {
        name: "made-up".parse().unwrap(),
        major: 1,
        minor: 0,
    }
}

impl Host for MadeUp {
    fn status(&self) -> Status {
        Status::read()
    }

    fn journal(&self) -> &Journal {
        self.operations.journal()
    }

    fn propose(&self, change: &PackageChange, requester: Actor) -> Result<Proposal, Refusal> {
        let effects = change.install.iter().map(|name| Effect {
            kind: EffectKind::Package,
            subject: name.to_string(),
            before: None,
            after: Some("1".to_owned()),
        });
        let mut proposal = Proposal {
            summary: "Install something".into(),
            requester,
            target: target(),
            provider: provider(),
            policy: Policy::revision(),
            source: None,
            effects: effects.collect(),
            unknown_effects: vec![],
            limitations: vec![],
        };
        self.twist.get()(&mut proposal);
        Ok(proposal)
    }

    fn keep(&self, plan: &Plan) -> Result<(), Refusal> {
        self.waiting.borrow_mut().push(plan.clone());
        Ok(())
    }

    fn waiting(&self, fingerprint: &Digest) -> Option<Plan> {
        let waiting = self.waiting.borrow();
        let found = waiting
            .iter()
            .find(|plan| plan.fingerprint() == fingerprint);
        found.cloned()
    }

    fn carry_out(&self, plan: &Plan, approval: &Approval) -> Result<Record, Refusal> {
        self.call();
        let facts = || {
            Ok(Facts {
                target: target(),
                provider: provider(),
                policy: Policy::revision(),
                source: None,
            })
        };
        let work = self
            .operations
            .begin(plan, approval, &[], Duration::ZERO, facts)
            .unwrap()
            .start(Some("before-1".parse().unwrap()), facts)
            .unwrap();
        match self.end.get()(plan) {
            Some(observed) => drop(work.finish(observed, Some(self.message.into())).unwrap()),
            None => drop(work),
        }
        Ok(self
            .journal()
            .record(approval.operation())
            .unwrap()
            .unwrap())
    }

    fn reconcile(&self, id: &OperationId, by: Actor, note: Redacted) -> Result<Record, Refusal> {
        self.call();
        let none = |_: &Record| Ok(BTreeSet::new());
        self.operations
            .reconcile(id, by, note, &[], Duration::ZERO, none)
            .map_err(|error| Refusal::new(ErrorCode::Failed, error.to_string()))
    }
}

fn policy() -> Policy {
    Policy::for_daemon_of(DAEMON)
}

fn guard<'h>(policy: &'h Policy, uid: u32, host: &'h MadeUp) -> Guard<'h, MadeUp> {
    Guard::new(policy, Caller::new(uid), host)
}

fn install(names: &[&str]) -> PackageChange {
    PackageChange {
        root: "host".parse().unwrap(),
        install: names.iter().map(|name| name.parse().unwrap()).collect(),
        remove: BTreeSet::new(),
    }
}

fn yes(plan: &Plan) -> Consent {
    Consent {
        fingerprint: plan.fingerprint().clone(),
        scope: [EffectKind::Package].into(),
    }
}

fn code<T>(answer: Result<T, Refusal>) -> ErrorCode {
    answer.err().expect("this was allowed").code
}

#[test]
fn only_an_administrator_can_say_yes_and_is_named_in_the_record() {
    let policy = policy();
    for administrator in [ROOT, DAEMON] {
        let host = MadeUp::new();
        let plan = guard(&policy, ADA, &host)
            .preview_packages(install(&["jq"]))
            .unwrap();
        assert_eq!(plan.proposal().requester, Actor::User { uid: ADA });
        assert_eq!(
            code(guard(&policy, ADA, &host).approve(yes(&plan))),
            ErrorCode::NotAllowed
        );
        assert_eq!(
            code(guard(&policy, BOB, &host).approve(yes(&plan))),
            ErrorCode::NotAllowed
        );
        assert_eq!(host.calls.get(), 0);
        assert!(host.journal().records().unwrap().is_empty());

        let root = guard(&policy, administrator, &host);
        let done = root.approve(yes(&plan)).unwrap();
        assert_eq!((done.entry.stage, done.next), (Stage::Committed, None));
        assert_eq!(done.requester, Actor::User { uid: ADA });
        assert_eq!(done.approver, Actor::User { uid: administrator });
        let record = root
            .operation_record(&done.entry.operation)
            .unwrap()
            .unwrap();
        assert_eq!(record.plan(), &plan);
    }
}

#[test]
fn a_yes_counts_for_one_known_plan_and_the_named_kinds() {
    let (policy, host) = (policy(), MadeUp::new());
    let root = guard(&policy, ROOT, &host);
    let plan = root.preview_packages(install(&["jq"])).unwrap();
    let other = Consent {
        fingerprint: Digest::of("another plan"),
        ..yes(&plan)
    };
    assert_eq!(code(root.approve(other)), ErrorCode::Stale);
    for scope in [vec![], vec![EffectKind::Reboot, EffectKind::File]] {
        let consent = Consent {
            scope: scope.into_iter().collect(),
            ..yes(&plan)
        };
        assert_eq!(code(root.approve(consent)), ErrorCode::NotAllowed);
    }
    host.twist
        .set(|proposal| proposal.unknown_effects.push("what a hook does".into()));
    let unknown = root.preview_packages(install(&["jq"])).unwrap();
    assert_eq!(code(root.approve(yes(&unknown))), ErrorCode::NotAllowed);
    assert_eq!(host.calls.get(), 0);
}

#[test]
fn a_provider_cannot_widen_what_was_asked_for() {
    let (policy, host) = (policy(), MadeUp::new());
    let root = guard(&policy, ROOT, &host);
    let twists: [(fn(&mut Proposal), &str); 4] = [
        (
            |plan| plan.target.root = "other".parse().unwrap(),
            "the provider answered for the root `other`",
        ),
        (
            |plan| plan.requester = Actor::User { uid: BOB },
            "the provider changed who asked",
        ),
        (
            |plan| plan.policy = "no-rules".parse().unwrap(),
            "the provider changed who asked",
        ),
        (
            |plan| {
                plan.effects.insert(Effect {
                    kind: EffectKind::Reboot,
                    subject: "host".to_owned(),
                    before: Some("running".to_owned()),
                    after: Some("restarted".to_owned()),
                });
            },
            "the provider also wants an effect of the kind reboot",
        ),
    ];
    for (twist, expected) in twists {
        host.twist.set(twist);
        let refusal = root.preview_packages(install(&["jq"])).unwrap_err();
        assert!(refusal.message.as_str().starts_with(expected), "{refusal}");
    }
    let both = PackageChange {
        remove: install(&["jq"]).install,
        ..install(&["jq"])
    };
    let names: Vec<_> = (0..1001).map(|number| format!("p{number}")).collect();
    let many = install(&names.iter().map(String::as_str).collect::<Vec<_>>());
    for change in [install(&[]), both, many] {
        assert_eq!(code(root.preview_packages(change)), ErrorCode::Malformed);
    }
    assert!(host.waiting.borrow().is_empty());
}

#[test]
fn an_ordinary_user_sees_only_the_own_part() {
    let (policy, host) = (policy(), MadeUp::new());
    let [root, ada, bob] = [ROOT, ADA, BOB].map(|uid| guard(&policy, uid, &host));
    let plan = ada.preview_packages(install(&["jq"])).unwrap();
    let fingerprint = plan.fingerprint();
    assert_eq!(bob.waiting_plan(fingerprint), Ok(None));
    assert_eq!(ada.waiting_plan(fingerprint), Ok(Some(plan.clone())));
    assert_eq!(root.waiting_plan(fingerprint), Ok(Some(plan.clone())));

    let id = root.approve(yes(&plan)).unwrap().entry.operation;
    for (guard, count) in [(&root, 1), (&ada, 1), (&bob, 0)] {
        let history = guard.history(None).unwrap();
        assert_eq!((history.entries.len(), history.hidden), (count, 1 - count));
        assert_eq!(guard.diagnosis(&id).unwrap().is_some(), count == 1);
    }
    for guard in [&ada, &bob] {
        assert_eq!(code(guard.operation_record(&id)), ErrorCode::NotAllowed);
        let looked = Reconciliation {
            operation: id.clone(),
            note: "mine".into(),
        };
        assert_eq!(code(guard.reconcile(looked)), ErrorCode::NotAllowed);
        assert!(guard.status().is_ok());
    }
    assert_eq!(host.calls.get(), 1);
}

const SECRETS: [&str; 6] = [
    "hunter2",
    "abc123",
    "ghp_0123456789",
    "ada",
    "Divorce",
    "MIIEvQ",
];

fn holds_no_secret(diagnosis: &Diagnosis) {
    let text = to_json(diagnosis).unwrap().to_string();
    for secret in SECRETS {
        assert!(!text.contains(secret), "{secret} is in {text}");
    }
}

#[test]
fn a_diagnosis_says_what_to_do_and_no_secret() {
    let policy = policy();
    let mut host = MadeUp::new();
    host.message = "GET https://ada:hunter2@example.org failed with token=abc123 while reading \
                    '/home/ada/My Divorce/list': ghp_0123456789abcdefghij \
                    -----BEGIN PRIVATE KEY-----\nMIIEvQ";
    host.twist.set(|proposal| {
        for (subject, after) in [
            ("/home/ada/Divorce/letter.pdf", "sha256:0"),
            ("/etc/app.conf", "password=hunter2"),
        ] {
            proposal.effects.insert(Effect {
                kind: EffectKind::Package,
                subject: subject.to_owned(),
                before: None,
                after: Some(after.to_owned()),
            });
        }
        proposal
            .limitations
            .push("nobody saves /home/ada/Divorce".into());
    });
    let root = guard(&policy, ROOT, &host);
    type End = fn(&Plan) -> Option<BTreeSet<Effect>>;
    let ends: [(End, Stage, Option<NextStep>); 4] = [
        (
            |plan| Some(plan.proposal().effects.clone()),
            Stage::Committed,
            None,
        ),
        (
            |_| Some(BTreeSet::new()),
            Stage::Unchanged,
            Some(NextStep::PlanAgain),
        ),
        (
            |plan| {
                plan.proposal()
                    .effects
                    .first()
                    .cloned()
                    .map(|effect| [effect].into())
            },
            Stage::Partial,
            Some(NextStep::LookAndReconcile),
        ),
        (|_| None, Stage::Open, Some(NextStep::LookAndReconcile)),
    ];
    for (end, stage, next) in ends {
        host.end.set(end);
        let plan = root.preview_packages(install(&["jq"])).unwrap();
        let diagnosis = root.approve(yes(&plan)).unwrap();
        assert_eq!((diagnosis.entry.stage, diagnosis.next), (stage, next));
        assert_eq!(diagnosis.approved.len(), 3);
        assert_eq!(diagnosis.observed.is_none(), stage == Stage::Open);
        assert_eq!(diagnosis.checkpoint.as_ref().unwrap().as_str(), "before-1");
        assert_eq!(diagnosis.message.is_some(), stage != Stage::Open);
        assert_eq!(diagnosis.approved[1].subject.as_str(), "[personal path]");
        holds_no_secret(&diagnosis);

        if next == Some(NextStep::LookAndReconcile) {
            let looked = Reconciliation {
                operation: diagnosis.entry.operation.clone(),
                note: "set password=hunter2 again".into(),
            };
            let diagnosis = root.reconcile(looked).unwrap();
            assert_eq!(
                (diagnosis.entry.stage, diagnosis.next),
                (Stage::Reconciled, None)
            );
            assert_eq!(
                diagnosis.message.as_ref().unwrap().as_str(),
                "set password=[hidden] again"
            );
            assert_eq!(diagnosis.observed, Some(vec![]));
            holds_no_secret(&diagnosis);
        }
    }
    let history = to_json(&root.history(None).unwrap()).unwrap().to_string();
    assert!(
        SECRETS.iter().all(|secret| !history.contains(secret)),
        "{history}"
    );
}
