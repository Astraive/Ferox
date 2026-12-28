use std::{fmt, str::FromStr};

use jiff::Timestamp;
use serde::{Deserialize, Serialize};

const MAX_LENGTH: usize = 128;

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error(
    "this is not a valid {kind}: use at most {MAX_LENGTH} ASCII letters, digits and `@.:_+-`, not starting with `-` or `.`"
)]
pub struct IdentifierError {
    kind: &'static str,
}

/// Defines a validated text. Each kind is a Rust type of its own, so that a generation can never
/// stand where a root is expected. None can be a path or an option of a command.
macro_rules! identifier {
    ($(#[$doc:meta])* $name:ident, $kind:literal) => {
        $(#[$doc])*
        #[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
        #[serde(try_from = "String", into = "String")]
        pub struct $name(String);

        impl $name {
            pub fn as_str(&self) -> &str {
                &self.0
            }
        }

        impl FromStr for $name {
            type Err = IdentifierError;

            fn from_str(text: &str) -> Result<Self, Self::Err> {
                text.to_owned().try_into()
            }
        }

        impl TryFrom<String> for $name {
            type Error = IdentifierError;

            fn try_from(text: String) -> Result<Self, Self::Error> {
                let valid = (1..=MAX_LENGTH).contains(&text.len())
                    && !text.starts_with(['-', '.'])
                    && text.bytes().all(
                        |c| c.is_ascii_alphanumeric() || b"@.:_+-".contains(&c),
                    );
                valid.then_some(Self(text)).ok_or(IdentifierError { kind: $kind })
            }
        }

        impl From<$name> for String {
            fn from(id: $name) -> Self {
                id.0
            }
        }

        impl fmt::Display for $name {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str(&self.0)
            }
        }
    };
}

identifier!(
    /// One installed system or userland with a package manager of its own. It stays the same when
    /// the root moves or its content changes.
    RootId, "root ID"
);
identifier!(
    /// One installed Ferox system. It is made at random when the system is installed, so it says
    /// nothing about the computer.
    InstallationId, "installation ID"
);
identifier!(
    /// One question of the host to a provider. It is new for each question.
    RequestId, "request ID"
);
identifier!(
    /// The state of a root's inventory at one moment, as the provider names it. Two of them are
    /// equal or different, and nothing else follows from them.
    Generation, "inventory generation"
);
identifier!(
    /// The revision of the host policy that a plan was made under.
    PolicyRevision, "policy revision"
);
identifier!(
    /// Who resolves and applies a plan, such as `scud`.
    ProviderName, "provider name"
);
identifier!(
    /// A package, in the words of the package manager of its root.
    PackageName, "package name"
);
identifier!(
    /// Where something new comes from, such as a repository.
    SourceName, "source name"
);
identifier!(
    /// The exact state of a source, such as the date or digest of a snapshot.
    SnapshotId, "source snapshot"
);
identifier!(
    /// What was kept of a root before a change.
    CheckpointId, "checkpoint ID"
);
identifier!(
    /// A part of Ferox that acts by itself, such as a timer.
    ServiceName, "service name"
);
identifier!(
    /// One approved operation, such as `20261227T130700Z-9f86d081884c7d65`. It is used once, and
    /// sorts by the time of the approval.
    OperationId, "operation ID"
);

impl OperationId {
    pub(crate) fn new(now: Timestamp) -> std::io::Result<Self> {
        let mut random = [0; 8];
        // A read of up to 256 bytes is never cut short once the kernel has its first entropy.
        rustix::rand::getrandom(&mut random, rustix::rand::GetRandomFlags::empty())?;
        let time = now.strftime("%Y%m%dT%H%M%SZ");
        Ok(Self(format!("{time}-{:016x}", u64::from_be_bytes(random))))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_path_an_option_and_a_control_character_are_no_identifier() {
        assert!("ubuntu-24.04:a@b_c+d".parse::<RootId>().is_ok());
        for text in ["", ".", "..", "../etc", "a/b", "-r", "a b", "a\nb", "é"] {
            assert!(text.parse::<RootId>().is_err(), "{text:?}");
        }
        assert!("a".repeat(MAX_LENGTH + 1).parse::<RootId>().is_err());
        assert!(serde_json::from_str::<OperationId>(r#""../x""#).is_err());
    }

    #[test]
    fn operation_ids_sort_by_time_and_never_repeat() {
        let now = "2026-12-27T13:07:00.5Z".parse().unwrap();
        let later = "2026-12-27T13:07:01Z".parse().unwrap();
        let [first, second] = [(); 2].map(|()| OperationId::new(now).unwrap());
        assert!(first.as_str().starts_with("20261227T130700Z-"));
        assert_ne!(first, second);
        assert!(first < OperationId::new(later).unwrap());
        assert_eq!(first.as_str().parse(), Ok(first));
    }
}
