use std::collections::{BTreeMap, BTreeSet};

use serde::{Deserialize, Serialize};

use crate::Digest;

/// Why a package is installed, in the words of the package manager.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum InstallReason {
    /// Somebody asked for it.
    Explicit,
    /// Another package needs it.
    Dependency,
    /// Nobody can say. Never take this for "not needed".
    Unknown,
}

/// One installed package, with its version exactly as the package manager writes it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct PackageRecord {
    pub architecture: String,
    pub version: String,
    pub reason: InstallReason,
}

/// What one source says about a root.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Inventory {
    /// The digest of the bytes that this was read from.
    pub source: Digest,
    pub packages: BTreeMap<String, PackageRecord>,
}

/// One package that two sources do not say the same about.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Difference {
    pub package: String,
    pub native: Option<PackageRecord>,
    pub provider: Option<PackageRecord>,
}

/// The first look at a root that was there before the provider. It is only for reading: nothing is
/// installed, removed or claimed for a profile because of it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Comparison {
    pub native: Digest,
    pub provider: Digest,
    /// Packages that somebody asked for, as the package manager says. They belong to that person.
    pub kept_explicit: BTreeSet<String>,
    pub dependencies: BTreeSet<String>,
    /// A reason that is missing from either source is here, and the package is treated as one that
    /// somebody asked for.
    pub unknown_reason: BTreeSet<String>,
    pub differences: Vec<Difference>,
    /// Whether unneeded dependencies may be offered for removal at all. One open question is
    /// enough for a no.
    pub may_offer_cleanup: bool,
}

/// Compares what the package manager has recorded with what a provider reports. The package
/// manager's word on why a package is there stays the one that counts.
pub fn compare_inventories(native: &Inventory, provider: &Inventory) -> Comparison {
    let mut comparison = Comparison {
        native: native.source.clone(),
        provider: provider.source.clone(),
        kept_explicit: BTreeSet::new(),
        dependencies: BTreeSet::new(),
        unknown_reason: BTreeSet::new(),
        differences: Vec::new(),
        may_offer_cleanup: false,
    };
    let names: BTreeSet<_> = native
        .packages
        .keys()
        .chain(provider.packages.keys())
        .collect();
    for name in names {
        let [ours, theirs] = [native, provider].map(|side| side.packages.get(name));
        let is_unknown = [ours, theirs]
            .iter()
            .any(|record| record.is_none_or(|record| record.reason == InstallReason::Unknown));
        let place = match ours.map(|record| record.reason) {
            Some(InstallReason::Explicit) => &mut comparison.kept_explicit,
            Some(InstallReason::Dependency) if !is_unknown => &mut comparison.dependencies,
            _ => &mut comparison.unknown_reason,
        };
        place.insert(name.clone());
        if ours != theirs {
            comparison.differences.push(Difference {
                package: name.clone(),
                native: ours.cloned(),
                provider: theirs.cloned(),
            });
        }
    }
    comparison.may_offer_cleanup =
        comparison.differences.is_empty() && comparison.unknown_reason.is_empty();
    comparison
}
