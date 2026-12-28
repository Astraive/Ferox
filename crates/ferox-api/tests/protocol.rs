//! Requests over a real Unix socket pair, to a service that reads a made-up system.

use std::{
    ffi::OsString,
    fs,
    io::{Read, Write},
    net::Shutdown,
    os::unix::net::UnixStream,
    path::PathBuf,
    thread,
    time::Duration,
};

use ferox_api::{
    Client, ClientError, Consent, Diagnosis, ErrorCode, FrameError, History, Local,
    MAX_MESSAGE_BYTES, PROTOCOL, PackageChange, Protocol, Reconciliation, Refusal, Service, Stream,
    Transport, answer, read_frame, refuse, serve, write_frame,
};
use ferox_core::{
    Actor, Digest, Effect, EffectKind, Facts, Journal, OperationId, Operations, Plan, Proposal,
    Provider, Record, Status, Target, Timestamp,
};
use serde_json::{Value, json};
use tempfile::TempDir;

struct System(TempDir);

impl System {
    fn new() -> Self {
        let system = Self(tempfile::tempdir().unwrap());
        for (path, text) in [
            ("proc/sys/kernel/osrelease", "6.18.1-arch1-1\n"),
            ("proc/sys/kernel/arch", "x86_64\n"),
            ("etc/os-release", "ID=ferox\nVERSION_ID=0.1.0-alpha.1\n"),
        ] {
            let path = system.path(path);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(path, text).unwrap();
        }
        system
    }

    fn path(&self, name: &str) -> PathBuf {
        self.0.path().join(name)
    }

    fn journal(&self) -> Journal {
        Journal::new(self.path("operations"))
    }

    /// One recorded operation that changed nothing.
    fn operate(&self) -> OperationId {
        let target = Target {
            root: "host".parse().unwrap(),
            generation: "H0".parse().unwrap(),
        };
        let provider = Provider {
            name: "fixture".parse().unwrap(),
            major: 1,
            minor: 0,
        };
        let plan = Proposal {
            summary: "Install jq".into(),
            requester: Actor::User { uid: 1000 },
            target: target.clone(),
            provider: provider.clone(),
            policy: "1".parse().unwrap(),
            source: None,
            effects: [Effect {
                kind: EffectKind::Package,
                subject: "jq".to_owned(),
                before: None,
                after: Some("1".to_owned()),
            }]
            .into(),
            unknown_effects: vec![],
            limitations: vec![],
        }
        .freeze()
        .unwrap();
        let minute = Duration::from_secs(60);
        let root = Actor::User { uid: 0 };
        let approval = plan
            .approve(root, [EffectKind::Package].into(), minute, Timestamp::now())
            .unwrap();
        Operations::new(self.journal(), self.path("locks"))
            .begin(&plan, &approval, &[], minute, || {
                Ok(Facts {
                    target,
                    provider,
                    policy: "1".parse().unwrap(),
                    source: None,
                })
            })
            .unwrap()
            .abandon("only an example".into())
            .unwrap();
        approval.operation().clone()
    }
}

impl Service for System {
    fn status(&self) -> Result<Status, Refusal> {
        let nowhere = OsString::new();
        Ok(Status::read_from(
            self.0.path(),
            &nowhere,
            Duration::from_secs(1),
        ))
    }

    fn operation_record(&self, id: &OperationId) -> Result<Option<Record>, Refusal> {
        self.journal()
            .record(id)
            .map_err(|error| Refusal::new(ErrorCode::Failed, error.to_string()))
    }

    fn history(&self, _: Option<&OperationId>) -> Result<History, Refusal> {
        not_here()
    }

    fn diagnosis(&self, _: &OperationId) -> Result<Option<Diagnosis>, Refusal> {
        not_here()
    }

    fn preview_packages(&self, change: PackageChange) -> Result<Plan, Refusal> {
        // Says what arrived.
        let names: Vec<_> = change.install.iter().map(ToString::to_string).collect();
        Err(Refusal::new(
            ErrorCode::Stale,
            format!("{} {}", change.root, names.join(" ")),
        ))
    }

    fn waiting_plan(&self, _: &Digest) -> Result<Option<Plan>, Refusal> {
        not_here()
    }

    fn approve(&self, _: Consent) -> Result<Diagnosis, Refusal> {
        not_here()
    }

    fn reconcile(&self, _: Reconciliation) -> Result<Diagnosis, Refusal> {
        not_here()
    }
}

/// The daemon answers these, and its tests send them.
fn not_here<T>() -> Result<T, Refusal> {
    Err(Refusal::new(ErrorCode::Failed, "not here"))
}

/// Runs `client` against a server on the other end of a socket pair, and returns both results.
fn with_server<A>(
    system: &System,
    client: impl FnOnce(UnixStream) -> A,
) -> (A, Result<(), FrameError>) {
    let (here, mut there) = UnixStream::pair().unwrap();
    for stream in [&here, &there] {
        stream
            .set_read_timeout(Some(Duration::from_secs(10)))
            .unwrap();
    }
    thread::scope(|scope| {
        let server = scope.spawn(move || serve(system, &mut there));
        (client(here), server.join().unwrap())
    })
}

fn reply(system: &System, message: &Value) -> Value {
    serde_json::from_slice(&answer(system, message.to_string().as_bytes())).unwrap()
}

#[test]
fn a_status_and_a_record_cross_a_socket() {
    let system = System::new();
    let id = system.operate();
    let ((), served) = with_server(&system, |stream| {
        let mut client = Client::connect(Stream(stream)).unwrap();
        assert_eq!(client.server().protocol, PROTOCOL);
        let status = client.status().unwrap();
        assert_eq!(status, system.status().unwrap());
        assert_eq!(status.kernel.known().unwrap().release, "6.18.1-arch1-1");
        assert!(status.storage.known().is_none());
        let record = client.operation_record(&id).unwrap().unwrap();
        assert_eq!((record.operation(), record.is_settled()), (&id, true));
        let absent = "20260101T000000Z-0".parse().unwrap();
        assert_eq!(client.operation_record(&absent).unwrap(), None);
    });
    served.unwrap();
}

#[test]
fn the_same_client_works_without_a_socket() {
    let system = System::new();
    let id = system.operate();
    fs::write(system.path(&format!("operations/{id}.json")), "{}").unwrap();
    let mut client = Client::connect(Local(system)).unwrap();
    assert!(client.status().is_ok());
    let Err(ClientError::Refused(refusal)) = client.operation_record(&id) else {
        panic!("a damaged record was given out");
    };
    assert_eq!(refusal.code, ErrorCode::Failed);
}

/// The table of docs/architecture/rust-workspace.md, seen from a server of version 1.1.
#[test]
fn a_server_refuses_what_it_does_not_know() {
    let system = System::new();
    let good = json!({"protocol": {"major": 1, "minor": 0}, "id": 7, "operation": "status", "parameters": {}});
    let reply_to = |field: &str, value: Value| {
        let mut message = good.clone();
        message[field] = value;
        reply(&system, &message)
    };
    assert_eq!(reply(&system, &good)["id"], 7);
    let status = &reply(&system, &good)["answer"];
    assert_eq!(
        (&status["kind"], &status["schemaVersion"]),
        (&"ferox-status".into(), &1.into())
    );
    assert!(status["kernel"].is_object());
    // A later client that asks for nothing new.
    assert!(reply_to("protocol", json!({"major": 1, "minor": 3}))["answer"].is_object());

    let other = reply_to("protocol", json!({"major": 2, "minor": 0}));
    assert_eq!(other["error"]["code"], "unsupportedProtocol");
    assert_eq!(other["protocol"], json!({"major": 1, "minor": 1}));
    assert_eq!(other["id"], 7);
    // Another major version may look different in everything else.
    let other = reply(
        &system,
        &json!({"protocol": {"major": 2, "minor": 0}, "id": 7, "do": []}),
    );
    assert_eq!(other["error"]["code"], "unsupportedProtocol");

    for operation in ["run", "Status", ""] {
        let unknown = reply_to("operation", operation.into());
        assert_eq!(unknown["error"]["code"], "unknownOperation");
    }
    for (field, value) in [
        ("limit", json!(1)),
        ("parameters", json!({"root": "/"})),
        ("parameters", json!(null)),
        ("id", json!("seven")),
        ("protocol", json!("1.0")),
    ] {
        let malformed = reply_to(field, value.clone());
        assert_eq!(malformed["error"]["code"], "malformed", "{field}: {value}");
    }
    let mut record = good.clone();
    record["operation"] = "operationRecord".into();
    record["parameters"] = json!({"id": "../../../etc/shadow"});
    assert_eq!(reply(&system, &record)["error"]["code"], "malformed");
    for message in [&b"{"[..], b"", b"\xff", &b"[".repeat(100_000)] {
        let malformed: Value = serde_json::from_slice(&answer(&system, message)).unwrap();
        assert_eq!(malformed["error"]["code"], "malformed");
        assert_eq!(malformed["id"], Value::Null);
    }
}

#[test]
fn a_long_message_is_refused_and_ends_the_connection() {
    let system = System::new();
    let (code, served) = with_server(&system, |mut stream| {
        let length = u32::try_from(MAX_MESSAGE_BYTES + 1).unwrap();
        stream.write_all(&length.to_be_bytes()).unwrap();
        let reply = read_frame(&mut stream).unwrap().unwrap();
        assert!(read_frame(&mut stream).unwrap().is_none());
        serde_json::from_slice::<Value>(&reply).unwrap()["error"]["code"].clone()
    });
    assert_eq!(code, "tooLarge");
    assert!(matches!(served, Err(FrameError::TooLarge(_))));

    let ((), served) = with_server(&system, |mut stream| {
        stream.write_all(&[0, 0, 0, 9, b'{']).unwrap();
        stream.shutdown(Shutdown::Write).unwrap();
        assert_eq!(stream.read(&mut [0]).unwrap(), 0);
    });
    assert!(matches!(served, Err(FrameError::Io(_))));
}

/// Gives the same reply to everything.
struct Says(Value);

impl Transport for Says {
    fn exchange(&mut self, _: &[u8]) -> Result<Vec<u8>, FrameError> {
        Ok(self.0.to_string().into_bytes())
    }
}

#[test]
fn a_client_trusts_no_reply_that_does_not_fit() {
    let hello =
        json!({"protocol": {"major": 1, "minor": 3}, "operations": ["hello", "dance"], "later": 1});
    let connect = |protocol: Value, id: Value, name: &str, content: &Value| {
        Client::connect(Says(
            json!({"protocol": protocol, "id": id, name: content, "later": true}),
        ))
        .map(|client| client.server().clone())
    };
    let ours = json!({"major": 1, "minor": 3});
    let server = connect(ours.clone(), json!(0), "answer", &hello).unwrap();
    assert_eq!(server.protocol, Protocol { major: 1, minor: 3 });
    assert!(matches!(
        connect(
            json!({"major": 2, "minor": 0}),
            json!("x"),
            "outcome",
            &hello
        ),
        Err(ClientError::UnsupportedProtocol(Protocol { major: 2, .. }))
    ));
    assert!(matches!(
        connect(ours.clone(), json!(1), "answer", &hello),
        Err(ClientError::OtherReply)
    ));
    let refusal = json!({"code": "tomorrow", "message": "token=abc"});
    let Err(ClientError::Refused(refusal)) = connect(ours.clone(), json!(0), "error", &refusal)
    else {
        panic!("not refused");
    };
    assert_eq!(
        (refusal.code, refusal.message.as_str()),
        (ErrorCode::Other, "token=[hidden]")
    );
    assert!(matches!(
        connect(ours.clone(), json!(0), "answer", &json!({})),
        Err(ClientError::Malformed(_))
    ));

    // An operation that the server does not have is never sent.
    let reply = json!({"protocol": ours, "id": 0, "answer": hello});
    let mut client = Client::connect(Says(reply)).unwrap();
    assert!(matches!(
        client.status(),
        Err(ClientError::NotOffered("status"))
    ));
}

/// A server of version 1.3: the answers of `System`, changed by `change`.
struct Later<F>(System, F);

impl<F: Fn(&mut Value)> Transport for Later<F> {
    fn exchange(&mut self, message: &[u8]) -> Result<Vec<u8>, FrameError> {
        let mut reply: Value = serde_json::from_slice(&answer(&self.0, message)).unwrap();
        reply["protocol"]["minor"] = 3.into();
        reply["later"] = true.into();
        self.1(&mut reply["answer"]);
        Ok(reply.to_string().into_bytes())
    }
}

/// Each operation of 1.0 with a server of 1.3, as the table of the architecture page says.
#[test]
fn a_later_minor_version_works_and_a_later_document_is_named() {
    let system = System::new();
    let id = system.operate();
    let mut client = Client::connect(Later(system, |answer: &mut Value| {
        if answer.get("operations").is_some() {
            answer["protocol"]["minor"] = 3.into();
            answer["later"] = 1.into();
        }
    }))
    .unwrap();
    assert_eq!(client.server().protocol, Protocol { major: 1, minor: 3 });
    assert!(client.status().is_ok());
    assert!(client.operation_record(&id).unwrap().is_some());

    let system = System::new();
    let id = system.operate();
    let mut client = Client::connect(Later(system, |answer: &mut Value| {
        if answer.get("schemaVersion").is_some() {
            answer["schemaVersion"] = 2.into();
            answer["later"] = 1.into();
        }
    }))
    .unwrap();
    for (error, kind) in [
        (client.status().unwrap_err(), "ferox-status"),
        (client.operation_record(&id).unwrap_err(), "ferox-operation"),
    ] {
        assert!(matches!(&error, ClientError::UnsupportedDocument(_)));
        assert_eq!(
            error.to_string(),
            format!(
                "the answer cannot be used: this `{kind}` has schema version 2; this program knows only version 1"
            )
        );
    }

    // The version that this client knows, and yet not what the server wrote.
    let system = System::new();
    let id = system.operate();
    let mut client = Client::connect(Later(system, |answer: &mut Value| {
        if answer.get("approval").is_some() {
            answer["approval"]["approver"]["uid"] = 1.into();
        }
    }))
    .unwrap();
    assert!(matches!(
        client.operation_record(&id),
        Err(ClientError::Malformed(_))
    ));
}

#[test]
fn an_unfinished_reply_is_an_error() {
    let (here, mut there) = UnixStream::pair().unwrap();
    let server = thread::spawn(move || {
        read_frame(&mut there).unwrap();
        there.write_all(&[0, 0, 1, 0, b'{']).unwrap();
    });
    assert!(matches!(
        Client::connect(Stream(here)),
        Err(ClientError::Connection(FrameError::Io(_)))
    ));
    server.join().unwrap();
    // And a message that is too long is never sent.
    let mut sent = Vec::new();
    assert!(write_frame(&mut sent, &vec![b' '; MAX_MESSAGE_BYTES + 1]).is_err());
}

/// A name is all that a message can say about a package, and nobody can say who asks.
#[test]
fn a_request_for_a_change_holds_no_command_no_path_and_no_identity() {
    let system = System::new();
    let ask = |operation: &str, parameters: Value| {
        let protocol = json!({"major": 1, "minor": 1});
        let message = json!({"protocol": protocol, "id": 1, "operation": operation, "parameters": parameters});
        reply(&system, &message)["error"].clone()
    };
    let good = json!({"root": "host", "install": ["jq"], "remove": []});
    assert_eq!(
        ask("previewPackages", good.clone()),
        json!({"code": "stale", "message": "host jq"})
    );
    for (field, value) in [
        ("install", json!(["../../etc/shadow"])),
        ("install", json!(["/bin/sh"])),
        ("install", json!(["--overwrite=*"])),
        ("install", json!(["jq; reboot"])),
        ("root", json!("/mnt")),
        ("requester", json!({"kind": "user", "uid": 0})),
        ("command", json!("reboot")),
    ] {
        let mut parameters = good.clone();
        parameters[field] = value;
        assert_eq!(
            ask("previewPackages", parameters)["code"],
            "malformed",
            "{field}"
        );
    }
    let yes = json!({"fingerprint": Digest::of("").as_str(), "scope": ["package"]});
    assert_eq!(ask("approve", yes.clone())["code"], "failed");
    for (field, value) in [
        ("scope", json!(["everything"])),
        ("fingerprint", json!("sha256:0")),
        ("approver", json!({"kind": "user", "uid": 0})),
        ("plan", json!({})),
    ] {
        let mut parameters = yes.clone();
        parameters[field] = value;
        assert_eq!(ask("approve", parameters)["code"], "malformed", "{field}");
    }
    assert_eq!(
        ask("run", json!({"command": "id"}))["code"],
        "unknownOperation"
    );
}

#[test]
fn a_server_that_takes_no_more_connections_is_understood() {
    let (here, mut there) = UnixStream::pair().unwrap();
    refuse(&mut there, Refusal::new(ErrorCode::Busy, "full")).unwrap();
    drop(there);
    let Err(ClientError::Refused(refusal)) = Client::connect(Stream(here)) else {
        panic!("not refused");
    };
    assert_eq!(refusal, Refusal::new(ErrorCode::Busy, "full"));
}
