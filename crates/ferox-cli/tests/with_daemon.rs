//! `feroxctl` with the real `feroxd`, as root and as another user.

use std::{
    collections::BTreeSet,
    env, fs,
    os::unix::{fs::PermissionsExt, process::CommandExt},
    path::{Path, PathBuf},
    process::{Child, Command, Output, Stdio},
    thread,
    time::{Duration, Instant},
};

use ferox_core::{
    Actor, Effect, EffectKind, Facts, Journal, Operations, Proposal, Provider, Target, Timestamp,
};
use serde_json::Value;
use tempfile::TempDir;

const NOBODY: u32 = 65534;
/// Each is in a record of the test below, and none may come out.
const SECRETS: [&str; 6] = ["hunter2", "abc123", "ghp_", "ada", "Divorce", "MIIEvQ"];

struct Host {
    directory: TempDir,
    daemon: Option<Child>,
}

impl Host {
    fn new() -> Self {
        let directory = tempfile::tempdir().unwrap();
        fs::set_permissions(directory.path(), fs::Permissions::from_mode(0o755)).unwrap();
        let host = Self {
            directory,
            daemon: None,
        };
        for directory in ["fixture/available", "fixture/installed"] {
            fs::create_dir_all(host.path(directory)).unwrap();
        }
        fs::write(host.path("fixture/available/jq@1"), "").unwrap();
        // The directory of the build can be closed to other users.
        fs::copy(env!("CARGO_BIN_EXE_feroxctl"), host.path("feroxctl")).unwrap();
        host
    }

    fn path(&self, name: &str) -> PathBuf {
        self.directory.path().join(name)
    }

    fn operations(&self) -> Operations {
        Operations::new(Journal::new(self.path("records")), self.path("locks"))
    }

    fn start(&mut self) {
        let program = Path::new(env!("CARGO_BIN_EXE_feroxctl")).with_file_name("feroxd");
        assert!(
            program.exists(),
            "build the workspace first, for {}",
            program.display()
        );
        let mut command = Command::new(program);
        for name in ["socket", "records", "locks", "fixture"] {
            command.arg(format!("--{name}")).arg(self.path(name));
        }
        self.daemon = Some(command.stderr(Stdio::null()).spawn().unwrap());
        let start = Instant::now();
        while !self.ask(0, &["history"]).status.success() {
            assert!(
                start.elapsed() < Duration::from_secs(20),
                "the daemon does not answer"
            );
            thread::sleep(Duration::from_millis(10));
        }
    }

    fn ask(&self, uid: u32, arguments: &[&str]) -> Output {
        Command::new(self.path("feroxctl"))
            .arg("--socket")
            .arg(self.path("socket"))
            .args(arguments)
            .uid(uid)
            .gid(uid)
            .current_dir("/")
            .output()
            .unwrap()
    }

    fn text(&self, uid: u32, arguments: &[&str]) -> String {
        let output = self.ask(uid, arguments);
        assert!(output.status.success(), "{output:?}");
        String::from_utf8(output.stdout).unwrap()
    }

    fn refused(&self, uid: u32, arguments: &[&str], reason: &str) {
        let output = self.ask(uid, arguments);
        assert_eq!(output.status.code(), Some(1), "{output:?}");
        let said = String::from_utf8(output.stderr).unwrap();
        assert!(said.contains(reason) && output.stdout.is_empty(), "{said}");
    }

    fn preview(&self, uid: u32, arguments: &[&str]) -> String {
        let arguments = [&["preview", "--root", "fixture", "--json"], arguments].concat();
        let plan: Value = serde_json::from_str(&self.text(uid, &arguments)).unwrap();
        plan["fingerprint"].as_str().unwrap().to_owned()
    }

    fn installed(&self) -> usize {
        fs::read_dir(self.path("fixture/installed"))
            .unwrap()
            .count()
    }

    /// An operation on the fixture that nobody ended, with secrets in all of its texts.
    fn lose_an_operation(&self) -> String {
        let target = Target {
            root: "fixture".parse().unwrap(),
            generation: "1".parse().unwrap(),
        };
        let provider = Provider {
            name: "fixture".parse().unwrap(),
            major: 1,
            minor: 0,
        };
        let effect = |subject: &str, after: &str| Effect {
            kind: EffectKind::Package,
            subject: subject.to_owned(),
            before: None,
            after: Some(after.to_owned()),
        };
        let plan = Proposal {
            summary: "Install https://ada:hunter2@example.org/jq".into(),
            requester: Actor::User { uid: NOBODY },
            target: target.clone(),
            provider: provider.clone(),
            policy: "1".parse().unwrap(),
            source: None,
            effects: [
                effect("jq", "1"),
                effect("/home/ada/My Divorce/letter.pdf", "token=abc123"),
                effect("remote", "ghp_0123456789abcdefghijklmn"),
            ]
            .into(),
            unknown_effects: vec![],
            limitations: vec!["see -----BEGIN PRIVATE KEY-----\nMIIEvQ".into()],
        }
        .freeze()
        .unwrap();
        let minute = Duration::from_secs(60);
        let scope: BTreeSet<_> = [EffectKind::Package].into();
        let root = Actor::User { uid: 0 };
        let approval = plan.approve(root, scope, minute, Timestamp::now()).unwrap();
        let look = || {
            Ok(Facts {
                target: target.clone(),
                provider: provider.clone(),
                policy: "1".parse().unwrap(),
                source: None,
            })
        };
        let operations = self.operations();
        let operation = operations
            .begin(&plan, &approval, &[], minute, look)
            .unwrap();
        drop(operation.start(None, look).unwrap());
        approval.operation().to_string()
    }
}

impl Drop for Host {
    fn drop(&mut self) {
        if let Some(mut daemon) = self.daemon.take() {
            let _ = daemon.kill();
            let _ = daemon.wait();
        }
    }
}

#[test]
#[ignore = "needs root, and the program feroxd beside feroxctl"]
fn a_user_asks_root_says_yes_and_both_read_the_history() {
    let mut host = Host::new();
    host.refused(0, &["history"], "feroxd does not run");
    host.start();
    assert!(host.text(NOBODY, &["status"]).starts_with("kernel    "));

    let shown = host.text(NOBODY, &["preview", "--root", "fixture", "--install", "jq"]);
    let plan = host.preview(NOBODY, &["--install", "jq"]);
    assert!(shown.contains("jq: absent -> 1\n"), "{shown}");
    assert!(
        shown.ends_with(&format!("  feroxctl approve {plan} --allow package\n")),
        "{shown}"
    );
    assert_eq!(host.text(0, &["plan", &plan]), shown);

    let approve = |kind| ["approve", &plan, "--allow", kind].map(str::to_owned);
    let refused = |uid, kind, reason| {
        let arguments = approve(kind);
        host.refused(uid, &arguments.each_ref().map(String::as_str), reason);
    };
    refused(
        NOBODY,
        "package",
        "only root may say yes to a plan; you are the user 65534",
    );
    refused(0, "reboot", "which were not agreed to");
    assert_eq!(
        (
            host.installed(),
            host.operations().journal().records().unwrap().len()
        ),
        (0, 0)
    );

    let done = host.text(0, &["approve", &plan, "--allow", "package"]);
    assert!(
        done.starts_with("Install jq on `fixture`: done\n"),
        "{done}"
    );
    assert!(
        done.contains("asked by   user 65534\napproved   by user 0 at "),
        "{done}"
    );
    assert_eq!(host.installed(), 1);
    refused(0, "package", "no such plan is waiting for a yes");
    for uid in [0, NOBODY] {
        assert!(
            host.text(uid, &["history"])
                .ends_with("  fixture: Install jq\n")
        );
    }
    host.refused(
        0,
        &["preview", "--install", "jq"],
        "changes no root with the name `host`",
    );
}

#[test]
#[ignore = "needs root, and the program feroxd beside feroxctl"]
fn a_lost_operation_is_explained_without_secrets_and_ended_by_root() {
    let mut host = Host::new();
    let id = host.lose_an_operation();
    host.start();
    for uid in [0, NOBODY] {
        for arguments in [
            &["history"][..],
            &["history", "--json"],
            &["history", &id],
            &["history", &id, "--json"],
        ] {
            let said = host.text(uid, arguments);
            let leaked: Vec<_> = SECRETS
                .iter()
                .filter(|secret| said.contains(**secret))
                .collect();
            assert!(leaked.is_empty(), "{leaked:?} in {said}");
            assert!(said.contains(&id), "{said}");
        }
    }
    let said = host.text(NOBODY, &["history", &id]);
    for expected in [
        ": still running or lost\n",
        "package    jq: absent -> 1: unknown\n",
        "package    [personal path]: absent -> token=[hidden]: unknown\n",
        &format!("feroxctl reconcile {id} --note"),
    ] {
        assert!(said.contains(expected), "{expected} is not in {said}");
    }

    let reconcile = [
        "reconcile",
        &id,
        "--note",
        "nothing of it is there; password=hunter2",
    ];
    host.refused(NOBODY, &reconcile, "only root may give a root back");
    let plan = host.preview(0, &["--install", "jq"]);
    host.refused(
        0,
        &["approve", &plan, "--allow", "package"],
        "in a state that nobody has looked at",
    );
    let said = host.text(0, &reconcile);
    assert!(
        said.contains(": looked at\n") && said.contains("jq: absent -> 1: not done\n"),
        "{said}"
    );
    assert!(
        said.contains("message    nothing of it is there; password=[hidden]\n"),
        "{said}"
    );
    let plan = host.preview(0, &["--install", "jq"]);
    assert!(
        host.text(0, &["approve", &plan, "--allow", "package"])
            .contains(": done\n")
    );

    // A record that nobody can read is named, and stops everything else.
    fs::write(host.path("records/20260101T000000Z-0.json"), "{}").unwrap();
    let said = host.text(0, &["history"]);
    assert!(
        said.starts_with("damaged, and stops every change: "),
        "{said}"
    );
    let plan = host.preview(0, &["--remove", "jq"]);
    host.refused(
        0,
        &["approve", &plan, "--allow", "package"],
        "cannot be used",
    );
}
