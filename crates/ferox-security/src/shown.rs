use ferox_core::Redacted;

const PERSONAL: &str = "[personal path]";
const HIDDEN: &str = "[hidden]";

/// Where the files of people are.
const HOMES: [&str; 6] = [
    "/home/",
    "/root/",
    "/run/media/",
    "/run/user/",
    "/media/",
    "~/",
];

/// How the tokens of well-known services begin, for one that stands in a text without a name.
const TOKENS: [&str; 15] = [
    "AIza",
    "AKIA",
    "ASIA",
    "eyJ",
    "gho_",
    "ghp_",
    "ghr_",
    "ghs_",
    "ghu_",
    "github_pat_",
    "glpat-",
    "npm_",
    "pypi-",
    "sk-",
    "xox",
];
const SHORTEST_TOKEN: usize = 20;

/// A text as a diagnosis may show it.
///
/// [`Redacted`] hides what has the name of a secret, and whose home directory a path is in. Here
/// the rest of such a path goes too, because the name of a file says something about its owner, and
/// so does a token of a well-known service that nothing announces. In doubt more is hidden: a path
/// can have spaces, so everything after it goes, up to its closing quote or the next `: `.
pub fn shown(text: &str) -> Redacted {
    let text = without_personal_paths(text);
    Redacted::new(&without_tokens(&text))
}

fn without_personal_paths(text: &str) -> String {
    let mut result = String::new();
    let mut rest = text;
    while let Some(start) = HOMES.iter().filter_map(|home| rest.find(home)).min() {
        let (before, path) = rest.split_at(start);
        result.push_str(before);
        result.push_str(PERSONAL);
        let end = match before.chars().next_back() {
            Some(quote @ ('"' | '\'' | '`')) => path.find(quote),
            Some('‘') => path.find('’'),
            Some('“') => path.find('”'),
            _ => path.find(": "),
        };
        rest = end.map_or("", |end| &path[end..]);
    }
    result + rest
}

fn without_tokens(text: &str) -> String {
    let is_part = |c: char| c.is_ascii_alphanumeric() || "_-.".contains(c);
    let mut result = String::new();
    let mut rest = text;
    while !rest.is_empty() {
        let end = rest.find(|c| !is_part(c)).unwrap_or(rest.len());
        let (word, after) = rest.split_at(end);
        let is_token = word.len() >= SHORTEST_TOKEN
            && TOKENS.iter().any(|beginning| word.starts_with(beginning));
        result.push_str(if is_token { HIDDEN } else { word });
        let next = after.find(is_part).unwrap_or(after.len());
        result.push_str(&after[..next]);
        rest = &after[next..];
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn secrets_and_the_names_of_personal_files_are_not_shown() {
        for (text, expected) in [
            ("jq 1.8.1-1 needs oniguruma", "jq 1.8.1-1 needs oniguruma"),
            ("/etc/ferox/system.toml", "/etc/ferox/system.toml"),
            ("/home/ada/Divorce/letter.pdf", "[personal path]"),
            ("/home/ada/My Divorce/letter.pdf", "[personal path]"),
            (
                "cannot read /home/ada/My tax.pdf: permission denied",
                "cannot read [personal path]: permission denied",
            ),
            (
                "cannot read '/home/ada/a: b.pdf' or \"/root/x y\", so stop",
                "cannot read '[personal path]' or \"[personal path]\", so stop",
            ),
            (
                "‘/run/media/ada/Backup 1’ is full",
                "‘[personal path]’ is full",
            ),
            ("file:///home/[hidden]/letter.pdf", "file://[personal path]"),
            ("cd ~/Private && token=abc", "cd [personal path]"),
            (
                "mirror said token=abc123 is old",
                "mirror said token=[hidden] is old",
            ),
            (
                "refused (ghp_0123456789abcdefghij0123456789)",
                "refused ([hidden])",
            ),
            (
                "refused eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln here",
                "refused [hidden] here",
            ),
            (
                "sk-learn and npm_config stay",
                "sk-learn and npm_config stay",
            ),
        ] {
            let once = shown(text);
            assert_eq!(once.as_str(), expected);
            assert_eq!(shown(once.as_str()), once, "not stable: {text}");
        }
    }
}
