//! Plans, approvals and operations on a made-up root: a directory whose files are its packages. The
//! provider here is this test. No package manager and no real system is changed.

use std::{
    collections::BTreeSet,
    env, fs,
    io::{BufRead, BufReader},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    time::{Duration, Instant},
};

use ferox_core::{
    Actor, Approval, ApprovalError, BeginError, Completion, Digest, Effect, EffectKind, Facts,
    Journal, JournalError, MAX_VALIDITY, NativeLock, NotAuthorized, OPERATIONS_DIRECTORY,
    Operation, Operations, Plan, PlanError, Proposal, Provider, Redacted, Source, State, Target,
    Timestamp, from_json, to_json,
};
use tempfile::TempDir;

const NOW: Duration = Duration::ZERO;

struct Host {
    directory: TempDir,
    root: &'static str,
}

impl Host {
    fn new() -> Self {
        let directory = tempfile::tempdir().unwrap();
        for root in ["host", "ubuntu"] {
            fs::create_dir(directory.path().join(root)).unwrap();
        }
        Self {
            directory,
            root: "host",
        }
    }

    fn path(&self, name: &str) -> PathBuf {
        self.directory.path().join(name)
    }

    fn operations(&self) -> Operations {
        operations(self.directory.path())
    }

    fn install(&self, package: &str) {
        fs::write(self.path(self.root).join(package), "1").unwrap();
    }

    fn facts(&self) -> Facts {
        facts(self.directory.path(), self.root)
    }

    fn proposal(&self) -> Proposal {
        proposal(self.directory.path(), self.root)
    }

    fn begin(&self, plan: &Plan, approval: &Approval) -> Result<Operation, BeginError> {
        self.operations()
            .begin(plan, approval, &[], NOW, || Ok(self.facts()))
    }

    /// Everything below the directory, with its content.
    fn files(&self) -> Vec<(PathBuf, Option<Vec<u8>>)> {
        fn walk(directory: &Path, found: &mut Vec<(PathBuf, Option<Vec<u8>>)>) {
            for entry in fs::read_dir(directory).unwrap() {
                let path = entry.unwrap().path();
                if path.is_dir() {
                    walk(&path, found);
                    found.push((path, None));
                } else {
                    let contents = fs::read(&path).unwrap();
                    found.push((path, Some(contents)));
                }
            }
        }
        let mut found = Vec::new();
        walk(self.directory.path(), &mut found);
        found.sort();
        found
    }
}

fn operations(directory: &Path) -> Operations {
    Operations::new(
        Journal::new(directory.join("operations")),
        directory.join("locks"),
    )
}

fn packages(directory: &Path, root: &str) -> Vec<String> {
    let mut names: Vec<_> = fs::read_dir(directory.join(root))
        .unwrap()
        .map(|entry| entry.unwrap().file_name().into_string().unwrap())
        .collect();
    names.sort();
    names
}

fn facts(directory: &Path, root: &str) -> Facts {
    let inventory = packages(directory, root).join("\n");
    Facts {
        target: Target {
            root: root.parse().unwrap(),
            generation: Digest::of(inventory).as_str().parse().unwrap(),
        },
        provider: Provider {
            name: "fixture".parse().unwrap(),
            major: 1,
            minor: 2,
        },
        policy: "policy-1".parse().unwrap(),
        source: Some(Source {
            name: "arch".parse().unwrap(),
            snapshot: "2026-12-15".parse().unwrap(),
        }),
    }
}

fn proposal(directory: &Path, root: &str) -> Proposal {
    let now = facts(directory, root);
    Proposal {
        summary: "Install jq".into(),
        requester: Actor::User { uid: 1000 },
        target: now.target,
        provider: now.provider,
        policy: now.policy,
        source: now.source,
        effects: [add("jq"), add("oniguruma")].into(),
        unknown_effects: vec![],
        limitations: vec!["There is no checkpoint.".into()],
    }
}

fn add(package: &str) -> Effect {
    Effect {
        kind: EffectKind::Package,
        subject: package.to_owned(),
        before: None,
        after: Some("1".to_owned()),
    }
}

fn approve(plan: &Plan) -> Approval {
    approve_at(plan, Timestamp::now())
}

fn approve_at(plan: &Plan, now: Timestamp) -> Approval {
    plan.approve(
        Actor::User { uid: 0 },
        [EffectKind::Package].into(),
        Duration::from_secs(60),
        now,
    )
    .unwrap()
}

#[test]
fn a_fingerprint_covers_everything_in_a_plan() {
    let host = Host::new();
    let plan = host.proposal().freeze().unwrap();
    // A change of this value is a change of the form, and needs a new schema version.
    assert_eq!(
        plan.fingerprint().as_str(),
        "sha256:b3aa520fc4931570c73ae8ac2cd374e96d1cb98fa31faba6a035358e00780de2"
    );
    assert_eq!(&host.proposal().freeze().unwrap(), &plan);
    let changes: [fn(&mut Proposal); 11] = [
        |plan| plan.summary = "Install jq now".into(),
        |plan| plan.requester = Actor::User { uid: 1001 },
        |plan| plan.target.root = "ubuntu".parse().unwrap(),
        |plan| plan.target.generation = "1".parse().unwrap(),
        |plan| plan.provider.minor = 0,
        |plan| plan.policy = "policy-2".parse().unwrap(),
        |plan| plan.source = None,
        |plan| plan.source.as_mut().unwrap().snapshot = "2026-12-16".parse().unwrap(),
        |plan| drop(plan.effects.pop_last()),
        |plan| plan.unknown_effects.push("a hook".into()),
        |plan| plan.limitations.clear(),
    ];
    let mut seen = BTreeSet::from([plan.fingerprint().clone()]);
    for (index, change) in changes.into_iter().enumerate() {
        let mut proposal = host.proposal();
        change(&mut proposal);
        assert!(
            seen.insert(proposal.freeze().unwrap().fingerprint().clone()),
            "change {index} is not covered"
        );
    }
}

/// A whole file with every kind of effect and every state. Python made it, with both digests, from
/// the rules on the architecture page. If this fails, stored records can no longer be read.
#[test]
fn a_record_that_another_tool_wrote_is_read_and_written_the_same() {
    let fixtures = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    let id = "20261227T130700Z-9f86d081884c7d65".parse().unwrap();
    let file = fs::read_to_string(fixtures.join(format!("{id}.json"))).unwrap();
    let record = Journal::new(fixtures).record(&id).unwrap().unwrap();
    assert_eq!(format!("{:#}\n", to_json(&record).unwrap()), file);
    assert_eq!(record.plan().proposal().effects.len(), 12);
    assert_eq!(record.history().len(), 4);
    assert!(record.is_settled());

    // The digest is that of the document without its field `digest`.
    let mut document = to_json(&record).unwrap();
    let digest = document.as_object_mut().unwrap().remove("digest").unwrap();
    assert_eq!(digest, Digest::of_json(&document).unwrap().as_str());
}

#[test]
fn a_plan_that_was_changed_on_its_way_is_refused() {
    let plan = Host::new().proposal().freeze().unwrap();
    let json = to_json(&plan).unwrap().to_string();
    assert_eq!(from_json::<Plan>(json.as_bytes()).unwrap(), plan);
    for (before, after) in [
        ("\"oniguruma\"", "\"backdoor\""),
        ("\"schemaVersion\":1", "\"schemaVersion\":2"),
        ("\"policy\":", "\"more\":1,\"policy\":"),
    ] {
        let changed = json.replace(before, after);
        assert_ne!(changed, json);
        assert!(from_json::<Plan>(changed.as_bytes()).is_err(), "{after}");
    }
}

#[test]
fn a_plan_without_a_clear_effect_is_refused() {
    let host = Host::new();
    let freeze = |effects: Vec<Effect>| {
        Proposal {
            effects: effects.into_iter().collect(),
            ..host.proposal()
        }
        .freeze()
    };
    assert!(matches!(freeze(vec![]), Err(PlanError::NoEffects)));
    let same = Effect {
        before: Some("1".to_owned()),
        ..add("jq")
    };
    assert!(matches!(freeze(vec![same]), Err(PlanError::NoChange(_))));
    let other = Effect {
        after: Some("2".to_owned()),
        ..add("jq")
    };
    let both = freeze(vec![add("jq"), other]);
    assert!(
        matches!(both, Err(PlanError::Contradiction(EffectKind::Package, name)) if name == "jq")
    );
    let intent = Effect {
        kind: EffectKind::PackageIntent,
        ..add("jq")
    };
    assert!(freeze(vec![add("jq"), intent]).is_ok());
    // The third one is shown as `jq-exe.txt` in many programs.
    for package in [
        "",
        "jq\u{1b}[8m and more",
        "jq-\u{202e}txt.exe",
        "j\u{200b}q",
    ] {
        assert!(matches!(
            freeze(vec![add(package)]),
            Err(PlanError::Unreadable)
        ));
    }
}

#[test]
fn a_yes_needs_every_kind_a_known_plan_and_a_limited_time() {
    let host = Host::new();
    let approve = |proposal: Proposal, scope: &[EffectKind], valid_for| {
        proposal.freeze().unwrap().approve(
            Actor::User { uid: 0 },
            scope.iter().copied().collect(),
            valid_for,
            Timestamp::now(),
        )
    };
    let minute = Duration::from_secs(60);
    let mut with_reboot = host.proposal();
    with_reboot.effects.insert(Effect {
        kind: EffectKind::Reboot,
        subject: "host".to_owned(),
        before: Some("running".to_owned()),
        after: Some("restarted".to_owned()),
    });
    assert!(matches!(
        approve(with_reboot, &[EffectKind::Package], minute),
        Err(ApprovalError::OutsideScope(EffectKind::Reboot))
    ));
    let mut unknown = host.proposal();
    unknown.unknown_effects.push("what a hook does".into());
    assert!(matches!(
        approve(unknown, &[EffectKind::Package], minute),
        Err(ApprovalError::UnknownEffects)
    ));
    for valid_for in [Duration::ZERO, MAX_VALIDITY + minute] {
        assert!(matches!(
            approve(host.proposal(), &[EffectKind::Package], valid_for),
            Err(ApprovalError::Validity)
        ));
    }
}

#[test]
fn an_approval_works_once_and_is_recorded_from_yes_to_outcome() {
    let host = Host::new();
    let plan = host.proposal().freeze().unwrap();
    let approval = approve(&plan);

    let operation = host.begin(&plan, &approval).unwrap();
    let journal = host.operations().journal().clone();
    let stored = || journal.record(approval.operation()).unwrap().unwrap();
    assert_eq!(&stored(), operation.record());
    assert_eq!(stored().plan().fingerprint(), plan.fingerprint());
    assert_eq!(stored().approval(), &approval);
    let operation = operation
        .start(Some("before-1".parse().unwrap()), || Ok(host.facts()))
        .unwrap();
    assert_eq!(&stored(), operation.record());
    host.install("jq");
    host.install("oniguruma");
    let outcome = operation
        .finish(plan.proposal().effects.clone(), None)
        .unwrap();
    assert_eq!(outcome.completion, Completion::Committed);
    assert!(stored().is_settled());
    let states: Vec<_> = stored()
        .history()
        .iter()
        .map(|event| event.state.clone())
        .collect();
    assert!(matches!(
        states[..],
        [
            State::Approved,
            State::Applying {
                checkpoint: Some(_)
            },
            State::Finished { .. }
        ]
    ));

    // The same yes again, even if the system had gone back to what it was.
    fs::remove_file(host.path("host/jq")).unwrap();
    fs::remove_file(host.path("host/oniguruma")).unwrap();
    let before = host.files();
    let Err(BeginError::NotAuthorized(NotAuthorized::Used(used))) = host.begin(&plan, &approval)
    else {
        panic!("used twice");
    };
    assert_eq!(&used, approval.operation());
    assert_eq!(host.files(), before);
}

#[test]
fn a_preview_a_cancel_and_a_worthless_approval_write_nothing() {
    let host = Host::new();
    let before = host.files();
    let plan = host.proposal().freeze().unwrap();
    let approval = approve(&plan);
    drop(approval);

    let mut other = host.proposal();
    other.effects.insert(add("backdoor"));
    let other = other.freeze().unwrap();
    let now = Timestamp::now();
    let hour = Duration::from_secs(60 * 60);
    for (approval, expected) in [
        (approve(&other), "the approval belongs to another plan"),
        (approve_at(&plan, now - hour), "the approval expired at "),
        (
            approve_at(&plan, now + hour),
            "the approval begins in the future",
        ),
    ] {
        let error = host.begin(&plan, &approval).unwrap_err();
        assert!(error.to_string().starts_with(expected), "{error}");
    }
    assert_eq!(host.files(), before);
    assert!(host.operations().journal().records().unwrap().is_empty());
    assert_eq!(host.files(), before);
}

#[test]
fn a_system_that_changed_since_the_plan_is_left_alone() {
    let host = Host::new();
    let plan = host.proposal().freeze().unwrap();
    let approval = approve(&plan);
    type Change = fn(&mut Facts);
    let changes: [(Change, NotAuthorized); 6] = [
        (
            |facts| facts.target.root = "ubuntu".parse().unwrap(),
            NotAuthorized::OtherRoot,
        ),
        (
            |facts| facts.policy = "policy-2".parse().unwrap(),
            NotAuthorized::ChangedPolicy,
        ),
        (
            |facts| facts.source.as_mut().unwrap().snapshot = "2026-12-16".parse().unwrap(),
            NotAuthorized::ChangedSource,
        ),
        (
            |facts| facts.provider.major = 2,
            NotAuthorized::UnsupportedProvider,
        ),
        (
            |facts| facts.provider.minor = 1,
            NotAuthorized::UnsupportedProvider,
        ),
        (
            |facts| facts.provider.name = "other".parse().unwrap(),
            NotAuthorized::UnsupportedProvider,
        ),
    ];
    let begin = |observe: &dyn Fn() -> Result<Facts, Redacted>| {
        host.operations()
            .begin(&plan, &approval, &[], NOW, observe)
            .unwrap_err()
    };
    for (change, expected) in changes {
        let error = begin(&|| {
            let mut facts = host.facts();
            change(&mut facts);
            Ok(facts)
        });
        assert!(
            matches!(&error, BeginError::NotAuthorized(found) if *found == expected),
            "{error}, not {expected}"
        );
    }
    assert!(matches!(
        begin(&|| Err("the database is locked".into())),
        BeginError::Observation(_)
    ));
    // Someone installs a package by hand between the yes and the start.
    host.install("nano");
    assert!(matches!(
        host.begin(&plan, &approval),
        Err(BeginError::NotAuthorized(
            NotAuthorized::StaleInventory { .. }
        ))
    ));
    assert_eq!(packages(host.directory.path(), "host"), ["nano"]);
    assert!(!host.path("operations").exists());

    // A provider that learned more since then still does.
    fs::remove_file(host.path("host/nano")).unwrap();
    let operation = host
        .operations()
        .begin(&plan, &approval, &[], NOW, || {
            let mut facts = host.facts();
            facts.provider.minor = 3;
            Ok(facts)
        })
        .unwrap();
    let outcome = operation.abandon("not now".into()).unwrap();
    assert_eq!(outcome.completion, Completion::Unchanged);
}

#[test]
fn an_uncertain_root_is_frozen_and_only_that_one() {
    for end in ["lost before the start", "lost", "partial", "unexpected"] {
        let mut host = Host::new();
        let plan = host.proposal().freeze().unwrap();
        let operation = host.begin(&plan, &approve(&plan)).unwrap();
        let id = operation.record().operation().clone();
        match end {
            "lost before the start" => drop(operation),
            "lost" => drop(operation.start(None, || Ok(host.facts())).unwrap()),
            observed => {
                let mut effects = plan.proposal().effects.clone();
                if observed == "partial" {
                    effects.pop_first();
                } else {
                    effects.insert(add("surprise"));
                }
                let outcome = operation
                    .start(None, || Ok(host.facts()))
                    .unwrap()
                    .finish(effects, None)
                    .unwrap();
                assert_eq!(outcome.completion, Completion::Partial);
            }
        }
        let next = host.proposal().freeze().unwrap();
        let Err(BeginError::Frozen { operation, .. }) = host.begin(&next, &approve(&next)) else {
            panic!("{end}: not frozen");
        };
        assert_eq!(operation, id);
        // What only reads still answers, and the other root goes on.
        assert_eq!(host.operations().journal().records().unwrap().len(), 1);
        host.root = "ubuntu";
        let other = host.proposal().freeze().unwrap();
        drop(host.begin(&other, &approve(&other)).unwrap());

        // Somebody looks at the first one. Its record says so, and keeps what was there.
        let id = operation;
        let operations = host.operations();
        let reconcile = |observed: &[Effect]| {
            let observed = observed.iter().cloned().collect();
            let person = Actor::User { uid: 0 };
            operations.reconcile(&id, person, "jq is there".into(), &[], NOW, |_| {
                Ok(observed)
            })
        };
        let before = operations.journal().record(&id).unwrap().unwrap();
        let after = reconcile(&[add("jq")]).unwrap();
        assert_eq!(operations.journal().record(&id).unwrap().unwrap(), after);
        assert_eq!(after.outcome(), before.outcome());
        let (last, earlier) = after.history().split_last().unwrap();
        assert_eq!(earlier, before.history());
        assert!(matches!(&last.state, State::Reconciled { observed, .. } if observed.len() == 1));
        assert!(matches!(
            reconcile(&[]),
            Err(BeginError::NotFrozen(again)) if again == id
        ));
        // Another try needs a yes of its own.
        host.root = "host";
        assert!(matches!(
            host.begin(&plan, after.approval()),
            Err(BeginError::NotAuthorized(NotAuthorized::Used(_)))
        ));
        drop(host.begin(&next, &approve(&next)).unwrap());
    }
}

#[test]
fn a_running_operation_cannot_be_reconciled() {
    let host = Host::new();
    let plan = host.proposal().freeze().unwrap();
    let operation = host.begin(&plan, &approve(&plan)).unwrap();
    let id = operation.record().operation().clone();
    let lock = host.path("db.lck");
    let reconcile = |during: &dyn Fn()| {
        host.operations().reconcile(
            &id,
            Actor::User { uid: 0 },
            "looked at it".into(),
            &[NativeLock::Presence(lock.clone())],
            NOW,
            |_| {
                during();
                Ok(BTreeSet::new())
            },
        )
    };
    assert!(matches!(reconcile(&|| {}), Err(BeginError::Busy(_))));
    drop(operation);
    let begin = || fs::write(&lock, "").unwrap();
    assert!(matches!(reconcile(&begin), Err(BeginError::NativeBusy(path)) if path == lock));
    fs::remove_file(&lock).unwrap();
    assert!(reconcile(&|| {}).unwrap().is_settled());
    let nobody = "20260101T000000Z-0".parse().unwrap();
    assert!(matches!(
        host.operations().reconcile(
            &nobody,
            Actor::User { uid: 0 },
            "".into(),
            &[],
            NOW,
            |_| Ok(BTreeSet::new())
        ),
        Err(BeginError::NotFrozen(_))
    ));
}

/// Between the first look and the start a checkpoint is made, which takes time.
#[test]
fn a_change_during_the_checkpoint_ends_the_operation_without_a_start() {
    for change in ["another package", "a lock"] {
        let host = Host::new();
        let plan = host.proposal().freeze().unwrap();
        let approval = approve(&plan);
        let lock = host.path("db.lck");
        let operation = host
            .operations()
            .begin(
                &plan,
                &approval,
                &[NativeLock::Presence(lock.clone())],
                NOW,
                || Ok(host.facts()),
            )
            .unwrap();
        if change == "a lock" {
            fs::write(&lock, "").unwrap();
        } else {
            host.install("nano");
        }
        let error = operation.start(None, || Ok(host.facts())).unwrap_err();
        assert!(
            matches!(
                error,
                BeginError::NotAuthorized(NotAuthorized::StaleInventory { .. })
                    | BeginError::NativeBusy(_)
            ),
            "{error}"
        );
        // It never began, so its root is free, and its approval is used.
        let journal = host.operations().journal().clone();
        let record = journal.record(approval.operation()).unwrap().unwrap();
        assert!(matches!(
            record.history(),
            [first, last] if first.state == State::Approved
                && matches!(&last.state, State::Finished { outcome }
                    if outcome.completion == Completion::Unchanged
                        && outcome.message.as_ref().unwrap().as_str() == error.to_string())
        ));
        let next = host.proposal().freeze().unwrap();
        drop(host.begin(&next, &approve(&next)).unwrap());
    }
}

/// A restore puts an older `/` in the place of the current one, and keeps the other subvolumes that
/// the installer makes.
#[test]
fn the_records_are_not_in_what_a_restore_takes_back() {
    let installer = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../image/profile/airootfs/usr/local/bin/ferox-install");
    let installer = fs::read_to_string(installer).unwrap();
    let layout = installer
        .split_once("layout.3.subvolumes=")
        .and_then(|(_, rest)| rest.split('"').next())
        .unwrap();
    let (name, _) = layout
        .split(' ')
        .filter_map(|part| part.split_once(':'))
        .filter(|(_, place)| Path::new(OPERATIONS_DIRECTORY).starts_with(place))
        .max_by_key(|(_, place)| place.len())
        .unwrap();
    assert_eq!(name, "@log");
}

#[test]
fn a_damaged_or_newer_record_stops_every_change_and_stays_as_it_is() {
    let mut host = Host::new();
    let plan = host.proposal().freeze().unwrap();
    let operation = host.begin(&plan, &approve(&plan)).unwrap();
    let id = operation.record().operation().clone();
    operation.abandon("a first one".into()).unwrap();
    let path = host.path(&format!("operations/{id}.json"));
    let good = fs::read_to_string(&path).unwrap();
    host.root = "ubuntu";
    let next = host.proposal().freeze().unwrap();

    for (name, bad) in [
        ("cut", good[..good.len() / 2].to_owned()),
        ("empty", String::new()),
        ("zeros", "\0".repeat(good.len())),
        // Still a record, and yet not what was written.
        (
            "another time",
            good.replacen("\"at\": \"2", "\"at\": \"3", 1),
        ),
        (
            "another actor",
            good.replacen("\"uid\": 0", "\"uid\": 1", 1),
        ),
        (
            "newer",
            good.replacen("\"schemaVersion\": 1", "\"schemaVersion\": 2", 1),
        ),
        (
            "more",
            good.replacen("\"digest\"", "\"more\": 1, \"digest\"", 1),
        ),
    ] {
        assert_ne!(bad, good, "{name}");
        fs::write(&path, &bad).unwrap();
        let error = host.begin(&next, &approve(&next)).unwrap_err();
        assert!(matches!(error, BeginError::Journal(_)), "{name}: {error}");
        assert_eq!(fs::read_to_string(&path).unwrap(), bad, "{name}");
        let records = host.operations().journal().records().unwrap();
        assert!(matches!(records[..], [Err(_)]), "{name}");
    }

    // A good record in the place of another.
    fs::write(&path, &good).unwrap();
    fs::rename(&path, host.path("operations/20260101T000000Z-0.json")).unwrap();
    assert!(matches!(
        host.begin(&next, &approve(&next)),
        Err(BeginError::Journal(JournalError::OtherOperation { .. }))
    ));
    fs::rename(host.path("operations/20260101T000000Z-0.json"), &path).unwrap();
    drop(host.begin(&next, &approve(&next)).unwrap());
}

#[test]
fn the_lock_of_a_package_manager_is_waited_for_and_never_broken() {
    let host = Host::new();
    let plan = host.proposal().freeze().unwrap();
    let approval = approve(&plan);
    let (presence, flock) = (host.path("db.lck"), host.path("provider.lock"));
    let native = [
        NativeLock::Presence(presence.clone()),
        NativeLock::Flock(flock.clone()),
    ];
    let begin = |patience| {
        host.operations()
            .begin(&plan, &approval, &native, patience, || Ok(host.facts()))
    };
    let short = Duration::from_millis(200);

    fs::write(&presence, "").unwrap();
    let start = Instant::now();
    assert!(matches!(begin(short), Err(BeginError::NativeBusy(path)) if path == presence));
    assert!(start.elapsed() >= short);
    assert!(presence.exists());
    fs::remove_file(&presence).unwrap();

    let holder = fs::File::create(&flock).unwrap();
    holder.lock().unwrap();
    assert!(matches!(begin(short), Err(BeginError::NativeBusy(path)) if path == flock));
    assert!(!host.path("operations").exists());

    // Given back while Ferox waits.
    std::thread::scope(|scope| {
        scope.spawn(|| {
            std::thread::sleep(short);
            drop(holder);
        });
        drop(begin(Duration::from_secs(10)).unwrap());
    });
}

/// As pacman and Scud: the first lock is free at the first look, and taken while Ferox waits for the
/// second.
#[test]
fn a_lock_that_is_taken_while_another_is_waited_for_is_seen() {
    let host = Host::new();
    let plan = host.proposal().freeze().unwrap();
    let approval = approve(&plan);
    let (first, second) = (host.path("db.lck"), host.path("scud.lock"));
    let native = [
        NativeLock::Presence(first.clone()),
        NativeLock::Presence(second.clone()),
    ];
    let begin = |patience, during: &dyn Fn()| {
        host.operations()
            .begin(&plan, &approval, &native, patience, || {
                assert!(!first.exists() && !second.exists());
                during();
                Ok(host.facts())
            })
    };
    fs::write(&second, "").unwrap();
    std::thread::scope(|scope| {
        scope.spawn(|| {
            std::thread::sleep(Duration::from_millis(200));
            fs::write(&first, "").unwrap();
            fs::remove_file(&second).unwrap();
        });
        assert!(
            matches!(begin(Duration::from_secs(1), &|| {}), Err(BeginError::NativeBusy(path)) if path == first)
        );
    });
    fs::remove_file(&first).unwrap();

    // Taken during the look, so what was seen can be half of a change.
    let taken = || fs::write(&first, "").unwrap();
    assert!(matches!(begin(NOW, &taken), Err(BeginError::NativeBusy(path)) if path == first));
    assert!(!host.path("operations").exists());
    fs::remove_file(&first).unwrap();
    // The longest patience there is.
    drop(begin(Duration::MAX, &|| {}).unwrap());
}

/// Installs both packages of the plan, and says so after each step. The test below starts two.
#[test]
#[ignore = "a process of its own for the test below"]
fn install_in_a_process_of_its_own() {
    let directory = PathBuf::from(env::var_os("HOST").unwrap());
    let patience = Duration::from_millis(env::var("PATIENCE").unwrap().parse().unwrap());
    let plan = proposal(&directory, "host").freeze().unwrap();
    let begun = operations(&directory).begin(&plan, &approve(&plan), &[], patience, || {
        Ok(facts(&directory, "host"))
    });
    let operation = match begun {
        Ok(operation) => operation
            .start(None, || Ok(facts(&directory, "host")))
            .unwrap(),
        Err(error) => return println!("\nrefused: {error}"),
    };
    fs::write(directory.join("host/jq"), "1").unwrap();
    println!("\nhalf");
    std::io::stdin().read_line(&mut String::new()).unwrap();
    fs::write(directory.join("host/oniguruma"), "1").unwrap();
    operation
        .finish(plan.proposal().effects.clone(), None)
        .unwrap();
    println!("\ndone");
}

fn installer(host: &Host, patience: Duration) -> Child {
    Command::new(env::current_exe().unwrap())
        .args(["--exact", "install_in_a_process_of_its_own", "--ignored"])
        .arg("--nocapture")
        .env("HOST", host.directory.path())
        .env("PATIENCE", patience.as_millis().to_string())
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap()
}

/// The next thing that an installer says.
fn said(output: &mut impl BufRead) -> String {
    loop {
        let mut line = String::new();
        assert_ne!(output.read_line(&mut line).unwrap(), 0, "it said nothing");
        if ["half", "done", "refused"]
            .iter()
            .any(|word| line.starts_with(word))
        {
            return line.trim_end().to_owned();
        }
    }
}

#[test]
fn of_two_processes_one_waits_and_a_killed_one_leaves_the_root_frozen() {
    let host = Host::new();
    let mut first = installer(&host, NOW);
    let mut output = BufReader::new(first.stdout.take().unwrap());
    assert_eq!(said(&mut output), "half");

    // The first one is in the middle of its work.
    let second = installer(&host, NOW).wait_with_output().unwrap();
    assert_eq!(
        said(&mut &second.stdout[..]),
        "refused: another operation of Ferox works on `host`"
    );
    assert_eq!(packages(host.directory.path(), "host"), ["jq"]);

    // A third one waits for the lock. It gets it by the death of the first, and does not go on
    // where that one stopped.
    let mut third = installer(&host, Duration::from_secs(20));
    let mut waiting = BufReader::new(third.stdout.take().unwrap());
    std::thread::sleep(Duration::from_millis(300));
    assert!(third.try_wait().unwrap().is_none());
    first.kill().unwrap();
    first.wait().unwrap();
    let answer = said(&mut waiting);
    third.wait().unwrap();
    assert!(
        answer.contains("left `host` in a state that nobody has looked at"),
        "{answer}"
    );
    assert_eq!(packages(host.directory.path(), "host"), ["jq"]);
    let records = host.operations().journal().records().unwrap();
    let [Ok(record)] = &records[..] else {
        panic!("{records:?}");
    };
    assert!(record.outcome().is_none());
}
