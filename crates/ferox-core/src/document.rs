use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Map, Value};

/// A type that leaves the process as a JSON object of its own: printed, sent or stored.
///
/// The object starts with `kind` and `schemaVersion`. A reader accepts exactly the version that it
/// knows, so every change of the fields or their meaning needs a new one.
pub trait Document: Serialize + DeserializeOwned {
    const KIND: &'static str;
    const SCHEMA_VERSION: u32;
}

#[derive(Debug, thiserror::Error)]
pub enum DocumentError {
    #[error("this is a `{found}`, not a `{expected}`")]
    OtherKind {
        found: String,
        expected: &'static str,
    },
    #[error("this `{kind}` has schema version {found}; this program knows only version {known}")]
    OtherVersion {
        kind: &'static str,
        found: u32,
        known: u32,
    },
    #[error("this is not a valid document: {0}")]
    Invalid(#[from] serde_json::Error),
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct Tagged {
    kind: String,
    schema_version: u32,
    #[serde(flatten)]
    fields: Map<String, Value>,
}

/// Fails only for a type that JSON cannot express, such as a map whose keys are no strings.
pub fn to_json<T: Document>(document: &T) -> Result<Value, serde_json::Error> {
    tagged::<T>(document)
}

/// The fields as a document of the type `T`. A document that holds a digest of itself needs the
/// form without it.
pub(crate) fn tagged<T: Document>(fields: &impl Serialize) -> Result<Value, serde_json::Error> {
    serde_json::to_value(Tagged {
        kind: T::KIND.to_owned(),
        schema_version: T::SCHEMA_VERSION,
        fields: serde_json::from_value(serde_json::to_value(fields)?)?,
    })
}

pub fn from_json<T: Document>(contents: &[u8]) -> Result<T, DocumentError> {
    read(serde_json::from_slice(contents)?)
}

/// The same for a document inside other JSON, such as an answer of the local protocol.
pub fn from_value<T: Document>(value: Value) -> Result<T, DocumentError> {
    read(serde_json::from_value(value)?)
}

fn read<T: Document>(tagged: Tagged) -> Result<T, DocumentError> {
    if tagged.kind != T::KIND {
        return Err(DocumentError::OtherKind {
            found: tagged.kind,
            expected: T::KIND,
        });
    }
    if tagged.schema_version != T::SCHEMA_VERSION {
        return Err(DocumentError::OtherVersion {
            kind: T::KIND,
            found: tagged.schema_version,
            known: T::SCHEMA_VERSION,
        });
    }
    Ok(serde_json::from_value(Value::Object(tagged.fields))?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[derive(Debug, PartialEq, Serialize, Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Note {
        text: String,
    }

    impl Document for Note {
        const KIND: &'static str = "ferox-note";
        const SCHEMA_VERSION: u32 = 2;
    }

    #[test]
    fn a_document_names_its_kind_and_version_and_reads_back() {
        let note = Note {
            text: "one".to_owned(),
        };
        let json = to_json(&note).unwrap().to_string();
        assert_eq!(
            json,
            r#"{"kind":"ferox-note","schemaVersion":2,"text":"one"}"#
        );
        assert_eq!(from_json::<Note>(json.as_bytes()).unwrap(), note);
    }

    #[test]
    fn another_kind_an_unknown_version_and_an_unknown_field_are_refused() {
        let read = |json: &str| from_json::<Note>(json.as_bytes()).unwrap_err();
        assert!(matches!(
            read(r#"{"kind":"ferox-plan","schemaVersion":2,"text":"one"}"#),
            DocumentError::OtherKind { .. }
        ));
        for version in [1, 3] {
            let json = format!(r#"{{"kind":"ferox-note","schemaVersion":{version},"text":"one"}}"#);
            assert!(
                matches!(read(&json), DocumentError::OtherVersion { found, .. } if found == version)
            );
        }
        for json in [
            r#"{"kind":"ferox-note","schemaVersion":2,"text":"one","more":1}"#,
            r#"{"kind":"ferox-note","schemaVersion":2}"#,
            r#"{"text":"one"}"#,
            r#"{"kind":"ferox-note","schemaVersion":2,"te"#,
        ] {
            assert!(matches!(read(json), DocumentError::Invalid(_)), "{json}");
        }
    }
}
