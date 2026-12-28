use std::fmt;

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::collections::BTreeSet;

use crate::{Digest, Document, ProviderName, Redacted, document::to_json};

/// One use of a package provider. Each is admitted or held for itself.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Surface {
    /// What the provider is and which surfaces it has.
    Discovery,
    /// The installed packages of the native root.
    Inventory,
    /// What a change would do.
    Preview,
    /// A change of the native root.
    NativeExecution,
    /// A look at the roots that are not the host's.
    IsolatedRoots,
    /// What became of an earlier change.
    RecoveryReceipts,
}

impl Surface {
    pub const ALL: [Self; 6] = [
        Self::Discovery,
        Self::Inventory,
        Self::Preview,
        Self::NativeExecution,
        Self::IsolatedRoots,
        Self::RecoveryReceipts,
    ];

    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Discovery => "discovery",
            Self::Inventory => "inventory",
            Self::Preview => "preview",
            Self::NativeExecution => "nativeExecution",
            Self::IsolatedRoots => "isolatedRoots",
            Self::RecoveryReceipts => "recoveryReceipts",
        }
    }
}

impl fmt::Display for Surface {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// Which host and which provider were looked at together, by their bytes.
///
/// Its digest is that of the document in the one canonical form of [`canonical_json`]
/// (crate::canonical_json), so the order of the names in a file does not matter. A field that this
/// version does not know is refused, except below `extensions`, which the digest covers as well.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct CompatibilityManifest {
    #[serde(default)]
    pub host_image: Option<Digest>,
    pub architecture: String,
    /// `None` says that this host has no provider. That is a whole record, not an open question.
    pub provider: Option<ProviderPin>,
    /// What was looked at for this pair.
    pub surfaces: BTreeSet<Surface>,
    /// The examples that both sides were compared with.
    #[serde(default)]
    pub fixture_revision: Option<Digest>,
    #[serde(default)]
    pub extensions: Map<String, Value>,
}

/// One build of a provider. A digest that is `None` was not found out yet.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct ProviderPin {
    pub name: ProviderName,
    /// What the provider calls itself, for people. Two builds can have the same.
    pub display_version: Redacted,
    #[serde(default)]
    pub artifact: Option<Digest>,
    #[serde(default)]
    pub descriptor: Option<Digest>,
}

impl Document for CompatibilityManifest {
    const KIND: &'static str = "ferox-compatibility-manifest";
    const SCHEMA_VERSION: u32 = 1;
}

/// A field that has to be pinned before the record says anything.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Pin {
    HostImage,
    Provider,
    ProviderArtifact,
    ProviderDescriptor,
    FixtureRevision,
}

/// Why a manifest admits nothing for a surface.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Unresolved {
    #[error("the manifest leaves open: {0:?}")]
    Pins(Vec<Pin>),
    #[error("nobody looked at the surface {0} of this pair")]
    NotInManifest(Surface),
}

impl CompatibilityManifest {
    pub fn digest(&self) -> Result<Digest, serde_json::Error> {
        Digest::of_json(&to_json(self)?)
    }

    /// The pins that are missing. A host without a provider needs none for one, but then nothing
    /// can be used of it.
    pub fn open_pins(&self) -> Vec<Pin> {
        let mut open = Vec::new();
        let mut need = |pin: Pin, is_there: bool| {
            if !is_there {
                open.push(pin);
            }
        };
        need(Pin::HostImage, self.host_image.is_some());
        match &self.provider {
            Some(provider) => {
                need(Pin::ProviderArtifact, provider.artifact.is_some());
                need(Pin::ProviderDescriptor, provider.descriptor.is_some());
                need(Pin::FixtureRevision, self.fixture_revision.is_some());
            }
            None => need(Pin::Provider, self.surfaces.is_empty()),
        }
        open
    }

    /// Whether this record can be the ground for using `surface`.
    pub fn covers(&self, surface: Surface) -> Result<&ProviderPin, Unresolved> {
        let open = self.open_pins();
        if !open.is_empty() {
            return Err(Unresolved::Pins(open));
        }
        self.provider
            .as_ref()
            .filter(|_| self.surfaces.contains(&surface))
            .ok_or(Unresolved::NotInManifest(surface))
    }
}
