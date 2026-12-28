use std::{
    collections::BTreeMap,
    fs::{self, File},
    io::{self, ErrorKind},
    path::{Path, PathBuf},
};

use ferox_api::PackageChange;
use ferox_core::{
    Digest, EffectKind, Generation, NativeLock, Plan, Provider as Identity, Redacted, RootId,
    Source, Target,
};

use super::{Provider, Seen, Wanted, package};

/// A root for tests: a directory, and only what is below it can change.
///
/// Each package is one file with the name `name@version`. `available/` has those that can be
/// installed, and `installed/` those that are. `lock` exists while someone changes them. The daemon
/// has this root only if whoever started it named the directory.
pub struct Fixture {
    directory: PathBuf,
}

/// Held while the file exists. It stays after a crash, as the lock of pacman does.
struct Lock(PathBuf);

impl Drop for Lock {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

impl Fixture {
    pub fn new(directory: PathBuf) -> Self {
        Self { directory }
    }

    pub fn root() -> RootId {
        "fixture".parse().expect("this is a valid ID")
    }

    fn list(&self, place: &str) -> Result<BTreeMap<String, String>, Redacted> {
        list(&self.directory.join(place)).map_err(|error| format!("{place}: {error}").into())
    }

    fn lock(&self) -> io::Result<Lock> {
        let path = self.directory.join("lock");
        File::create_new(&path).map(|_| Lock(path))
    }

    fn change(&self, plan: &Plan) -> io::Result<()> {
        let installed = self.directory.join("installed");
        for effect in &plan.proposal().effects {
            let file = |version: &String| format!("{}@{version}", effect.subject);
            if let Some(before) = &effect.before {
                fs::remove_file(installed.join(file(before)))?;
            }
            if let Some(after) = &effect.after {
                let from = self.directory.join("available").join(file(after));
                // A copy that was cut short has no name that counts as a package.
                let beside = installed.join(".new");
                fs::write(&beside, fs::read(from)?)?;
                fs::rename(beside, installed.join(file(after)))?;
            }
        }
        File::open(installed)?.sync_all()
    }
}

impl Provider for Fixture {
    fn native_locks(&self) -> Vec<NativeLock> {
        vec![NativeLock::Presence(self.directory.join("lock"))]
    }

    fn look(&self) -> Result<Seen, Redacted> {
        let packages = self.list("installed")?;
        Ok(Seen {
            target: Target {
                root: Self::root(),
                generation: Generation::try_from(state(&packages)?)
                    .map_err(|error| error.to_string())?,
            },
            provider: Identity {
                name: "fixture".parse().expect("this is a valid name"),
                major: 1,
                minor: 0,
            },
            source: Some(Source {
                name: "available".parse().expect("this is a valid name"),
                snapshot: state(&self.list("available")?)?
                    .try_into()
                    .map_err(|error: ferox_core::IdentifierError| error.to_string())?,
            }),
            packages,
        })
    }

    fn resolve(&self, change: &PackageChange, seen: &Seen) -> Result<Wanted, Redacted> {
        let available = self.list("available")?;
        let mut effects = std::collections::BTreeSet::new();
        for name in &change.install {
            let after = available
                .get(name.as_str())
                .ok_or_else(|| format!("there is no package `{name}`"))?;
            effects.insert(package(
                name.as_str(),
                seen.packages.get(name.as_str()),
                Some(after),
            ));
        }
        for name in &change.remove {
            effects.insert(package(
                name.as_str(),
                seen.packages.get(name.as_str()),
                None,
            ));
        }
        effects.retain(|effect| effect.before != effect.after);
        Ok(Wanted {
            effects,
            unknown: vec![],
            limitations: vec!["This root is a directory for tests, and has no checkpoint.".into()],
        })
    }

    fn apply(&self, plan: &Plan) -> Result<(), Redacted> {
        let text = |error: io::Error| Redacted::from(error.to_string());
        let _lock = self.lock().map_err(text)?;
        if self.look()?.target != plan.proposal().target {
            return Err("the root changed before the work began".into());
        }
        if let Some(effect) = plan
            .proposal()
            .effects
            .iter()
            .find(|effect| effect.kind != EffectKind::Package)
        {
            return Err(
                format!("this provider makes no effect of the kind {}", effect.kind).into(),
            );
        }
        self.change(plan).map_err(text)
    }
}

fn state(packages: &BTreeMap<String, String>) -> Result<String, Redacted> {
    let digest = Digest::of_json(packages).map_err(|error| error.to_string())?;
    Ok(digest.into())
}

fn list(directory: &Path) -> io::Result<BTreeMap<String, String>> {
    let mut packages = BTreeMap::new();
    for entry in fs::read_dir(directory)? {
        let file = entry?.file_name();
        let Some((name, version)) = file.to_str().and_then(|file| file.rsplit_once('@')) else {
            continue;
        };
        if packages
            .insert(name.to_owned(), version.to_owned())
            .is_some()
        {
            let message = format!("`{name}` is there in two versions");
            return Err(io::Error::new(ErrorKind::InvalidData, message));
        }
    }
    Ok(packages)
}
