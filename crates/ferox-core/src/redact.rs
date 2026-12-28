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
/// credentials in a web address, private keys, and whose home directory a path is in. Characters
/// that show nothing, such as those that turn the direction of the text, are taken out. This is a
/// net under the text of others, not a licence: never put a secret into a message on purpose.
#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(from = "String")]
pub struct Redacted(String);

impl Redacted {
    pub fn new(text: &str) -> Self {
        let mut text = hide(text);
        // Until nothing changes, so that a text that was stored reads back as the same: the cut of
        // a long one can end in the middle of a word that was hidden.
        for _ in 0..4 {
            let again = hide(&text);
            if again == text {
                return Self(text);
            }
            text = again;
        }
        Self(HIDDEN.to_owned())
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

/// Whether a character shows nothing and can change how the text around it is shown, such as the
/// one that turns the rest of a line around. These are the format characters (Cf) and the line and
/// paragraph separators of Unicode 15.1. The list is fixed: a stored text may not turn invalid with
/// a new toolchain.
pub(crate) const fn is_format(c: char) -> bool {
    matches!(c,
        '\u{ad}' | '\u{600}'..='\u{605}' | '\u{61c}' | '\u{6dd}' | '\u{70f}'
        | '\u{890}'..='\u{891}' | '\u{8e2}' | '\u{180e}' | '\u{200b}'..='\u{200f}'
        | '\u{2028}'..='\u{202e}' | '\u{2060}'..='\u{2064}' | '\u{2066}'..='\u{206f}'
        | '\u{feff}' | '\u{fff9}'..='\u{fffb}' | '\u{110bd}' | '\u{110cd}'
        | '\u{13430}'..='\u{1343f}' | '\u{1bca0}'..='\u{1bca3}' | '\u{1d173}'..='\u{1d17a}'
        | '\u{e0001}' | '\u{e0020}'..='\u{e007f}'
    )
}

fn hide(text: &str) -> String {
    // They could also stand in the middle of the name of a secret.
    let text = text.replace(|c| is_format(c) && !c.is_whitespace(), "");
    // A private key has lines of its own, so it has to go before the lines are joined.
    let text = match text.find("-----BEGIN ") {
        Some(start) => format!("{}{HIDDEN}", &text[..start]),
        None => text,
    };
    let mut words: Vec<String> = Vec::new();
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
            hide_next =
                hide_next || word.len() > 1 || words.last().is_some_and(|last| is_secret(last));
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
        Some((end, _)) => format!("{}…", &line[..end]),
        None => line,
    }
}

/// The word without what is secret in it, and whether the next word is the secret.
fn hide_in_word(word: &str) -> (String, bool) {
    let mut ends = word.match_indices(['=', ':']).map(|(at, _)| at);
    if let Some(at) = ends.find(|&at| is_secret(&word[..at])) {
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
                "GET https://example.org/?a=1&access_token=abc&b=2",
                "GET https://example.org/?a=1&access_token=[hidden]",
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
            ("a\u{202e}b\u{2028}to\u{200b}ken=abc", "ab token=[hidden]"),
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

    /// A stored record holds the digest of its texts, so none may change by being read.
    #[test]
    fn every_mix_of_the_difficult_parts_reads_back_as_the_same() {
        const PARTS: [&str; 16] = [
            "token",
            "=",
            ":",
            " ",
            "Bearer",
            "--password",
            "/home/",
            "/",
            "://",
            "@",
            "…",
            "[hidden]",
            "-----BEGIN ",
            "a",
            "\n",
            "_key",
        ];
        let long = "x".repeat(MAX_CHARS - 12);
        let mut seed: u32 = 1;
        for round in 0..20_000 {
            let mut text = if round % 2 == 0 {
                long.clone()
            } else {
                String::new()
            };
            for _ in 0..12 {
                seed = seed.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
                text.push_str(PARTS[(seed >> 28) as usize]);
            }
            let once = Redacted::new(&text);
            assert_eq!(Redacted::new(once.as_str()), once, "{text:?}");
        }
    }
}
