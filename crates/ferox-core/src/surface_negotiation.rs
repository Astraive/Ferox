use std::collections::{BTreeMap, BTreeSet};

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

use crate::{Document, ProviderName, Surface, from_json};

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ApiVersion {
    pub major: u16,
    pub minor: u16,
}

impl ApiVersion {
    /// Whether a reader that was written for `self` can use `offered`.
    fn accepts(self, offered: Self) -> bool {
        self.major == offered.major && self.minor <= offered.minor
    }
}

/// What a provider says about its interface: each surface with a version of its own.
///
/// A capability that a reader does not know is an addition, and changes nothing. One that a reader
/// has to know is in `mandatory`. Fields that are not known here are only allowed below
/// `extensions`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct InterfaceDescriptor {
    pub provider: ProviderName,
    pub surfaces: BTreeMap<Surface, SurfaceOffer>,
    #[serde(default)]
    pub extensions: Map<String, Value>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct SurfaceOffer {
    pub version: ApiVersion,
    #[serde(default)]
    pub capabilities: BTreeSet<String>,
    #[serde(default)]
    pub mandatory: BTreeSet<String>,
    /// The version of the receipts, for a surface that has any.
    #[serde(default)]
    pub receipt: Option<ApiVersion>,
}

impl Document for InterfaceDescriptor {
    const KIND: &'static str = "ferox-provider-interface";
    const SCHEMA_VERSION: u32 = 1;
}

/// What one surface needs before Ferox uses it.
#[derive(Debug, Clone, Copy, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Requirement {
    pub surface: Surface,
    pub version: ApiVersion,
    pub capabilities: &'static [&'static str],
    pub receipt: Option<ApiVersion>,
    /// The surfaces that have to be admitted too.
    pub after: &'static [Surface],
}

/// Why a surface is not used.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(
    tag = "reason",
    rename_all = "camelCase",
    rename_all_fields = "camelCase"
)]
pub enum Hold {
    /// There is no description of the interface that can be read. The version of a program and the
    /// name of a release are none.
    NoDescriptor {
        problem: String,
    },
    NotOffered,
    OtherVersion {
        needed: ApiVersion,
        offered: ApiVersion,
    },
    MissingCapability {
        name: String,
    },
    /// The provider says that a reader has to know this, and Ferox does not.
    UnknownMandatory {
        name: String,
    },
    /// The receipts are absent or of another version.
    OtherReceipt {
        needed: ApiVersion,
        offered: Option<ApiVersion>,
    },
    /// Another surface that this one builds on is held.
    After {
        surface: Surface,
    },
}

/// The answer for each required surface. An empty list of reasons admits it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Negotiation(BTreeMap<Surface, Vec<Hold>>);

impl Negotiation {
    pub fn admits(&self, surface: Surface) -> bool {
        self.0.get(&surface).is_some_and(Vec::is_empty)
    }

    /// Why a surface is held. A surface without a requirement is never used, so it is not offered.
    pub fn holds(&self, surface: Surface) -> Vec<Hold> {
        let holds = self.0.get(&surface).cloned();
        holds.unwrap_or_else(|| vec![Hold::NotOffered])
    }
}

/// Decides for each surface by itself whether a described interface fits. It only reads the
/// description: no surface is tried to find out whether it works.
pub fn negotiate(descriptor: &[u8], requirements: &[Requirement]) -> Negotiation {
    let descriptor: InterfaceDescriptor = match from_json(descriptor) {
        Ok(descriptor) => descriptor,
        Err(error) => {
            let problem = error.to_string();
            let holds = |requirement: &Requirement| {
                let hold = Hold::NoDescriptor {
                    problem: problem.clone(),
                };
                (requirement.surface, vec![hold])
            };
            return Negotiation(requirements.iter().map(holds).collect());
        }
    };
    let mut answer: BTreeMap<_, _> = requirements
        .iter()
        .map(|requirement| {
            let offer = descriptor.surfaces.get(&requirement.surface);
            let holds =
                offer.map_or_else(|| vec![Hold::NotOffered], |offer| holds(requirement, offer));
            (requirement.surface, holds)
        })
        .collect();
    // Each may depend on another one, so this goes on until nothing changes.
    loop {
        let is_held = |surface| {
            answer
                .get(surface)
                .is_none_or(|holds: &Vec<Hold>| !holds.is_empty())
        };
        let next = requirements.iter().find_map(|requirement| {
            let open = answer.get(&requirement.surface)?.is_empty();
            let after = requirement.after.iter().find(|&after| is_held(after))?;
            open.then_some((requirement.surface, Hold::After { surface: *after }))
        });
        match next {
            Some((surface, hold)) => answer.entry(surface).or_default().push(hold),
            None => return Negotiation(answer),
        }
    }
}

fn holds(requirement: &Requirement, offer: &SurfaceOffer) -> Vec<Hold> {
    let mut holds = Vec::new();
    if !requirement.version.accepts(offer.version) {
        holds.push(Hold::OtherVersion {
            needed: requirement.version,
            offered: offer.version,
        });
    }
    for name in requirement.capabilities {
        if !offer.capabilities.contains(*name) {
            holds.push(Hold::MissingCapability {
                name: (*name).to_owned(),
            });
        }
    }
    for name in &offer.mandatory {
        if !requirement.capabilities.contains(&name.as_str()) {
            holds.push(Hold::UnknownMandatory { name: name.clone() });
        }
    }
    if let Some(needed) = requirement.receipt
        && !offer.receipt.is_some_and(|offered| needed.accepts(offered))
    {
        holds.push(Hold::OtherReceipt {
            needed,
            offered: offer.receipt,
        });
    }
    holds
}
