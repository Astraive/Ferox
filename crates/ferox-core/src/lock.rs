use std::{
    fs::{File, TryLockError},
    io::{self, ErrorKind},
    path::{Path, PathBuf},
    thread,
    time::{Duration, Instant},
};

use crate::{RootId, journal::ensure_directory};

/// Where a Ferox system has its locks. They are gone after a restart, like their holders.
pub const LOCKS_DIRECTORY: &str = "/run/ferox/locks";

const PAUSE: Duration = Duration::from_millis(50);

/// A lock that belongs to someone else: a package manager or a provider. Ferox waits for it, and
/// never takes, breaks or removes it. The provider takes it by itself when it begins.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum NativeLock {
    /// Held while the file exists, as `/var/lib/pacman/db.lck`. A crash can leave it behind, and
    /// then only its owner's own repair may remove it.
    Presence(PathBuf),
    /// Held while someone has locked the file with flock(2).
    Flock(PathBuf),
}

impl NativeLock {
    fn is_held(&self) -> io::Result<bool> {
        let absent_is_free = |error: io::Error| match error.kind() {
            ErrorKind::NotFound => Ok(false),
            _ => Err(error),
        };
        match self {
            Self::Presence(path) => match path.symlink_metadata() {
                Ok(_) => Ok(true),
                Err(error) => absent_is_free(error),
            },
            Self::Flock(path) => match File::open(path) {
                // A shared lock is enough to see an exclusive one, and is given back at once.
                Ok(file) => match file.try_lock_shared() {
                    Ok(()) => Ok(false),
                    Err(TryLockError::WouldBlock) => Ok(true),
                    Err(TryLockError::Error(error)) => Err(error),
                },
                Err(error) => absent_is_free(error),
            },
        }
    }

    pub(crate) fn path(&self) -> &Path {
        match self {
            Self::Presence(path) | Self::Flock(path) => path,
        }
    }

    /// Whether the lock was free before the deadline.
    pub(crate) fn wait(&self, deadline: Instant) -> io::Result<bool> {
        until(deadline, || Ok((!self.is_held()?).then_some(()))).map(|free| free.is_some())
    }
}

/// The right to change one root through Ferox. The kernel takes it back when the process ends,
/// however it ends.
#[derive(Debug)]
pub(crate) struct RootLock {
    _file: File,
}

impl RootLock {
    /// `None` if another process of Ferox still has it at the deadline.
    pub fn acquire(directory: &Path, root: &RootId, deadline: Instant) -> io::Result<Option<Self>> {
        ensure_directory(directory, 0o700)?;
        // The file stays: removing it would let two processes lock two files of one name.
        let file = File::create(directory.join(format!("{root}.lock")))?;
        until(deadline, || match file.try_lock() {
            Ok(()) => Ok(Some(())),
            Err(TryLockError::WouldBlock) => Ok(None),
            Err(TryLockError::Error(error)) => Err(error),
        })
        .map(|locked| locked.map(|()| Self { _file: file }))
    }
}

/// Asks at least once, and again until there is an answer or the deadline has passed.
fn until<T>(
    deadline: Instant,
    mut ask: impl FnMut() -> io::Result<Option<T>>,
) -> io::Result<Option<T>> {
    loop {
        if let Some(answer) = ask()? {
            return Ok(Some(answer));
        }
        let left = deadline.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Ok(None);
        }
        thread::sleep(left.min(PAUSE));
    }
}
