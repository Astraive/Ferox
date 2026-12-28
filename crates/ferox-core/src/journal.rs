use std::{
    fs::{self, DirBuilder, File},
    io::{self, ErrorKind, Write},
    os::unix::fs::{DirBuilderExt, OpenOptionsExt},
    path::{Path, PathBuf},
};

use rustix::fs::{CWD, RenameFlags, renameat_with};

use crate::{DocumentError, OperationId, Record, from_json, to_json};

/// Where a Ferox system keeps the records of its operations.
///
/// `ferox-restore` puts an older `/` in the place of the current one, with its `/var/lib`, and
/// keeps `/var/log`. The records have to stay with the time that has passed: an older history would
/// let an approval count twice, and forget what an operation left uncertain.
pub const OPERATIONS_DIRECTORY: &str = "/var/log/ferox/operations";

/// The records of all approved operations of one system, each in a JSON file of its own.
///
/// A file is written beside its place and moved there when it is on the disk, so that a reader
/// always finds a whole one. An interrupted write can leave a file that ends in `.tmp`, which
/// nothing reads. Reading takes no lock and changes nothing.
#[derive(Debug, Clone)]
pub struct Journal {
    directory: PathBuf,
}

#[derive(Debug, thiserror::Error)]
pub enum JournalError {
    #[error("{}: {error}", path.display())]
    Io { path: PathBuf, error: io::Error },
    #[error("{}: {error}", path.display())]
    Document { path: PathBuf, error: DocumentError },
    #[error("{} is the record of another operation", path.display())]
    OtherOperation { path: PathBuf },
}

/// The moments of a write that a crash can come after.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Step {
    Created,
    Written,
    Flushed,
    Moved,
    Settled,
}

impl Journal {
    /// Creates nothing.
    pub fn new(directory: impl Into<PathBuf>) -> Self {
        Self {
            directory: directory.into(),
        }
    }

    /// The record of one operation, or `None` if there is none.
    pub fn record(&self, id: &OperationId) -> Result<Option<Record>, JournalError> {
        match self.read(&self.path(id)) {
            Err(JournalError::Io { error, .. }) if error.kind() == ErrorKind::NotFound => Ok(None),
            read => read.map(Some),
        }
    }

    /// Every record, the oldest first, with an answer of its own for each that cannot be used. It
    /// fails only when nobody can say which records there are.
    pub fn records(&self) -> Result<Vec<Result<Record, JournalError>>, JournalError> {
        let at = |error| self.at(&self.directory, error);
        let entries = match fs::read_dir(&self.directory) {
            Ok(entries) => entries,
            Err(error) if error.kind() == ErrorKind::NotFound => return Ok(Vec::new()),
            Err(error) => return Err(at(error)),
        };
        let mut paths = entries
            .map(|entry| entry.map(|entry| entry.path()))
            .collect::<io::Result<Vec<_>>>()
            .map_err(at)?;
        paths.retain(|path| path.extension().is_some_and(|name| name == "json"));
        // The name begins with the time.
        paths.sort();
        Ok(paths.iter().map(|path| self.read(path)).collect())
    }

    /// Stores a record that has no file yet. Its operation can never be recorded a second time.
    pub(crate) fn create(&self, record: &Record) -> Result<(), JournalError> {
        ensure_directory(&self.directory, 0o700)
            .map_err(|error| self.at(&self.directory, error))?;
        self.write(record, RenameFlags::NOREPLACE, &mut |_| {})
    }

    pub(crate) fn replace(&self, record: &Record) -> Result<(), JournalError> {
        self.write(record, RenameFlags::empty(), &mut |_| {})
    }

    fn write(
        &self,
        record: &Record,
        flags: RenameFlags,
        after: &mut dyn FnMut(Step),
    ) -> Result<(), JournalError> {
        let path = self.path(record.operation());
        let contents = to_json(record).map_err(|error| JournalError::Document {
            path: path.clone(),
            error: error.into(),
        })?;
        self.put(&path, format!("{contents:#}\n").as_bytes(), flags, after)
            .map_err(|error| self.at(&path, error))
    }

    fn put(
        &self,
        path: &Path,
        contents: &[u8],
        flags: RenameFlags,
        after: &mut dyn FnMut(Step),
    ) -> io::Result<()> {
        let beside = path.with_extension("tmp");
        let mut file = File::options()
            .write(true)
            .create(true)
            .truncate(true)
            .mode(0o600)
            .open(&beside)?;
        after(Step::Created);
        file.write_all(contents)?;
        after(Step::Written);
        file.sync_all()?;
        after(Step::Flushed);
        renameat_with(CWD, &beside, CWD, path, flags)?;
        after(Step::Moved);
        // The name is part of the directory, which has to reach the disk too.
        File::open(&self.directory)?.sync_all()?;
        after(Step::Settled);
        Ok(())
    }

    fn read(&self, path: &Path) -> Result<Record, JournalError> {
        let contents = fs::read(path).map_err(|error| self.at(path, error))?;
        let record: Record = from_json(&contents).map_err(|error| JournalError::Document {
            path: path.to_owned(),
            error,
        })?;
        if self.path(record.operation()) != path {
            return Err(JournalError::OtherOperation {
                path: path.to_owned(),
            });
        }
        Ok(record)
    }

    /// An ID holds no `/` and does not start with a dot.
    fn path(&self, id: &OperationId) -> PathBuf {
        self.directory.join(format!("{id}.json"))
    }

    fn at(&self, path: &Path, error: io::Error) -> JournalError {
        JournalError::Io {
            path: path.to_owned(),
            error,
        }
    }
}

/// Makes the directory and those above it, and flushes each new name. Only the last one gets
/// `mode`, those above it are open to read.
pub(crate) fn ensure_directory(directory: &Path, mode: u32) -> io::Result<()> {
    if directory.is_dir() {
        return Ok(());
    }
    let above = directory.parent().ok_or(ErrorKind::NotFound)?;
    ensure_directory(above, 0o755)?;
    match DirBuilder::new().mode(mode).create(directory) {
        // Another process was faster.
        Err(error) if error.kind() == ErrorKind::AlreadyExists && directory.is_dir() => Ok(()),
        Err(error) => Err(error),
        Ok(()) => File::open(above)?.sync_all(),
    }
}

#[cfg(test)]
mod tests {
    use std::{
        env,
        os::unix::process::ExitStatusExt,
        process::{Command, ExitStatus},
    };

    use jiff::Timestamp;
    use rustix::process::{Signal, getpid, kill_process};

    use super::*;
    use crate::{State, record::tests::example};

    const STEPS: [Step; 5] = [
        Step::Created,
        Step::Written,
        Step::Flushed,
        Step::Moved,
        Step::Settled,
    ];

    /// Writes the record in this directory on, and dies after the named step.
    #[test]
    #[ignore = "a process of its own for the test below"]
    fn write_and_die() {
        let journal = Journal::new(env::var_os("JOURNAL").unwrap());
        let last: usize = env::var("LAST_STEP").unwrap().parse().unwrap();
        let mut record = example();
        let mut flags = RenameFlags::NOREPLACE;
        if let Some(known) = journal.records().unwrap().pop() {
            record = known.unwrap();
            record.add(State::Applying { checkpoint: None }, Timestamp::now());
            flags = RenameFlags::empty();
        }
        let die = &mut |step| {
            if step == STEPS[last] {
                kill_process(getpid(), Signal::KILL).unwrap();
            }
        };
        journal.write(&record, flags, die).unwrap();
        unreachable!("this process is dead");
    }

    fn die_after(journal: &Journal, step: usize) -> ExitStatus {
        Command::new(env::current_exe().unwrap())
            .args(["--exact", "journal::tests::write_and_die", "--ignored"])
            .env("JOURNAL", &journal.directory)
            .env("LAST_STEP", step.to_string())
            .output()
            .unwrap()
            .status
    }

    #[test]
    fn a_process_killed_at_any_step_leaves_the_old_record_or_the_new_one() {
        for (step, name) in STEPS.iter().enumerate() {
            let directory = tempfile::tempdir().unwrap();
            let journal = Journal::new(directory.path());
            let is_moved = step >= 3;

            // The first record: there is none, or the whole one.
            assert_eq!(die_after(&journal, step).signal(), Some(9), "{name:?}");
            let records = journal.records().unwrap();
            assert_eq!(records.len(), usize::from(is_moved), "{name:?}");
            assert!(records.iter().all(Result::is_ok), "{name:?}: {records:?}");

            // The next state of a record that is there.
            let directory = tempfile::tempdir().unwrap();
            let journal = Journal::new(directory.path());
            let before = example();
            journal.create(&before).unwrap();
            assert_eq!(die_after(&journal, step).signal(), Some(9), "{name:?}");
            let after = journal.record(before.operation()).unwrap().unwrap();
            assert_eq!(after.history().len(), 1 + usize::from(is_moved), "{name:?}");
            assert_eq!(after.history()[0], before.history()[0]);
            assert!(!after.is_settled());
            assert_eq!(journal.records().unwrap().len(), 1);

            // What is left beside a record does not stop the next write.
            journal.replace(&before).unwrap();
        }
    }

    #[test]
    fn a_record_is_never_created_twice() {
        let directory = tempfile::tempdir().unwrap();
        let journal = Journal::new(directory.path().join("deep/operations"));
        let record = example();
        assert!(journal.record(record.operation()).unwrap().is_none());
        assert!(!directory.path().join("deep").exists());
        journal.create(&record).unwrap();
        let mut other = record.clone();
        other.add(State::Applying { checkpoint: None }, Timestamp::now());
        assert!(matches!(
            journal.create(&other),
            Err(JournalError::Io { error, .. }) if error.kind() == ErrorKind::AlreadyExists
        ));
        assert_eq!(journal.record(record.operation()).unwrap(), Some(record));
    }
}
