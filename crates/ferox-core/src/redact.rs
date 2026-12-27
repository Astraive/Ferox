use std::fmt;

use serde::{Deserialize, Serialize};

const MAX_CHARS: usize = 500;
const HIDDEN: &str = "[hidden]";
const SECRET_ENDINGS: [&str; 9] = [
    "authorization",
    "password",
    "passwd",
    "passphrase",
    "secret",
    "token",
    "apikey",
    "_key",
    "-key",
];

/// One line of free text, for example from another program, that may be shown, sent and stored.
///
/// It hides what follows the name of a secret (`token=…`, `--password …`, `Authorization: …`), the
/// credentials in a web address, private keys, and whose home directory a path is in. This is a
/// net under the text of others, not a licence: never put a secret into a message on purpose.
#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(from = "String")]
pub struct Redacted(String);

impl Redacted {
    pub fn new(text: &str) -> Self {
        // A private key has lines of its own, so it has to go before the lines are joined.
        let text = match text.find("-----BEGIN ") {
            Some(start) => format!("{}{HIDDEN}", &text[..start]),
            None => text.to_owned(),
        };
        let mut words = Vec::new();
        let mut hide_next = false;
        for word in text.split(|c: char| c.is_whitespace() || c.is_control()) {
            if word.is_empty() {
                continue;
            }
            // These stand between a name and its secret. The two words are kinds of a secret.
            let is_between = matches!(
                word.to_ascii_lowercase().as_str(),
                "=" | ":" | "bearer" | "basic"
            );
            if is_between {
                let after_name = words.last().is_some_and(|last: &String| is_secret(last));
                hide_next = hide_next || after_name || word.len() > 1;
                words.push(word.to_owned());
            } else if hide_next {
                hide_next = false;
                words.push(HIDDEN.to_owned());
            } else {
                let (word, names_secret) = hide_in_word(word);
                hide_next = names_secret;
                words.push(word);
            }
        }
        let line = words.join(" ");
        match line.char_indices().nth(MAX_CHARS) {
            Some((end, _)) => Self(format!("{}…", &line[..end])),
            None => Self(line),
        }
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

/// The word without what is secret in it, and whether the next word is the secret.
fn hide_in_word(word: &str) -> (String, bool) {
    if let Some(at) = word.find(['=', ':']).filter(|&at| is_secret(&word[..at])) {
        let (name, value) = word.split_at(at + 1);
        return match value.is_empty() {
            true => (name.to_owned(), true),
            false => (format!("{name}{HIDDEN}"), false),
        };
    }
    if word.starts_with("--") && is_secret(word) {
        return (word.to_owned(), true);
    }
    let mut word = word.to_owned();
    if let Some(start) = word.find("://").map(|at| at + 3) {
        let end = word[start..].find('/').map_or(word.len(), |at| start + at);
        if let Some(at) = word[start..end].rfind('@') {
            word.replace_range(start..start + at, HIDDEN);
        }
    }
    if let Some(start) = word.find("/home/").map(|at| at + "/home/".len()) {
        let end = word[start..].find('/').map_or(word.len(), |at| start + at);
        word.replace_range(start..end, HIDDEN);
    }
    (word, false)
}

/// Whether this is the name of a secret, such as `api_key`, `--password` or `Authorization`.
fn is_secret(name: &str) -> bool {
    let name = name
        .trim_matches(|c: char| c.is_ascii_punctuation())
        .to_ascii_lowercase();
    SECRET_ENDINGS.iter().any(|ending| name.ends_with(ending))
}

impl From<&str> for Redacted {
    fn from(text: &str) -> Self {
        Self::new(text)
    }
}

impl From<String> for Redacted {
    fn from(text: String) -> Self {
        Self::new(&text)
    }
}

impl fmt::Display for Redacted {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn secrets_and_names_of_people_are_hidden_and_the_rest_stays() {
        for (text, expected) in [
            ("could not open /etc/ferox", "could not open /etc/ferox"),
            ("unknown key: colour", "unknown key: colour"),
            ("token=abc123 refused", "token=[hidden] refused"),
            ("API_KEY: abc123", "API_KEY: [hidden]"),
            ("api_key = abc123", "api_key = [hidden]"),
            ("run --password hunter2 now", "run --password [hidden] now"),
            ("--passphrase=hunter2", "--passphrase=[hidden]"),
            (r#"{"password":"hunter2"}"#, r#"{"password":[hidden]"#),
            (
                "Authorization: Bearer abc123 refused",
                "Authorization: Bearer [hidden] refused",
            ),
            (
                "GET https://ada:pass@example.org/a@b",
                "GET https://[hidden]@example.org/a@b",
            ),
            (
                "no /home/ada/.config/scud here",
                "no /home/[hidden]/.config/scud here",
            ),
            (
                "bad key -----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END",
                "bad key [hidden]",
            ),
            ("two\nlines\u{1b}[31m", "two lines [31m"),
        ] {
            let hidden = Redacted::new(text);
            assert_eq!(hidden.as_str(), expected);
            assert_eq!(Redacted::new(hidden.as_str()), hidden, "not stable: {text}");
        }
    }

    #[test]
    fn long_text_is_cut_and_stays_cut() {
        let long = Redacted::new(&"é".repeat(MAX_CHARS + 1));
        assert_eq!(long.as_str().chars().count(), MAX_CHARS + 1);
        assert!(long.as_str().ends_with('…'));
    }

    #[test]
    fn text_that_is_read_again_is_checked_again() {
        let read: Redacted = serde_json::from_str(r#""token=abc""#).unwrap();
        assert_eq!(read.as_str(), "token=[hidden]");
    }
}
