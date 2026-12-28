//! BRG-007 to BRG-013: which provider a host may use, and for what. The provider is a stand-in that
//! repeats made-up answers, so nothing here says anything about a real Scud.

use std::{
    collections::BTreeMap,
    fs,
    path::Path,
    sync::atomic::{AtomicBool, Ordering},
    thread,
    time::{Duration, Instant},
};

use ferox_core::{
    CompatibilityManifest, Digest, Hold, InstallReason, Installed, Inventory, Negotiation,
    PackageRecord, Pin, PinError, Requirement, Surface, Unresolved, check_statement,
    compare_inventories, from_json, negotiate, to_json,
};
use ferox_scud::{
    Admissions, Connection, REQUIREMENTS, Stop, TrustedTime, UseError, contract::Change,
    pacman_inventory,
};
use serde_json::{Value, json};

mod lab;

use lab::{
    ARCHITECTURE, StandIn, authority, bytes, compare, file, host_image, install, key, now, read,
    sign, statement, time,
};

const NO_CALLS: &str = "none: this only reads the documents";

fn table(negotiation: &Negotiation) -> Value {
    let row = |surface: Surface| (surface.to_string(), json!(negotiation.holds(surface)));
    Surface::ALL.into_iter().map(row).collect()
}

fn jq() -> Change {
    Change::Install {
        package: "jq".to_owned(),
    }
}

#[test]
fn brg_007_only_a_described_and_complete_surface_is_used() {
    let two_calls = bytes("fixtures/interface-two-calls.json");
    let control = negotiate(&two_calls, &REQUIREMENTS);
    let used = Surface::ALL.map(|surface| control.admits(surface));
    assert_eq!(used, [true, true, true, false, false, false]);
    assert_eq!(control.holds(Surface::NativeExecution), [Hold::NotOffered]);

    // Without a discovery nothing else counts either.
    let mut alone: Value = serde_json::from_slice(&two_calls).unwrap();
    alone["surfaces"]
        .as_object_mut()
        .unwrap()
        .remove("discovery");
    let alone = negotiate(alone.to_string().as_bytes(), &REQUIREMENTS);
    let after = Hold::After {
        surface: Surface::Discovery,
    };
    assert_eq!(alone.holds(Surface::Inventory), [after]);

    let label = bytes("fixtures/release-label.json");
    let negative = negotiate(&label, &REQUIREMENTS);
    for surface in Surface::ALL {
        assert!(matches!(
            &negative.holds(surface)[..],
            [Hold::NoDescriptor { .. }]
        ));
    }
    let case = |bytes: &[u8], negotiation| {
        json!({
            "provider": {"artifact": "none: a described interface without a program", "descriptor": Digest::of(bytes)},
            "operation": "every surface", "holds": table(&negotiation), "calls": NO_CALLS,
        })
    };
    compare(
        "BRG-007",
        "consumer-contract",
        case(&two_calls, control),
        case(&label, negative),
    );
}

/// The page that people read has a row for each requirement, with the same words.
#[test]
fn the_decision_table_of_the_page_is_the_one_of_the_program() {
    let page =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../docs/architecture/consumer-contract.md");
    let page = fs::read_to_string(page).unwrap();
    let list = |names: Vec<String>| match names.is_empty() {
        true => "none".to_owned(),
        false => names.join(", "),
    };
    for Requirement {
        surface,
        version,
        capabilities,
        receipt,
        after,
    } in REQUIREMENTS
    {
        let code = |name: &dyn ToString| format!("`{}`", name.to_string());
        let version = format!("{}.{} to {}.x", version.major, version.minor, version.major);
        let receipt = receipt.map_or("none".to_owned(), |receipt| {
            format!("{}.{} to {}.x", receipt.major, receipt.minor, receipt.major)
        });
        let row = format!(
            "| `{surface}` | {version} | {} | {receipt} | {} |",
            list(capabilities.iter().map(|name| code(name)).collect()),
            list(after.iter().map(|surface| code(surface)).collect())
        );
        assert!(page.contains(&row), "the page does not have: {row}");
    }
}

#[test]
fn brg_008_a_manifest_is_one_text_and_names_what_is_open() {
    let digests = read("fixtures/manifest-digests.json");
    let mut control = Vec::new();
    for (name, digest) in [
        ("manifest-host-only", "hostOnly"),
        ("manifest-with-provider", "withProvider"),
    ] {
        let text = bytes(&format!("fixtures/{name}.json"));
        let manifest: CompatibilityManifest = from_json(&text).unwrap();
        // Written and read again, in another order and without spaces.
        let written = to_json(&manifest).unwrap().to_string();
        let again: CompatibilityManifest = from_json(written.as_bytes()).unwrap();
        assert_eq!(again, manifest);
        assert_eq!(manifest.digest().unwrap().as_str(), digests[digest]);
        assert!(manifest.open_pins().is_empty());
        control.push(json!({
            "record": name, "digest": manifest.digest().unwrap(), "sameAsPython": true, "openPins": manifest.open_pins(),
            "hasProvider": manifest.provider.is_some(), "inventory": manifest.covers(Surface::Inventory).map(|pin| &pin.name),
        }));
    }
    assert_eq!(
        control[0]["inventory"],
        json!({"Err": {"notInManifest": "inventory"}})
    );

    let open: CompatibilityManifest =
        from_json(&bytes("fixtures/manifest-without-artifact.json")).unwrap();
    let refusal = open.covers(Surface::Inventory).unwrap_err();
    assert_eq!(refusal, Unresolved::Pins(vec![Pin::ProviderArtifact]));
    // It is another record, although both providers call themselves the same.
    assert_ne!(open.digest().unwrap().as_str(), digests["withProvider"]);

    // An extension has its own place, and the digest covers it.
    let mut other = read("fixtures/manifest-with-provider.json");
    other["extensions"]["more"] = 1.into();
    let extended: CompatibilityManifest = from_json(other.to_string().as_bytes()).unwrap();
    assert_ne!(extended.digest().unwrap().as_str(), digests["withProvider"]);
    other["more"] = 1.into();
    assert!(from_json::<CompatibilityManifest>(other.to_string().as_bytes()).is_err());

    let operation = "inventory";
    compare(
        "BRG-008",
        "compatibility-manifest",
        json!({"operation": operation, "records": control, "calls": NO_CALLS}),
        json!({"operation": operation, "record": "manifest-without-artifact", "openPins": open.open_pins(),
               "displayVersion": open.provider.as_ref().unwrap().display_version, "refusal": refusal.to_string(), "calls": NO_CALLS}),
    );
}

/// Reads the corpus in one directory: first that each file is the one of the index, and only then
/// what it means.
fn replay(corpus: &Path) -> Result<Value, String> {
    let index = fs::read(corpus.join("index.json")).unwrap();
    let revision = Digest::of(&index);
    let index: Value = serde_json::from_slice(&index).unwrap();
    let vectors = index["vectors"].as_array().unwrap();
    for vector in vectors {
        for part in ["wire", "meaning"] {
            let name = format!("{}.{part}.json", vector["name"].as_str().unwrap());
            if Digest::of(fs::read(corpus.join(&name)).unwrap()).as_str() != vector[part] {
                return Err(format!("the example {name} is not the one of the index"));
            }
        }
    }
    let scud = StandIn::new("fixtures/interface-every-surface.json");
    let connection = scud.connect().unwrap();
    let mut report = Vec::new();
    for vector in vectors {
        let name = vector["name"].as_str().unwrap();
        let command: Vec<_> = vector["command"]
            .as_array()
            .unwrap()
            .iter()
            .map(|word| word.as_str().unwrap())
            .collect();
        scud.answers(
            &command,
            &fs::read(corpus.join(format!("{name}.wire.json"))).unwrap(),
        );
        let read = |connection: &Connection| -> Result<Value, UseError> {
            Ok(match name {
                "inventory" => json!({"packages": connection.inventory(now())?.packages}),
                "dry-run" => {
                    let preview = connection.preview(now(), &jq())?;
                    json!({"plan": preview.plan, "isBlocked": preview.is_blocked})
                }
                "native-apply" => json!(connection.receipts(now())?),
                "isolated-root" => json!(connection.isolated_roots(now())?),
                other => panic!("nobody reads the example {other}"),
            })
        };
        let meaning = read(&connection).map_err(|error| format!("{name}: {error}"))?;
        let expected: Value =
            serde_json::from_slice(&fs::read(corpus.join(format!("{name}.meaning.json"))).unwrap())
                .unwrap();
        assert_eq!(meaning, expected, "{name}");
        report.push(json!({"example": name, "meaning": meaning, "decision": vector["decision"]}));
    }
    Ok(
        json!({"corpus": revision, "source": index["source"], "provider": scud.identity(), "examples": report, "calls": scud.calls()}),
    )
}

#[test]
fn brg_009_the_examples_are_read_the_same_everywhere_and_a_swapped_one_is_named() {
    let copies = [(); 2].map(|()| {
        let directory = tempfile::tempdir().unwrap();
        for entry in fs::read_dir(file("corpus")).unwrap() {
            let path = entry.unwrap().path();
            fs::copy(&path, directory.path().join(path.file_name().unwrap())).unwrap();
        }
        directory
    });
    let reports = copies
        .each_ref()
        .map(|directory| replay(directory.path()).unwrap());
    assert_eq!(reports[0], reports[1]);
    // The names that Scud gives are kept byte for byte.
    let wire = String::from_utf8(bytes("corpus/dry-run.wire.json")).unwrap();
    let plan = reports[0]["examples"][1]["meaning"]["plan"]
        .as_str()
        .unwrap();
    assert!(wire.contains(&format!("\"id\": \"{plan}\"")));

    let swapped = copies[0].path();
    fs::copy(
        swapped.join("native-apply.wire.json"),
        swapped.join("isolated-root.wire.json"),
    )
    .unwrap();
    let problem = replay(swapped).unwrap_err();
    assert_eq!(
        problem,
        "the example isolated-root.wire.json is not the one of the index"
    );
    let negative = json!({"operation": "the same", "problem": problem, "calls": "none: the provider was not asked"});
    compare(
        "BRG-009",
        "shared-contract-vectors",
        reports.into_iter().next().unwrap(),
        negative,
    );
}

fn installed(scud: &StandIn) -> Installed {
    Installed {
        host_image: host_image(),
        architecture: ARCHITECTURE.to_owned(),
        provider: scud.artifact(),
        descriptor: Digest::of(&scud.descriptor),
    }
}

#[test]
fn brg_010_a_signed_decision_counts_for_exactly_these_bytes() {
    let scud = StandIn::new("fixtures/interface-every-surface.json");
    let mut manifest = scud.manifest();
    manifest.surfaces = [Surface::Discovery, Surface::Inventory].into();
    let signed = sign(statement(&manifest, "test-1"), &key(1));
    let trusted = authority("test-1", &key(1));
    let check = |signed: &_, manifest: &_, installed: &_, surface| {
        check_statement(signed, manifest, installed, surface, &trusted)
    };

    let compatible = check(&signed, &manifest, &installed(&scud), Surface::Inventory).unwrap();
    assert_eq!(compatible.declaration, signed.statement.digest().unwrap());
    let other_surface = check(&signed, &manifest, &installed(&scud), Surface::Preview).unwrap_err();
    assert_eq!(
        other_surface,
        PinError::Unresolved(Unresolved::NotInManifest(Surface::Preview))
    );

    // The same version in its name, and one field of the interface is another one.
    let mut changed = StandIn::new("fixtures/interface-every-surface.json");
    changed.descriptor = String::from_utf8(changed.descriptor)
        .unwrap()
        .replace("\"install-reasons\"", "\"install-times\"")
        .into();
    let refusal = check(&signed, &manifest, &installed(&changed), Surface::Inventory).unwrap_err();
    assert_eq!(refusal, PinError::OtherDescriptor);
    let error = changed.connect_with(&manifest, &signed).unwrap_err();
    assert!(matches!(error, UseError::Pin(PinError::OtherDescriptor)));
    assert!(changed.calls().is_empty());

    // Everything else that a decision is bound to.
    let here = installed(&scud);
    let elsewhere = |change: fn(&mut Installed)| {
        let mut other = here.clone();
        change(&mut other);
        check(&signed, &manifest, &other, Surface::Inventory).unwrap_err()
    };
    assert_eq!(
        elsewhere(|other| other.provider = Digest::of("")),
        PinError::OtherProvider
    );
    assert_eq!(
        elsewhere(|other| other.host_image = Digest::of("")),
        PinError::OtherHost
    );
    assert_eq!(
        elsewhere(|other| other.architecture = "aarch64".to_owned()),
        PinError::OtherArchitecture
    );
    let mut other = manifest.clone();
    other.fixture_revision = Some(Digest::of(""));
    assert_eq!(
        check(&signed, &other, &here, Surface::Inventory),
        Err(PinError::OtherManifest)
    );
    let stranger = sign(signed.statement.clone(), &key(2));
    let mut wider = signed.clone();
    wider.statement.surfaces.insert(Surface::NativeExecution);
    let mut broken = signed.clone();
    broken.signature.replace_range(..2, "zz");
    for untrusted in [
        stranger,
        wider,
        broken,
        sign(statement(&manifest, "test-2"), &key(1)),
    ] {
        assert_eq!(
            check(&untrusted, &manifest, &here, Surface::Inventory),
            Err(PinError::Untrusted)
        );
    }

    let case = |scud: &StandIn, decision: Value| {
        json!({"operation": "inventory", "provider": scud.identity(), "manifest": manifest.digest().unwrap(),
               "declaration": signed.statement.digest().unwrap(), "decision": decision, "calls": scud.calls()})
    };
    compare(
        "BRG-010",
        "signed-interface-pin",
        case(
            &scud,
            json!({"compatible": compatible, "grantsExecution": false, "preview": other_surface.to_string()}),
        ),
        case(&changed, json!({"refusal": refusal.to_string()})),
    );
}

#[test]
fn brg_011_an_admission_ends_with_its_time_and_with_its_authority() {
    let scud = StandIn::new("fixtures/interface-every-surface.json");
    let manifest = scud.manifest();
    let first = sign(statement(&manifest, "test-1"), &key(1));
    let mut admissions = Admissions::new(authority("test-1", &key(1)));
    admissions
        .admit(&first, &manifest, &installed(&scud))
        .unwrap();
    let at = |admissions: &Admissions, text: &str| {
        admissions
            .at(Surface::Inventory, TrustedTime::Known(time(text)))
            .cloned()
    };
    let last_second = "2026-12-28T23:59:59Z";
    let before = at(&admissions, last_second).unwrap();
    assert_eq!(before.declaration, first.statement.digest().unwrap());

    // The boundaries themselves, and a clock that nobody trusts.
    let old = admissions.clone();
    let expired = at(&old, "2026-12-29T00:00:00Z").unwrap_err();
    assert_eq!(expired, Stop::Expired(time("2026-12-29T00:00:00Z")));
    assert!(at(&old, "2026-12-28T00:00:00Z").is_ok());
    assert!(matches!(
        at(&old, "2026-12-27T23:59:59Z"),
        Err(Stop::NotYet(_))
    ));
    let unknown = old
        .at(Surface::Inventory, TrustedTime::Unknown)
        .unwrap_err();
    assert_eq!(unknown, Stop::UnknownTime);

    // Another authority with other rules. The old decision has not expired, and counts no more.
    admissions.replace_authority(authority("test-2", &key(2)));
    let after_change = at(&admissions, last_second).unwrap_err();
    assert_eq!(after_change, Stop::NotAdmitted(Surface::Inventory));
    let untrusted = admissions.admit(&first, &manifest, &installed(&scud));
    assert_eq!(untrusted, Err(PinError::Untrusted));
    let second = sign(statement(&manifest, "test-2"), &key(2));
    admissions
        .admit(&second, &manifest, &installed(&scud))
        .unwrap();
    let after = at(&admissions, last_second).unwrap();
    assert_eq!(
        (after.policy.as_str(), &after.declaration),
        ("test-2", &second.statement.digest().unwrap())
    );
    assert_ne!(after.declaration, before.declaration);

    // The same through the connection: it stops before the program starts.
    let connection = scud.connect().unwrap();
    for time in [
        TrustedTime::Known(time("2026-12-29T00:00:00Z")),
        TrustedTime::Unknown,
    ] {
        assert!(matches!(
            connection.inventory(time),
            Err(UseError::Stopped(_))
        ));
    }
    assert!(scud.calls().is_empty());
    let use_of = |decision: &ferox_core::Compatible| json!({"declaration": decision.declaration, "policy": decision.policy});
    compare(
        "BRG-011",
        "pin-validity",
        json!({"operation": "inventory", "provider": scud.identity(), "at": last_second, "first": use_of(&before),
               "afterTheAuthorityChanged": {"oldDecision": after_change.to_string(), "newDecision": use_of(&after)},
               "calls": NO_CALLS}),
        json!({"operation": "inventory", "provider": scud.identity(), "expired": expired.to_string(), "unknownTime": unknown.to_string(),
               "calls": scud.calls()}),
    );
}

#[test]
fn brg_012_a_surface_is_there_only_with_everything_it_needs() {
    let scud = StandIn::new("fixtures/interface-every-surface.json");
    scud.answers(&["list"], &bytes("corpus/inventory.wire.json"));
    let connection = scud.connect().unwrap();
    // It has a later minor version, and a capability that nobody here knows.
    assert_eq!(connection.inventory(now()).unwrap().packages.len(), 2);
    let control = connection.negotiation().clone();
    assert!(control.admits(Surface::NativeExecution));

    // Each single thing that execution needs.
    let whole = read("fixtures/interface-every-surface.json");
    let without = |change: &dyn Fn(&mut Value)| {
        let mut other = whole.clone();
        change(&mut other["surfaces"]);
        let negotiation = negotiate(other.to_string().as_bytes(), &REQUIREMENTS);
        assert!(!negotiation.admits(Surface::NativeExecution));
        assert!(negotiation.admits(Surface::Discovery));
        negotiation.holds(Surface::NativeExecution)
    };
    for number in 0..3 {
        let hold = without(&|surfaces| {
            drop(
                surfaces["nativeExecution"]["capabilities"]
                    .as_array_mut()
                    .unwrap()
                    .remove(number),
            )
        });
        assert!(matches!(&hold[..], [Hold::MissingCapability { .. }]));
    }
    for (change, is_expected) in [
        (
            ("nativeExecution", "receipt", json!(null)),
            (|hold| matches!(hold, Hold::OtherReceipt { .. })) as fn(&Hold) -> bool,
        ),
        (
            (
                "nativeExecution",
                "version",
                json!({"major": 2, "minor": 0}),
            ),
            |hold| matches!(hold, Hold::OtherVersion { .. }),
        ),
        (("preview", "capabilities", json!([])), |hold| {
            matches!(
                hold,
                Hold::After {
                    surface: Surface::Preview
                }
            )
        }),
    ] {
        let (surface, field, value) = change;
        let holds = without(&|surfaces| surfaces[surface][field] = value.clone());
        assert!(holds.iter().any(is_expected), "{holds:?}");
    }

    let new = StandIn::new("fixtures/interface-unknown-duty.json");
    new.answers(
        &["install", "--dry-run", "jq"],
        &bytes("corpus/dry-run.wire.json"),
    );
    let connection = new.connect().unwrap();
    let negative = connection.negotiation().clone();
    assert_eq!(
        negative.holds(Surface::Inventory),
        [Hold::UnknownMandatory {
            name: "split-packages".to_owned()
        }]
    );
    assert!(matches!(
        &negative.holds(Surface::RecoveryReceipts)[..],
        [Hold::OtherReceipt { .. }]
    ));
    assert!(!negative.admits(Surface::NativeExecution));
    assert!(matches!(
        connection.inventory(now()),
        Err(UseError::Held { .. })
    ));
    assert!(matches!(
        connection.receipts(now()),
        Err(UseError::Held { .. })
    ));
    // What does not depend on them still works.
    assert!(connection.preview(now(), &jq()).is_ok());
    assert_eq!(new.calls(), ["--json install --dry-run jq"]);
    let case = |scud: &StandIn, negotiation| json!({"operation": "every surface", "provider": scud.identity(), "holds": table(&negotiation), "calls": scud.calls(), "executionCalls": 0});
    compare(
        "BRG-012",
        "surface-negotiation",
        case(&scud, control),
        case(&new, negative),
    );
}

/// A made-up database of pacman with one package that somebody asked for and one that it needs.
fn native() -> Inventory {
    let directory = tempfile::tempdir().unwrap();
    for (name, version, reason) in [
        ("nano", "8.7-1", ""),
        ("glibc", "2:2.42+r17-1", "%REASON%\n1\n\n"),
    ] {
        let entry = directory.path().join(format!("{name}-{version}"));
        fs::create_dir(&entry).unwrap();
        let text = format!(
            "%NAME%\n{name}\n\n%VERSION%\n{version}\n\n%ARCH%\nx86_64\n\n{reason}%VALIDATION%\npgp\n\n"
        );
        fs::write(entry.join("desc"), text).unwrap();
    }
    fs::write(directory.path().join("ALPM_DB_VERSION"), "9\n").unwrap();
    pacman_inventory(directory.path()).unwrap()
}

#[test]
fn brg_013_the_first_comparison_keeps_what_somebody_asked_for() {
    let scud = StandIn::new("fixtures/interface-every-surface.json");
    scud.answers(&["list"], &bytes("corpus/inventory.wire.json"));
    let connection = scud.connect().unwrap();
    let native = native();
    let provider = connection.inventory(now()).unwrap();
    let control = compare_inventories(&native, &provider);
    assert_eq!(control.kept_explicit, ["nano".to_owned()].into());
    assert_eq!(control.dependencies, ["glibc".to_owned()].into());
    assert!(control.differences.is_empty() && control.may_offer_cleanup);

    // The provider leaves the reason out for one, and has another architecture for the other.
    let mut wire = read("corpus/inventory.wire.json");
    let packages = wire["payload"]["packages"].as_array_mut().unwrap();
    packages[0].as_object_mut().unwrap().remove("reason");
    packages[1]["arch"] = "i686".into();
    scud.answers(&["list"], wire.to_string().as_bytes());
    let other = connection.inventory(now()).unwrap();
    let negative = compare_inventories(&native, &other);
    assert_eq!(negative.unknown_reason, ["glibc".to_owned()].into());
    assert_eq!(negative.kept_explicit, ["nano".to_owned()].into());
    assert_eq!(negative.differences.len(), 2);
    assert!(!negative.may_offer_cleanup);
    assert_ne!(negative.native, negative.provider);

    // One that only one side has is no more certain.
    let mut missing = provider.clone();
    missing.packages = BTreeMap::new();
    let nothing = compare_inventories(&native, &missing);
    assert!(nothing.dependencies.is_empty() && !nothing.may_offer_cleanup);
    let foreign = PackageRecord {
        architecture: "any".to_owned(),
        version: "1".to_owned(),
        reason: InstallReason::Dependency,
    };
    missing.packages = [("foreign".to_owned(), foreign)].into();
    assert!(
        compare_inventories(&native, &missing)
            .unknown_reason
            .contains("foreign")
    );

    let calls = scud.calls();
    assert_eq!(calls, ["--json list"; 2]);
    let case = |comparison, calls: &[String]| {
        json!({"operation": "inventory", "provider": scud.identity(), "comparison": comparison, "profileClaims": 0, "calls": calls,
               "target": "a made-up database of pacman and a stand-in; the run with the real ones is in the job `scud`"})
    };
    compare(
        "BRG-013",
        "inventory-rejoin",
        case(control, &calls[..1]),
        case(negative, &calls[1..]),
    );
}

#[test]
fn an_answer_that_does_not_fit_and_a_replaced_program_are_refused() {
    let scud = StandIn::new("fixtures/interface-every-surface.json");
    let connection = scud.connect().unwrap();
    let wire = read("corpus/inventory.wire.json");
    let said = |field: &str, value: Value| {
        let mut other = wire.clone();
        *other.pointer_mut(field).unwrap() = value;
        scud.answers(&["list"], other.to_string().as_bytes());
        connection.inventory(now()).unwrap_err().to_string()
    };
    for (field, value, expected) in [
        (
            "/schemaVersion",
            json!(2),
            "this result has schema version 2, and Ferox reads version 1",
        ),
        (
            "/operation",
            json!("search"),
            "the answer is about something else: it is of another command",
        ),
        (
            "/target/environmentId",
            json!("01-ubuntu"),
            "the answer is about something else: it is about another root",
        ),
        (
            "/payload/current",
            json!(false),
            "the answer is about something else: it is an old inventory",
        ),
        (
            "/status",
            json!("failed"),
            "Scud ended with `failed` and did not say why",
        ),
    ] {
        assert_eq!(said(field, value), expected);
    }
    scud.answers(&["list"], b"{");
    assert!(matches!(
        connection.inventory(now()),
        Err(UseError::Answer(_))
    ));

    let calls = scud.calls().len();
    for package in ["", "--plan", "jq nano", "jq\n"] {
        let change = Change::Remove {
            package: package.to_owned(),
        };
        assert!(matches!(
            connection.preview(now(), &change),
            Err(UseError::Selector(_))
        ));
    }
    // Somebody updates Scud while the connection is open.
    let path = scud.program().path;
    let mut program = fs::read_to_string(&path).unwrap();
    program.push('#');
    fs::write(&path, program).unwrap();
    assert!(matches!(
        connection.inventory(now()),
        Err(UseError::Replaced(_))
    ));
    assert_eq!(scud.calls().len(), calls);
}

#[test]
fn a_preview_of_something_else_is_refused() {
    let scud = StandIn::new("fixtures/interface-every-surface.json");
    let connection = scud.connect().unwrap();
    let whole = read("corpus/dry-run.wire.json");
    let preview = |change: &[(&str, Value)]| {
        let mut wire = whole.clone();
        for (field, value) in change {
            *wire.pointer_mut(field).unwrap() = value.clone();
        }
        scud.answers(&["install", "--dry-run", "jq"], wire.to_string().as_bytes());
        connection.preview(now(), &jq())
    };
    assert!(preview(&[]).is_ok());
    let root = json!({"environmentId": "env-other", "backend": "apt", "scope": "user"});
    for (field, value, expected) in [
        ("change", json!("remove"), "its plan is for another change"),
        ("package", json!("linux"), "its plan is for another package"),
        ("package", json!(null), "its plan is for another package"),
        ("target", root, "its plan is for another root"),
    ] {
        let refusal = preview(&[(&format!("/payload/plan/{field}"), value)]).unwrap_err();
        assert!(
            matches!(refusal, UseError::OtherAnswer(what) if what == expected),
            "{refusal}"
        );
    }

    // An update is about no single package.
    let mut wire = whole.clone();
    wire["operation"] = "update".into();
    wire["payload"]["plan"]["change"] = "update".into();
    scud.answers(&["update", "--dry-run"], wire.to_string().as_bytes());
    let refusal = connection.preview(now(), &Change::Update).unwrap_err();
    assert!(matches!(refusal, UseError::OtherAnswer(_)), "{refusal}");
    wire["payload"]["plan"]["package"] = Value::Null;
    scud.answers(&["update", "--dry-run"], wire.to_string().as_bytes());
    assert!(connection.preview(now(), &Change::Update).is_ok());
}

#[test]
fn an_inventory_that_has_a_package_twice_is_refused() {
    let scud = StandIn::new("fixtures/interface-every-surface.json");
    let connection = scud.connect().unwrap();
    let whole = read("corpus/inventory.wire.json");
    // A false record before the right one, or after it, and the same one twice.
    for (place, is_false) in [(0, true), (2, true), (1, false)] {
        let mut wire = whole.clone();
        let packages = wire["payload"]["packages"].as_array_mut().unwrap();
        let mut other = packages[0].clone();
        if is_false {
            other["arch"] = "i686".into();
            other["versionRaw"] = "0-1".into();
        }
        packages.insert(place, other);
        scud.answers(&["list"], wire.to_string().as_bytes());
        let refusal = connection.inventory(now()).unwrap_err();
        assert!(
            matches!(refusal, UseError::OtherAnswer("it has a package twice")),
            "{refusal}"
        );
    }

    let directory = tempfile::tempdir().unwrap();
    for version in ["0-1", "8.7-1"] {
        let entry = directory.path().join(format!("nano-{version}"));
        fs::create_dir(&entry).unwrap();
        let text = format!("%NAME%\nnano\n\n%VERSION%\n{version}\n\n%ARCH%\nx86_64\n");
        fs::write(entry.join("desc"), text).unwrap();
    }
    let refusal = pacman_inventory(directory.path()).unwrap_err().to_string();
    assert!(
        refusal.ends_with("another entry has this package too, in version 0-1"),
        "{refusal}"
    );
}

/// Asks a stand-in that does this after its answer for its inventory, and says how long it took.
fn inventory_of_one_that(does: &str) -> (Result<Inventory, UseError>, Duration) {
    let mut scud = StandIn::that_also("fixtures/interface-every-surface.json", does);
    scud.patience = Duration::from_secs(3);
    scud.answers(&["list"], &bytes("corpus/inventory.wire.json"));
    let connection = scud.connect().unwrap();
    let start = Instant::now();
    (connection.inventory(now()), start.elapsed())
}

#[test]
fn nothing_that_scud_starts_makes_an_answer_take_longer() {
    // What it leaves behind is stopped with it, so the answer is whole.
    let (answer, time) = inventory_of_one_that("sleep 30 &\n");
    assert_eq!(answer.unwrap().packages.len(), 2);
    assert!(time < Duration::from_secs(10), "{time:?}");
    // It cannot be stopped when it has left the group, and it may print more.
    for does in ["setsid sleep 30 &\nsleep 1\n", "sleep 30\n"] {
        let (answer, time) = inventory_of_one_that(does);
        assert!(
            matches!(&answer, Err(UseError::Run(error)) if error.kind() == std::io::ErrorKind::TimedOut),
            "{answer:?}"
        );
        assert!(time < Duration::from_secs(10), "{time:?}");
    }
}

#[test]
fn an_answer_counts_only_with_the_end_that_belongs_to_it() {
    let (answer, _) = inventory_of_one_that("kill -9 $$\n");
    let refusal = answer.unwrap_err();
    assert!(matches!(refusal, UseError::Run(_)), "{refusal}");
    assert!(refusal.to_string().contains("signal 9"), "{refusal}");

    let scud = StandIn::new("fixtures/interface-every-surface.json");
    let connection = scud.connect().unwrap();
    let mut wire = read("corpus/inventory.wire.json");
    let mut end = |status: &str, code: u8| {
        wire["status"] = status.into();
        wire["diagnostics"] = match status {
            "success" | "unchanged" => json!([]),
            _ => json!([{"severity": "error", "code": "made-up", "message": "no"}]),
        };
        scud.answers_with(&["list"], wire.to_string().as_bytes(), code);
        connection.inventory(now())
    };
    for (status, code) in [
        ("success", 0),
        ("rejected", 2),
        ("unchanged", 3),
        ("unauthorized", 4),
        ("verification-failed", 5),
        ("partial", 6),
        ("failed", 7),
        ("of a later version", 1),
    ] {
        let is_done = matches!(status, "success" | "unchanged");
        match end(status, code) {
            Ok(_) => assert!(is_done),
            Err(refusal) => assert!(
                !is_done && matches!(refusal, UseError::Refused { .. }),
                "{status}: {refusal}"
            ),
        }
        for other in (0..8).filter(|other| *other != code) {
            let refusal = end(status, other).unwrap_err();
            assert!(
                matches!(refusal, UseError::OtherEnd { .. }),
                "{status}, {other}: {refusal}"
            );
        }
    }
}

#[test]
fn a_program_that_takes_the_place_of_the_one_that_was_read_is_never_started() {
    let scud = StandIn::new("fixtures/interface-every-surface.json");
    scud.answers(&["list"], &bytes("corpus/inventory.wire.json"));
    let connection = scud.connect().unwrap();
    let program = scud.program().path;
    let (good, other, next) = (
        program.with_file_name("good"),
        program.with_file_name("other"),
        program.with_file_name("next"),
    );
    fs::hard_link(&program, &good).unwrap();
    install(b"#!/bin/sh\n: >\"$HOME/was-started\"\n", &other);
    let is_over = AtomicBool::new(false);
    let answers: Vec<_> = thread::scope(|scope| {
        scope.spawn(|| {
            while !is_over.load(Ordering::Relaxed) {
                for file in [&other, &good] {
                    fs::hard_link(file, &next).unwrap();
                    fs::rename(&next, &program).unwrap();
                }
            }
        });
        let answers = (0..300).map(|_| connection.inventory(now())).collect();
        is_over.store(true, Ordering::Relaxed);
        answers
    });
    assert!(!program.with_file_name("was-started").exists());
    assert!(answers.iter().any(Result::is_ok));
    for answer in answers {
        assert!(
            matches!(&answer, Ok(_) | Err(UseError::Replaced(_))),
            "{answer:?}"
        );
    }
}
