use std::collections::{BTreeMap, BTreeSet};

use ferox_api::PackageChange;
use ferox_core::{
    Effect, EffectKind, NativeLock, Plan, Provider as Identity, Redacted, RootId, Source, Target,
};

mod fixture;

pub use fixture::Fixture;

/// Whoever knows the packages of one root and changes them. Only the daemon calls it: a provider
/// decides nothing about who may ask, and what it says about its own success does not count.
pub trait Provider: Send + Sync {
    /// The locks that [`Provider::apply`] will take.
    fn native_locks(&self) -> Vec<NativeLock>;

    /// Looks at the root itself, each time.
    fn look(&self) -> Result<Seen, Redacted>;

    /// Everything that a change would do to the root as it was seen. Changes nothing.
    fn resolve(&self, change: &PackageChange, seen: &Seen) -> Result<Wanted, Redacted>;

    /// Takes the lock of the root, compares its generation with the one of the plan, and then makes
    /// exactly the effects of the plan. An error can come after some of them.
    fn apply(&self, plan: &Plan) -> Result<(), Redacted>;
}

/// A root at one moment.
#[derive(Debug, Clone)]
pub struct Seen {
    pub target: Target,
    pub provider: Identity,
    pub source: Option<Source>,
    /// The installed packages with their versions.
    pub packages: BTreeMap<String, String>,
}

pub struct Wanted {
    pub effects: BTreeSet<Effect>,
    pub unknown: Vec<Redacted>,
    pub limitations: Vec<Redacted>,
}

impl Seen {
    /// Every package that is different in `after`, whoever changed it.
    pub fn changes_to(&self, after: &Self) -> BTreeSet<Effect> {
        let names: BTreeSet<_> = self.packages.keys().chain(after.packages.keys()).collect();
        names
            .into_iter()
            .map(|name| package(name, self.packages.get(name), after.packages.get(name)))
            .filter(|effect| effect.before != effect.after)
            .collect()
    }

    /// The effects of a plan that are there now. Nobody knows what was there before a lost
    /// operation, so this says nothing about packages that the plan does not name.
    pub fn effects_of(&self, plan: &Plan) -> BTreeSet<Effect> {
        let is_there = |effect: &&Effect| {
            effect.kind == EffectKind::Package
                && self.packages.get(&effect.subject) == effect.after.as_ref()
        };
        let effects = &plan.proposal().effects;
        effects.iter().filter(is_there).cloned().collect()
    }
}

fn package(name: &str, before: Option<&String>, after: Option<&String>) -> Effect {
    Effect {
        kind: EffectKind::Package,
        subject: name.to_owned(),
        before: before.cloned(),
        after: after.cloned(),
    }
}

/// The roots that this daemon can change, each with its one provider.
pub struct Providers(BTreeMap<RootId, Box<dyn Provider>>);

impl Providers {
    pub fn new() -> Self {
        Self(BTreeMap::new())
    }

    pub fn insert(&mut self, root: RootId, provider: Box<dyn Provider>) {
        self.0.insert(root, provider);
    }

    pub fn get(&self, root: &RootId) -> Option<&dyn Provider> {
        self.0.get(root).map(AsRef::as_ref)
    }
}
