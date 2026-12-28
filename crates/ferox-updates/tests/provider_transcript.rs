//! OSI-190: the host's side of the contract with the adapter for Scud, and through it with a
//! program. The first test has a stand-in, and shows only what the adapter does. The second one
//! has the real Scud of one revision, in a root that is thrown away:
//! `crates/ferox-updates/tests/arch-root/pinned_scud.py` starts it. Both have one conversation, and
//! compare it with the same written one.

use std::{
    collections::BTreeSet, env, fs, os::unix::fs::PermissionsExt, path::Path, time::Duration,
};

use ed25519_dalek::{Signer, SigningKey};
use ferox_core::{
    Comparison, CompatibilityManifest, Digest, InstallReason, ProviderPin, Role, SignedStatement,
    Statement, Surface, Timestamp, compare_inventories,
};
use ferox_scud::{
    Authority, Connection, Pinned, Program, TrustedTime,
    contract::{Change, ToProvider},
    pacman_inventory,
};
use ferox_updates::{Meaning, Session};
use serde_json::{Value, json};

const PATIENCE: Duration = Duration::from_secs(120);
const INTERFACE: &[u8] = include_bytes!("../../ferox-scud/interfaces/scud.json");
/// Everything that this case may use. Execution is not in it.
const SURFACES: [Surface; 5] = [
    Surface::Discovery,
    Surface::Inventory,
    Surface::Preview,
    Surface::IsolatedRoots,
    Surface::RecoveryReceipts,
];

/// Signs a decision about this one program with a key that nobody trusts elsewhere.
fn connect(program: Program) -> Connection {
    let artifact = Digest::of(fs::read(&program.path).unwrap());
    let host_image = Digest::of("no image: a root for tests");
    let manifest = CompatibilityManifest {
        host_image: Some(host_image.clone()),
        architecture: "x86_64".to_owned(),
        provider: Some(ProviderPin {
            name: "scud".parse().unwrap(),
            display_version: "scud".into(),
            artifact: Some(artifact),
            descriptor: Some(Digest::of(INTERFACE)),
        }),
        surfaces: SURFACES.into(),
        fixture_revision: Some(Digest::of(include_bytes!(
            "provider-transcript/expected.json"
        ))),
        extensions: serde_json::Map::new(),
    };
    let time = |text: &str| -> Timestamp { text.parse().unwrap() };
    let statement = Statement {
        manifest: manifest.digest().unwrap(),
        role: Role::Consumer,
        architecture: manifest.architecture.clone(),
        surfaces: manifest.surfaces.clone(),
        policy: "test-1".parse().unwrap(),
        valid_from: time("2026-01-01T00:00:00Z"),
        valid_until: time("2036-01-01T00:00:00Z"),
    };
    let key = SigningKey::from_bytes(&[1; 32]);
    let public = key.verifying_key().to_bytes();
    let signature = key.sign(&statement.signed_bytes().unwrap()).to_bytes();
    let signed = SignedStatement {
        statement,
        key: Digest::of(public),
        signature: signature.iter().map(|byte| format!("{byte:02x}")).collect(),
    };
    let pinned = Pinned {
        manifest: &manifest,
        descriptor: INTERFACE,
        statement: &signed,
        host_image: &host_image,
        architecture: "x86_64",
    };
    let authority = Authority::new("test-1".parse().unwrap(), &[public]);
    Connection::open(program, "this-machine".parse().unwrap(), pinned, authority).unwrap()
}

fn now() -> TrustedTime {
    TrustedTime::Known(Timestamp::now())
}

/// One conversation: the greeting, a plan that needs too much, a preview, the same preview again,
/// one that Scud holds, and one of a package that nobody has. Nothing is applied.
fn converse(connection: &Connection) -> Vec<Value> {
    let (mut session, hello) = Session::new("this-machine".parse().unwrap());
    let mut transcript = Vec::new();
    let mut exchange = |session: &mut Session, message: ToProvider| {
        let answer = connection.answer(now(), &message).unwrap();
        let answer = serde_json::to_value(answer).unwrap();
        let meaning = session.receive(&answer);
        let ended = match meaning {
            Meaning::Agreed(_) => "agreed",
            Meaning::Previewed { .. } => "previewed",
            Meaning::Ended { .. } => "ended",
            other => panic!("{other:?}"),
        };
        transcript.push(json!({"host": message, "provider": answer, "meaning": ended}));
    };
    exchange(&mut session, hello);
    let needs = |names: &[&str]| -> BTreeSet<String> {
        names.iter().map(|&name| name.to_owned()).collect()
    };
    let ask = |session: &mut Session, request: &str, needs: &BTreeSet<String>, change| {
        let plan = Digest::of(request);
        let request = request.parse().unwrap();
        session.preview(request, plan, "host".parse().unwrap(), needs, change)
    };
    let package = |name: &str| name.to_owned();
    let install = |name| Change::Install {
        package: package(name),
    };
    let held = ask(
        &mut session,
        "too-much",
        &needs(&["scoped-cancel"]),
        install("tree"),
    )
    .unwrap_err();
    let read = needs(&["preview-writes-nothing", "stable-plan-id"]);
    for (request, change) in [
        ("first", install("tree")),
        ("again", install("tree")),
        (
            "held-by-scud",
            Change::Remove {
                package: package("glibc"),
            },
        ),
        ("unknown", install("no-such-package-anywhere")),
    ] {
        let message = ask(&mut session, request, &read, change).unwrap();
        exchange(&mut session, message);
    }
    transcript.push(json!({"notAsked": held}));
    transcript
}

/// Scud's ID of a plan depends on the packages of the day, so the written conversation has a word
/// in its place. Both previews of one change have to have the same.
fn without_plan_ids(transcript: &[Value]) -> Vec<Value> {
    let id = |number: usize| {
        transcript[number]["provider"]["providerPlan"]
            .as_str()
            .unwrap()
    };
    assert_eq!(id(1), id(2));
    let is_plan = |text: &str| text.starts_with("1-") && text.len() == 93;
    assert!(is_plan(id(1)), "{}", id(1));
    let text = Value::from(transcript)
        .to_string()
        .replace(id(1), "<plan of scud>");
    let mut transcript: Vec<Value> = serde_json::from_str(&text).unwrap();
    for line in &mut transcript {
        // For people, and other words in the next version.
        if let Some(detail) = line.pointer_mut("/provider/detail") {
            assert!(!detail.as_str().unwrap().is_empty());
            *detail = "<words>".into();
        }
    }
    transcript
}

fn expected() -> Vec<Value> {
    let written: Value =
        serde_json::from_slice(include_bytes!("provider-transcript/expected.json")).unwrap();
    written["conversation"].as_array().unwrap().clone()
}

#[test]
fn the_adapter_says_what_was_written_with_a_stand_in() {
    let directory = tempfile::tempdir().unwrap();
    let scud = Path::new(env!("CARGO_MANIFEST_DIR")).join("../ferox-scud/tests");
    let program = directory.path().join("scud");
    fs::copy(scud.join("fixtures/scud-stand-in.sh"), &program).unwrap();
    fs::set_permissions(&program, fs::Permissions::from_mode(0o755)).unwrap();
    let answers = directory.path().join("answers");
    fs::create_dir(&answers).unwrap();
    let mut plan: Value =
        serde_json::from_slice(&fs::read(scud.join("corpus/dry-run.wire.json")).unwrap()).unwrap();
    plan["payload"]["plan"]["package"] = "tree".into();
    let mut blocked = plan.clone();
    blocked["payload"]["plan"]["change"] = "remove".into();
    blocked["payload"]["plan"]["package"] = "glibc".into();
    blocked["operation"] = "remove".into();
    blocked["payload"]["plan"]["blockers"] =
        json!([{"code": "required-by", "message": "bash needs it"}]);
    let unknown = json!({
        "schemaVersion": 1, "operation": "install", "status": "rejected", "target": null, "payload": null,
        "diagnostics": [{"severity": "error", "code": "package-not-found", "domain": "request", "retry": "never", "message": "none has it"}],
    });
    for (name, answer) in [
        ("--json-install---dry-run-tree.json", &plan),
        ("--json-remove---dry-run-glibc.json", &blocked),
        (
            "--json-install---dry-run-no-such-package-anywhere.json",
            &unknown,
        ),
    ] {
        fs::write(answers.join(name), answer.to_string()).unwrap();
    }
    let unknown = "--json-install---dry-run-no-such-package-anywhere.exit";
    fs::write(answers.join(unknown), "2").unwrap();
    let connection = connect(Program {
        path: program,
        state: directory.path().to_owned(),
        patience: PATIENCE,
    });
    assert_eq!(without_plan_ids(&converse(&connection)), expected());
    let calls = fs::read_to_string(directory.path().join("calls")).unwrap();
    assert_eq!(
        calls.lines().collect::<Vec<_>>(),
        [
            "--json install --dry-run tree",
            "--json install --dry-run tree",
            "--json remove --dry-run glibc",
            "--json install --dry-run no-such-package-anywhere"
        ]
    );
}

fn told(name: &str) -> String {
    env::var(name).unwrap_or_else(|_| panic!("{name} is not set: pinned_scud.py starts this"))
}

/// Prints everything that it saw as one line of JSON, for whoever watches from outside.
#[test]
#[ignore = "needs the pinned Scud in a root that is thrown away"]
fn the_real_scud_of_one_revision_answers_the_same() {
    let interface: Value = serde_json::from_slice(INTERFACE).unwrap();
    assert_eq!(interface["extensions"]["revision"], told("SCUD_REVISION"));
    let connection = connect(Program {
        path: told("SCUD").into(),
        state: told("SCUD_STATE").into(),
        patience: PATIENCE,
    });
    assert_eq!(connection.program_digest().as_str(), told("SCUD_DIGEST"));
    assert!(!connection.negotiation().admits(Surface::NativeExecution));

    let transcript = converse(&connection);
    assert_eq!(without_plan_ids(&transcript), expected());
    let native = pacman_inventory(Path::new("/var/lib/pacman/local")).unwrap();
    let provider = connection.inventory(now()).unwrap();
    let comparison: Comparison = compare_inventories(&native, &provider);
    // The same answer, as if Scud had left out one reason and named another architecture.
    let mut other = provider.clone();
    for (name, record) in &mut other.packages {
        match name.as_str() {
            "ferox-needed" => record.reason = InstallReason::Unknown,
            "ferox-asked-for" => record.architecture = "i686".to_owned(),
            _ => {}
        }
    }
    let doubtful = compare_inventories(&native, &other);
    println!(
        "TRANSCRIPT {}",
        json!({
            "interface": Digest::of(INTERFACE), "program": connection.program_digest(), "conversation": transcript,
            "executionHeldFor": connection.negotiation().holds(Surface::NativeExecution), "comparison": comparison, "doubtful": doubtful,
            "receipts": connection.receipts(now()).unwrap(), "isolatedRoots": connection.isolated_roots(now()).unwrap(),
        })
    );
}
