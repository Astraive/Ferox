use std::collections::BTreeSet;

use ferox_api::{ErrorCode, PackageChange, Refusal};
use ferox_core::{Actor, EffectKind, PolicyRevision, Proposal, Record};

/// The kinds of effects that a change of packages can have. A provider that proposes another kind,
/// such as a restart, is not asked for it here.
const OF_PACKAGES: [EffectKind; 4] = [
    EffectKind::Download,
    EffectKind::Checkpoint,
    EffectKind::Package,
    EffectKind::PackageIntent,
];

/// The most packages that one request can name.
const MAX_PACKAGES: usize = 1000;

/// Who is on the other end of a connection, as the kernel says.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Caller {
    uid: u32,
}

impl Caller {
    /// `uid` has to come from the kernel, for example from the credentials of the socket.
    pub fn new(uid: u32) -> Self {
        Self { uid }
    }

    pub fn uid(self) -> u32 {
        self.uid
    }

    pub(crate) fn actor(self) -> Actor {
        Actor::User { uid: self.uid }
    }
}

/// The rules of a host. They are part of the program: no file and no message can change them.
///
/// - Everybody may read the status, ask for a plan, and see the operations that they asked for or
///   approved.
/// - Only an administrator may say yes to a plan, look at every record, and give a root back.
///
/// Administrators are root, who can do all of this without Ferox too, and the user that the daemon
/// itself runs as, who has the same rights as the daemon already.
#[derive(Debug, Clone)]
pub struct Policy {
    administrators: BTreeSet<u32>,
}

impl Policy {
    /// The rules for a daemon that runs as the user `own`.
    pub fn for_daemon_of(own: u32) -> Self {
        Self {
            administrators: [0, own].into(),
        }
    }

    /// Changes with the rules. A plan that was made under others cannot be approved.
    pub fn revision() -> PolicyRevision {
        "ferox-policy-1".parse().expect("this is a valid revision")
    }

    pub fn is_administrator(&self, caller: Caller) -> bool {
        self.administrators.contains(&caller.uid)
    }

    pub(crate) fn only_administrator(&self, caller: Caller, what: &str) -> Result<(), Refusal> {
        if self.is_administrator(caller) {
            return Ok(());
        }
        let message = format!("only root may {what}; you are the user {}", caller.uid);
        Err(Refusal::new(ErrorCode::NotAllowed, message))
    }

    /// Whether the caller had a part in the operation, or may see all.
    pub(crate) fn may_see(&self, caller: Caller, record: &Record) -> bool {
        self.is_administrator(caller)
            || [
                &record.plan().proposal().requester,
                record.approval().approver(),
            ]
            .contains(&&caller.actor())
    }

    pub(crate) fn may_ask(change: &PackageChange) -> Result<(), Refusal> {
        let count = change.install.len() + change.remove.len();
        let problem = if count == 0 {
            "the request names no package".to_owned()
        } else if count > MAX_PACKAGES {
            format!("the request names {count} packages; {MAX_PACKAGES} are allowed")
        } else if let Some(both) = change.install.intersection(&change.remove).next() {
            format!("the request installs and removes `{both}`")
        } else {
            return Ok(());
        };
        Err(Refusal::new(ErrorCode::Malformed, problem))
    }

    /// Whether a proposal stays inside what was asked for: this root, this caller, these rules, and
    /// only effects on packages.
    pub(crate) fn fits(
        caller: Caller,
        change: &PackageChange,
        proposal: &Proposal,
    ) -> Result<(), Refusal> {
        let other_kind = proposal
            .effects
            .iter()
            .map(|effect| effect.kind)
            .find(|kind| !OF_PACKAGES.contains(kind));
        let problem = if proposal.target.root != change.root {
            format!(
                "the provider answered for the root `{}`",
                proposal.target.root
            )
        } else if proposal.requester != caller.actor() || proposal.policy != Self::revision() {
            "the provider changed who asked, or under which rules".to_owned()
        } else if let Some(kind) = other_kind {
            format!("the provider also wants an effect of the kind {kind}, which was not asked for")
        } else {
            return Ok(());
        };
        Err(Refusal::new(ErrorCode::Failed, problem))
    }
}
