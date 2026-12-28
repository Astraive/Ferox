//! The real `feroxd` in a process of its own, asked over its real socket. Its root is a directory
//! for tests, and the test runs as the user of the daemon, who is an administrator.

use std::{
    env, fs,
    io::{Read, Write},
    os::unix::{
        fs::{FileTypeExt, PermissionsExt},
        net::UnixStream,
        process::{CommandExt, ExitStatusExt},
    },
    path::{Path, PathBuf},
    process::{Child, Command, Output, Stdio},
    thread,
    time::{Duration, Instant},
};

use ferox_api::{
    Client, ClientError, Consent, Diagnosis, ErrorCode, PackageChange, Reconciliation, Stage,
    Stream, read_frame, write_frame,
};
use ferox_core::{Actor, EffectKind, Plan};
use rustix::process::{Pid, Signal, geteuid, kill_process};
use serde_json::{Value, json};
use tempfile::TempDir;

type Asks = Client<Stream<UnixStream>>;

struct Host(TempDir);

struct Daemon {
    process: Child,
    socket: PathBuf,
}

impl Host {
    fn new() -> Self {
        let host = Self(tempfile::tempdir().unwrap());
        // So that another user can reach the socket in it.
        fs::set_permissions(host.0.path(), fs::Permissions::from_mode(0o755)).unwrap();
        for directory in ["fixture/available", "fixture/installed"] {
            fs::create_dir_all(host.path(directory)).unwrap();
        }
        for package in ["jq@1", "oniguruma@1", "nano@1"] {
            fs::write(host.path("fixture/available").join(package), package).unwrap();
        }
        host
    }

    fn path(&self, name: &str) -> PathBuf {
        self.0.path().join(name)
    }

    fn command(&self) -> Command {
        let mut command = Command::new(env!("CARGO_BIN_EXE_feroxd"));
        for (option, path) in [
            ("--socket", "run/feroxd.sock"),
            ("--records", "records"),
            ("--locks", "run/locks"),
            ("--fixture", "fixture"),
        ] {
            command.arg(option).arg(self.path(path));
        }
        command.stdin(Stdio::null()).stderr(Stdio::piped());
        command
    }

    fn start(&self) -> Daemon {
        let mut daemon = Daemon {
            process: self.command().spawn().unwrap(),
            socket: self.path("run/feroxd.sock"),
        };
        until("the daemon answers", || {
            assert!(daemon.process.try_wait().unwrap().is_none(), "it ended");
            UnixStream::connect(&daemon.socket).is_ok()
        });
        daemon
    }

    fn installed(&self) -> Vec<String> {
        let mut names: Vec<_> = fs::read_dir(self.path("fixture/installed"))
            .unwrap()
            .map(|entry| entry.unwrap().file_name().into_string().unwrap())
            .collect();
        names.sort();
        names
    }

    fn records(&self) -> usize {
        fs::read_dir(self.path("records")).map_or(0, Iterator::count)
    }

    /// The next copy of this package waits until somebody writes into it.
    fn make_wait(&self, package: &str) -> PathBuf {
        let path = self.path("fixture/available").join(package);
        fs::remove_file(&path).unwrap();
        assert!(
            Command::new("mkfifo")
                .arg(&path)
                .status()
                .unwrap()
                .success()
        );
        path
    }
}

impl Daemon {
    fn connect(&self) -> Asks {
        Client::connect(Stream(UnixStream::connect(&self.socket).unwrap())).unwrap()
    }

    fn signal(&self, signal: Signal) {
        let id = Pid::from_child(&self.process);
        kill_process(id, signal).unwrap();
    }

    fn ended(mut self) -> (Option<i32>, Option<i32>, String) {
        let status = self.process.wait().unwrap();
        let mut log = String::new();
        self.process
            .stderr
            .take()
            .unwrap()
            .read_to_string(&mut log)
            .unwrap();
        (status.code(), status.signal(), log)
    }
}

impl Drop for Daemon {
    fn drop(&mut self) {
        let _ = self.process.kill();
        let _ = self.process.wait();
    }
}

fn until(what: &str, mut is_so: impl FnMut() -> bool) {
    let start = Instant::now();
    while !is_so() {
        assert!(
            start.elapsed() < Duration::from_secs(20),
            "waited too long until {what}"
        );
        thread::sleep(Duration::from_millis(10));
    }
}

fn install(names: &[&str]) -> PackageChange {
    PackageChange {
        root: "fixture".parse().unwrap(),
        install: names.iter().map(|name| name.parse().unwrap()).collect(),
        remove: [].into(),
    }
}

fn yes(plan: &Plan) -> Consent {
    Consent {
        fingerprint: plan.fingerprint().clone(),
        scope: [EffectKind::Package].into(),
    }
}

fn refusal<T: std::fmt::Debug>(answer: Result<T, ClientError>) -> ErrorCode {
    match answer {
        Err(ClientError::Refused(refusal)) => refusal.code,
        other => panic!("not refused: {other:?}"),
    }
}

#[test]
fn an_approved_change_goes_through_the_daemon_once() {
    let host = Host::new();
    let daemon = host.start();
    let mut client = daemon.connect();
    let release = fs::read_to_string("/proc/sys/kernel/osrelease").unwrap();
    let status = client.status().unwrap();
    assert_eq!(status.kernel.known().unwrap().release, release.trim_end());

    // A plan writes nothing, and one that nobody approves ends with the daemon.
    let plan = client
        .preview_packages(install(&["jq", "oniguruma"]))
        .unwrap();
    let again = daemon.connect().waiting_plan(plan.fingerprint()).unwrap();
    assert_eq!(again.as_ref(), Some(&plan));
    assert_eq!((host.installed().len(), host.records()), (0, 0));

    let done = client.approve(yes(&plan)).unwrap();
    assert_eq!(done.entry.stage, Stage::Committed);
    assert_eq!(
        done.approver,
        Actor::User {
            uid: geteuid().as_raw()
        }
    );
    assert_eq!(host.installed(), ["jq@1", "oniguruma@1"]);
    let record = client
        .operation_record(&done.entry.operation)
        .unwrap()
        .unwrap();
    assert_eq!(record.plan(), &plan);

    // The same yes again, also after the system went back to what it was.
    assert_eq!(refusal(client.approve(yes(&plan))), ErrorCode::Stale);
    for package in host.installed() {
        fs::remove_file(host.path("fixture/installed").join(package)).unwrap();
    }
    assert_eq!(refusal(client.approve(yes(&plan))), ErrorCode::Stale);
    assert_eq!((host.installed().len(), host.records()), (0, 1));

    // Two at the same moment: one of them does it.
    let plan = client.preview_packages(install(&["nano"])).unwrap();
    let answers: Vec<_> = thread::scope(|scope| {
        let both = [(); 2].map(|()| {
            let mut client = daemon.connect();
            let consent = yes(&plan);
            scope.spawn(move || client.approve(consent).is_ok())
        });
        both.into_iter().map(|one| one.join().unwrap()).collect()
    });
    assert_eq!(answers.iter().filter(|&&is_done| is_done).count(), 1);
    assert_eq!(
        (host.installed(), host.records()),
        (vec!["nano@1".to_owned()], 2)
    );
}

#[test]
fn a_change_that_cannot_be_done_as_shown_is_not_begun() {
    let host = Host::new();
    let daemon = host.start();
    let mut client = daemon.connect();
    let plan = client.preview_packages(install(&["jq"])).unwrap();
    let no_scope = Consent {
        scope: [EffectKind::Reboot].into(),
        ..yes(&plan)
    };
    assert_eq!(refusal(client.approve(no_scope)), ErrorCode::NotAllowed);
    let elsewhere = PackageChange {
        root: "host".parse().unwrap(),
        ..install(&["jq"])
    };
    assert_eq!(
        refusal(client.preview_packages(elsewhere)),
        ErrorCode::Failed
    );
    assert_eq!(
        refusal(client.preview_packages(install(&["vim"]))),
        ErrorCode::Failed
    );

    // Somebody else has the package manager, and then has changed the root.
    fs::write(host.path("fixture/lock"), "").unwrap();
    assert_eq!(refusal(client.approve(yes(&plan))), ErrorCode::Busy);
    fs::write(host.path("fixture/installed/nano@1"), "").unwrap();
    fs::remove_file(host.path("fixture/lock")).unwrap();
    assert_eq!(refusal(client.approve(yes(&plan))), ErrorCode::Stale);
    assert_eq!(
        (host.installed(), host.records()),
        (vec!["nano@1".to_owned()], 0)
    );

    // One of two cannot be read: some of it was done, and the root waits for a person.
    let plan = client
        .preview_packages(install(&["jq", "oniguruma"]))
        .unwrap();
    let missing = host.path("fixture/available/oniguruma@1");
    fs::remove_file(&missing).unwrap();
    fs::create_dir(&missing).unwrap();
    let partial = client.approve(yes(&plan)).unwrap();
    assert_eq!(partial.entry.stage, Stage::Partial);
    assert_eq!(partial.observed.unwrap().len(), 1);
    assert!(partial.message.unwrap().as_str().contains("Is a directory"));
    let next = client.preview_packages(install(&["jq", "nano"]));
    assert!(next.is_err(), "nothing is left to do, so there is no plan");
}

/// Sends what no client of this crate would send.
fn raw(socket: &Path, message: &[u8]) -> Option<Value> {
    let mut stream = UnixStream::connect(socket).unwrap();
    stream.write_all(message).unwrap();
    stream.shutdown(std::net::Shutdown::Write).unwrap();
    let reply = read_frame(&mut stream).ok().flatten()?;
    Some(serde_json::from_slice(&reply).unwrap())
}

#[test]
fn a_message_that_is_no_request_changes_nothing() {
    let host = Host::new();
    let daemon = host.start();
    let plan = daemon.connect().preview_packages(install(&["jq"])).unwrap();
    let framed = |message: &Value| {
        let mut frame = Vec::new();
        write_frame(&mut frame, message.to_string().as_bytes()).unwrap();
        frame
    };
    let approve = |major: u16, extra: Value| {
        let mut parameters = json!({"fingerprint": plan.fingerprint(), "scope": ["package"]});
        parameters
            .as_object_mut()
            .unwrap()
            .extend(extra.as_object().unwrap().clone());
        framed(&json!({
            "protocol": {"major": major, "minor": 0}, "id": 1, "operation": "approve", "parameters": parameters
        }))
    };
    for (message, code) in [
        (approve(2, json!({})), "unsupportedProtocol"),
        (
            approve(1, json!({"approver": {"kind": "user", "uid": 0}})),
            "malformed",
        ),
        (approve(1, json!({"command": "/bin/sh"})), "malformed"),
        (framed(&json!("approve")), "malformed"),
        ([&u32::MAX.to_be_bytes()[..], b"{}"].concat(), "tooLarge"),
    ] {
        let reply = raw(&daemon.socket, &message).unwrap();
        assert_eq!(reply["error"]["code"], code, "{reply}");
    }
    let whole = approve(1, json!({}));
    for cut in [0, 2, 4, whole.len() - 1] {
        assert_eq!(raw(&daemon.socket, &whole[..cut]), None);
    }
    assert_eq!((host.installed().len(), host.records()), (0, 0));
    // After all that the daemon still works.
    assert_eq!(
        raw(&daemon.socket, &whole).unwrap()["answer"]["entry"]["stage"],
        "committed"
    );
}

/// Begins an operation that waits in the middle of its work, after the first package.
fn begin_and_wait(
    host: &Host,
    daemon: &Daemon,
) -> (Plan, thread::JoinHandle<Result<Diagnosis, ClientError>>) {
    let mut client = daemon.connect();
    let plan = client
        .preview_packages(install(&["jq", "oniguruma"]))
        .unwrap();
    let consent = yes(&plan);
    let work = thread::spawn(move || client.approve(consent));
    until("the first package is there", || {
        host.installed() == ["jq@1"]
    });
    (plan, work)
}

#[test]
fn a_killed_daemon_leaves_the_root_to_a_person_and_keeps_the_history() {
    let host = Host::new();
    let daemon = host.start();
    let first = daemon
        .connect()
        .preview_packages(install(&["nano"]))
        .unwrap();
    let first = daemon.connect().approve(yes(&first)).unwrap().entry;
    fs::remove_file(host.path("fixture/installed/nano@1")).unwrap();
    let forgotten = daemon
        .connect()
        .preview_packages(install(&["nano"]))
        .unwrap();
    let pipe = host.make_wait("oniguruma@1");
    let (plan, work) = begin_and_wait(&host, &daemon);
    daemon.signal(Signal::KILL);
    assert_eq!(daemon.ended().1, Some(9));
    assert!(matches!(
        work.join().unwrap(),
        Err(ClientError::Connection(_))
    ));
    fs::remove_file(&pipe).unwrap();
    fs::write(&pipe, "").unwrap();

    // The next one replaces the socket, knows both operations, and continues nothing.
    let daemon = host.start();
    let mut client = daemon.connect();
    let history = client.history(None).unwrap().entries;
    let lost = history
        .iter()
        .find(|entry| entry.operation != first.operation)
        .unwrap();
    assert_eq!((history.len(), lost.stage), (2, Stage::Open));
    assert!(history.contains(&first));
    assert_eq!(host.installed(), ["jq@1"]);
    let record = client.operation_record(&lost.operation).unwrap().unwrap();
    assert_eq!(record.plan(), &plan);
    for old in [&plan, &forgotten] {
        assert_eq!(refusal(client.approve(yes(old))), ErrorCode::Stale);
    }

    // The lock of the package manager stayed too. A person takes it away, and says so.
    let looked = || Reconciliation {
        operation: lost.operation.clone(),
        note: "removed the old lock".into(),
    };
    fs::remove_file(host.path("fixture/lock")).unwrap();
    let next = client.preview_packages(install(&["nano"])).unwrap();
    assert_eq!(refusal(client.approve(yes(&next))), ErrorCode::Failed);
    let diagnosis = client.reconcile(looked()).unwrap();
    assert_eq!(diagnosis.entry.stage, Stage::Reconciled);
    assert_eq!(diagnosis.observed.unwrap().len(), 1);
    assert_eq!(refusal(client.reconcile(looked())), ErrorCode::Failed);
    let next = client.preview_packages(install(&["nano"])).unwrap();
    assert_eq!(
        client.approve(yes(&next)).unwrap().entry.stage,
        Stage::Committed
    );
    assert_eq!(host.installed(), ["jq@1", "nano@1"]);

    drop(client);
    daemon.signal(Signal::TERM);
    let (code, _, log) = daemon.ended();
    assert_eq!(code, Some(0));
    assert!(
        log.contains(&format!(
            "operation {} left `fixture` uncertain",
            lost.operation
        )),
        "{log}"
    );
}

#[test]
fn a_daemon_that_is_stopped_ends_its_operation_first() {
    let host = Host::new();
    let daemon = host.start();
    let pipe = host.make_wait("oniguruma@1");
    let (_, work) = begin_and_wait(&host, &daemon);
    let mut reader = daemon.connect();
    daemon.signal(Signal::TERM);
    thread::sleep(Duration::from_millis(300));
    // It still answers, and the operation is still there.
    let history = reader.history(None).unwrap();
    assert_eq!(history.entries[0].stage, Stage::Open);
    fs::write(pipe, "the content").unwrap();
    assert_eq!(daemon.ended().0, Some(0));
    // The answer can be cut off by the end of the process. The record is not.
    let _ = work.join().unwrap();
    assert!(!host.path("run/feroxd.sock").exists());
    assert_eq!(host.installed(), ["jq@1", "oniguruma@1"]);
    let daemon = host.start();
    let history = daemon.connect().history(None).unwrap();
    assert_eq!(history.entries[0].stage, Stage::Committed);
}

#[test]
fn only_one_daemon_serves_a_socket_and_it_takes_nothing_else_away() {
    let host = Host::new();
    let daemon = host.start();
    let second: Output = host.command().output().unwrap();
    assert_eq!(second.status.code(), Some(1));
    let said = String::from_utf8(second.stderr).unwrap();
    assert!(said.contains("another feroxd serves here"), "{said}");
    assert!(daemon.connect().status().is_ok());
    let socket = daemon.socket.clone();
    drop(daemon);
    assert!(
        fs::symlink_metadata(&socket)
            .unwrap()
            .file_type()
            .is_socket()
    );

    fs::remove_file(&socket).unwrap();
    fs::write(&socket, "mine").unwrap();
    let refused = host.command().output().unwrap();
    assert_eq!(refused.status.code(), Some(1));
    assert_eq!(fs::read_to_string(&socket).unwrap(), "mine");
}

/// What another user does. It runs in a process of that user, for the test below.
#[test]
#[ignore = "a process of its own for the test below"]
fn as_another_user() {
    let socket = env::var_os("SOCKET").unwrap();
    let fingerprint = env::var("FINGERPRINT").unwrap().parse().unwrap();
    let connect = || Client::connect(Stream(UnixStream::connect(&socket).unwrap()));
    let mut client = connect().unwrap();
    assert!(client.status().is_ok());
    // The plan of root is not there for this user, and only root can say yes to the own one.
    assert_eq!(client.waiting_plan(&fingerprint).unwrap(), None);
    let own = client.preview_packages(install(&["jq"])).unwrap();
    assert_eq!(own.proposal().requester, Actor::User { uid: 65534 });
    for fingerprint in [&fingerprint, own.fingerprint()] {
        let consent = Consent {
            fingerprint: fingerprint.clone(),
            scope: [EffectKind::Package].into(),
        };
        assert_eq!(refusal(client.approve(consent)), ErrorCode::NotAllowed);
    }
    let history = client.history(None).unwrap();
    assert_eq!((history.entries.len(), history.hidden), (0, 1));
    let operation: ferox_core::OperationId = env::var("OPERATION").unwrap().parse().unwrap();
    assert_eq!(client.diagnosis(&operation).unwrap(), None);
    assert_eq!(
        refusal(client.operation_record(&operation)),
        ErrorCode::NotAllowed
    );
    let note = "mine".into();
    let looked = Reconciliation { operation, note };
    assert_eq!(refusal(client.reconcile(looked)), ErrorCode::NotAllowed);

    // One user cannot take all connections.
    let more: Vec<_> = (0..7).map(|_| connect().unwrap()).collect();
    assert_eq!(refusal(connect().map(drop)), ErrorCode::Busy);
    drop(more);
    until("a place is free again", || connect().is_ok());
    // Nor is one that is held open in the way of root.
    println!("ready");
    let mut held: Vec<_> = (0..7)
        .map(|_| UnixStream::connect(&socket).unwrap())
        .collect();
    held[0].write_all(&[0, 0]).unwrap();
    std::io::stdin().read_line(&mut String::new()).unwrap();
}

#[test]
#[ignore = "needs root, to become another user"]
fn another_user_can_ask_and_change_nothing() {
    assert!(geteuid().is_root(), "this test has to run as root");
    let host = Host::new();
    let daemon = host.start();
    let mut client = daemon.connect();
    let plan = client.preview_packages(install(&["oniguruma"])).unwrap();
    let operation = client.approve(yes(&plan)).unwrap().entry.operation;
    let waiting = client.preview_packages(install(&["nano"])).unwrap();

    // The directory of the build can be closed to other users.
    let program = host.path("test");
    fs::copy(env::current_exe().unwrap(), &program).unwrap();
    let mut other = Command::new(program)
        .args(["--exact", "as_another_user", "--ignored", "--nocapture"])
        .env("SOCKET", &daemon.socket)
        .env("FINGERPRINT", waiting.fingerprint().as_str())
        .env("OPERATION", operation.as_str())
        .uid(65534)
        .gid(65534)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut said = Vec::new();
    let mut stdout = other.stdout.take().unwrap();
    let mut byte = [0];
    while !said.ends_with(b"ready\n") && stdout.read(&mut byte).unwrap() == 1 {
        said.push(byte[0]);
    }
    assert!(
        said.ends_with(b"ready\n"),
        "{}",
        String::from_utf8_lossy(&said)
    );
    assert!(daemon.connect().status().is_ok());
    drop(other.stdin.take());
    assert!(other.wait().unwrap().success());
    assert_eq!(
        (host.installed(), host.records()),
        (vec!["oniguruma@1".to_owned()], 1)
    );
    // What another user asked for is not in the way either.
    assert_eq!(
        client.approve(yes(&waiting)).unwrap().entry.stage,
        Stage::Committed
    );
}
