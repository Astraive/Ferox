use std::collections::BTreeMap;

use ed25519_dalek::{Signature, VerifyingKey};
use ferox_core::{
    CompatibilityManifest, Compatible, Digest, Installed, PinError, PolicyRevision, SignatureCheck,
    SignedStatement, Surface, Timestamp, check_statement,
};

/// Whoever may say that a host and a provider fit together, under one revision of its rules.
#[derive(Debug, Clone)]
pub struct Authority {
    policy: PolicyRevision,
    /// Public Ed25519 keys by their digest.
    keys: BTreeMap<Digest, VerifyingKey>,
}

impl Authority {
    /// Leaves out every key that is none.
    pub fn new(policy: PolicyRevision, keys: &[[u8; 32]]) -> Self {
        let keys = keys.iter().filter_map(|bytes| {
            let key = VerifyingKey::from_bytes(bytes).ok()?;
            Some((Digest::of(bytes), key))
        });
        Self {
            policy,
            keys: keys.collect(),
        }
    }
}

impl SignatureCheck for Authority {
    fn is_valid(
        &self,
        policy: &PolicyRevision,
        key: &Digest,
        message: &[u8],
        signature: &str,
    ) -> bool {
        let is_signed = || {
            let signature = Signature::from_bytes(&from_hex(signature)?);
            self.keys.get(key)?.verify_strict(message, &signature).ok()
        };
        *policy == self.policy && is_signed().is_some()
    }
}

fn from_hex(text: &str) -> Option<[u8; 64]> {
    let mut bytes = [0; 64];
    let is_plain = |c: u8| matches!(c, b'0'..=b'9' | b'a'..=b'f');
    if text.len() != 128 || !text.bytes().all(is_plain) {
        return None;
    }
    for (index, byte) in bytes.iter_mut().enumerate() {
        *byte = u8::from_str_radix(&text[2 * index..2 * index + 2], 16).ok()?;
    }
    Some(bytes)
}

/// The time, if somebody trusts the clock.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TrustedTime {
    Known(Timestamp),
    /// The clock was never set, or went back. This is no reason to wait longer than allowed.
    Unknown,
}

/// Why a surface is not used now, although it may have been before.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum Stop {
    #[error("nobody has admitted the surface {0} under the present rules")]
    NotAdmitted(Surface),
    #[error("the admission begins at {0}")]
    NotYet(Timestamp),
    #[error("the admission expired at {0}")]
    Expired(Timestamp),
    #[error("the time is not known, so nobody can say whether the admission still counts")]
    UnknownTime,
}

/// The decisions that were checked, each for one surface. The time is compared again at each use.
#[derive(Debug, Clone)]
pub struct Admissions {
    authority: Authority,
    admitted: BTreeMap<Surface, Compatible>,
}

impl Admissions {
    pub fn new(authority: Authority) -> Self {
        Self {
            authority,
            admitted: BTreeMap::new(),
        }
    }

    /// Checks a statement for each surface that it names. One that does not hold for a surface
    /// admits none.
    pub fn admit(
        &mut self,
        signed: &SignedStatement,
        manifest: &CompatibilityManifest,
        installed: &Installed,
    ) -> Result<(), PinError> {
        let surfaces = &signed.statement.surfaces;
        let checked = surfaces.iter().map(|&surface| {
            check_statement(signed, manifest, installed, surface, &self.authority)
                .map(|compatible| (surface, compatible))
        });
        let checked: Vec<_> = checked.collect::<Result<_, _>>()?;
        self.admitted.extend(checked);
        Ok(())
    }

    /// Takes over from the old authority. What it admitted ends here, also if it has not expired.
    pub fn replace_authority(&mut self, authority: Authority) {
        *self = Self::new(authority);
    }

    /// The decision that a use right now can name.
    pub fn at(&self, surface: Surface, now: TrustedTime) -> Result<&Compatible, Stop> {
        let compatible = self
            .admitted
            .get(&surface)
            .ok_or(Stop::NotAdmitted(surface))?;
        match now {
            TrustedTime::Unknown => Err(Stop::UnknownTime),
            TrustedTime::Known(now) if now < compatible.valid_from => {
                Err(Stop::NotYet(compatible.valid_from))
            }
            TrustedTime::Known(now) if now >= compatible.valid_until => {
                Err(Stop::Expired(compatible.valid_until))
            }
            TrustedTime::Known(_) => Ok(compatible),
        }
    }
}
