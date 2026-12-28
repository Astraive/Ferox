use std::{fmt, str::FromStr};

use serde::{Deserialize, Serialize, ser::Error as _};
use serde_json::Value;
use sha2::{Digest as _, Sha256};

/// A SHA-256, written as `sha256:` and 64 lowercase hexadecimal digits.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(try_from = "String", into = "String")]
pub struct Digest(String);

#[derive(Debug, thiserror::Error)]
#[error("a digest is `sha256:` and 64 lowercase hexadecimal digits")]
pub struct DigestError;

const PREFIX: &str = "sha256:";

impl Digest {
    pub fn of(contents: impl AsRef<[u8]>) -> Self {
        let digits = Sha256::digest(contents);
        Self(digits.iter().fold(PREFIX.to_owned(), |text, byte| {
            text + &format!("{byte:02x}")
        }))
    }

    /// The digest of a value's [`canonical_json`].
    pub fn of_json(value: &impl Serialize) -> Result<Self, serde_json::Error> {
        canonical_json(value).map(Self::of)
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl TryFrom<String> for Digest {
    type Error = DigestError;

    fn try_from(text: String) -> Result<Self, Self::Error> {
        let valid = text.strip_prefix(PREFIX).is_some_and(|digits| {
            digits.len() == 64
                && digits
                    .bytes()
                    .all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'))
        });
        valid.then_some(Self(text)).ok_or(DigestError)
    }
}

impl FromStr for Digest {
    type Err = DigestError;

    fn from_str(text: &str) -> Result<Self, Self::Err> {
        text.to_owned().try_into()
    }
}

impl From<Digest> for String {
    fn from(digest: Digest) -> Self {
        digest.0
    }
}

impl fmt::Display for Digest {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

/// The one text of a value that every digest of JSON in Ferox is over: UTF-8 without spaces, the
/// names in each object sorted by their bytes, and only `"`, `\` and control characters escaped.
///
/// So the order of the fields in the source does not matter, and any other tool gets the same from
/// a stored file, such as Python with `sort_keys=True, ensure_ascii=False, separators=(",", ":")`.
/// It fails for a number with a fraction, whose digits differ between tools.
pub fn canonical_json(value: &impl Serialize) -> Result<String, serde_json::Error> {
    let mut value = serde_json::to_value(value)?;
    if has_fraction(&value) {
        return Err(serde_json::Error::custom(
            "a number with a fraction has no canonical form",
        ));
    }
    value.sort_all_objects();
    serde_json::to_string(&value)
}

fn has_fraction(value: &Value) -> bool {
    match value {
        Value::Number(number) => number.is_f64(),
        Value::Array(values) => values.iter().any(has_fraction),
        Value::Object(fields) => fields.values().any(has_fraction),
        Value::Null | Value::Bool(_) | Value::String(_) => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The digest was made with Python and `sha256sum`, not with this code.
    #[test]
    fn canonical_json_is_sorted_compact_and_only_escapes_what_it_has_to() {
        #[derive(Serialize)]
        struct Value {
            z: [Option<i64>; 2],
            #[serde(rename = "é")]
            accent: &'static str,
            a: serde_json::Value,
        }
        let value = Value {
            z: [None, Some(-1)],
            accent: "é/\"\\\n\u{1f}\u{7f}",
            a: serde_json::json!({"b": {"d": true, "c": 18446744073709551615_u64}, "B": []}),
        };
        assert_eq!(
            canonical_json(&value).unwrap(),
            "{\"a\":{\"B\":[],\"b\":{\"c\":18446744073709551615,\"d\":true}},\"z\":[null,-1],\
             \"é\":\"é/\\\"\\\\\\n\\u001f\u{7f}\"}"
        );
        assert_eq!(
            Digest::of_json(&value).unwrap().as_str(),
            "sha256:95a5031e99906cdecc1927dbdb19530a392d6f35997c274ba73f95664de24403"
        );
        assert!(canonical_json(&[1.5]).is_err());
    }

    #[test]
    fn the_form_is_the_usual_one_and_no_other_is_read() {
        let empty = "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";
        assert_eq!(Digest::of("").as_str(), empty);
        assert!(empty.parse::<Digest>().is_ok());
        for text in ["", "sha256:", &empty[7..], &empty.to_uppercase()] {
            assert!(Digest::try_from(text.to_owned()).is_err(), "{text}");
        }
    }
}
