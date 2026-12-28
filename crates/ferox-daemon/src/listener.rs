use std::{
    collections::BTreeMap,
    env,
    fs::{self, File, Permissions, TryLockError},
    io::{self, ErrorKind},
    os::unix::{
        fs::{FileTypeExt, PermissionsExt},
        net::{UnixDatagram, UnixListener, UnixStream},
    },
    path::Path,
    sync::{Mutex, PoisonError},
    thread,
    time::Duration,
};

use ferox_api::{ErrorCode, Refusal, refuse, serve};
use ferox_core::Redacted;
use ferox_security::{Caller, Guard, Policy};
use rustix::net::sockopt::socket_peercred;

use crate::host::System;

/// How long a caller may be silent inside a message or between two.
const PATIENCE: Duration = Duration::from_secs(30);
/// How many connections one user can have, so that nobody keeps the others out.
const PER_USER: usize = 8;
/// How many all users but the administrators can have together.
const ORDINARY: usize = 64;

/// The one socket of the daemon. Nobody else can open it while this exists.
pub struct Listener {
    socket: UnixListener,
    _lock: File,
}

impl Listener {
    pub fn open(path: &Path) -> io::Result<Self> {
        let at = |path: &Path, error: io::Error| {
            io::Error::new(error.kind(), format!("{}: {error}", path.display()))
        };
        let directory = path.parent().ok_or(ErrorKind::InvalidInput)?;
        fs::create_dir_all(directory).map_err(|error| at(directory, error))?;
        // A second daemon ends here, before it takes the socket away from the first.
        let lock_path = path.with_extension("lock");
        let lock = File::options()
            .write(true)
            .create(true)
            .truncate(false)
            .open(&lock_path)
            .map_err(|error| at(&lock_path, error))?;
        match lock.try_lock() {
            Ok(()) => {}
            Err(TryLockError::WouldBlock) => {
                let error = io::Error::new(ErrorKind::AddrInUse, "another feroxd serves here");
                return Err(at(path, error));
            }
            Err(TryLockError::Error(error)) => return Err(at(&lock_path, error)),
        }
        // What a daemon left that was killed. Anything else is not ours to remove.
        match path.symlink_metadata() {
            Ok(found) if found.file_type().is_socket() => fs::remove_file(path),
            Ok(_) => Err(io::Error::new(
                ErrorKind::AlreadyExists,
                "this is no socket",
            )),
            Err(error) if error.kind() == ErrorKind::NotFound => Ok(()),
            Err(error) => Err(error),
        }
        .and_then(|()| {
            let socket = UnixListener::bind(path)?;
            fs::set_permissions(path, Permissions::from_mode(0o666))?;
            Ok(Self {
                socket,
                _lock: lock,
            })
        })
        .map_err(|error| at(path, error))
    }

    /// Answers each connection in a thread of its own, for the user that the kernel names. This
    /// only returns with an error of the socket itself.
    pub fn serve(&self, policy: &Policy, system: &System) -> io::Result<()> {
        let open = Mutex::new(BTreeMap::new());
        thread::scope(|scope| {
            loop {
                let stream = match self.socket.accept() {
                    Ok((stream, _)) => stream,
                    Err(error) if is_of_one_connection(&error) => continue,
                    Err(error) => return Err(error),
                };
                let open = &open;
                let Some(connection) = Connection::admit(stream, policy, open) else {
                    continue;
                };
                // Without a thread this connection ends, and the others go on.
                let _ = thread::Builder::new()
                    .spawn_scoped(scope, move || connection.answer(policy, system));
            }
        })
    }
}

/// Whether the daemon can go on after this. When the system is out of files or memory, the
/// connections that end give some back.
fn is_of_one_connection(error: &io::Error) -> bool {
    let is_short = [
        rustix::io::Errno::MFILE,
        rustix::io::Errno::NFILE,
        rustix::io::Errno::NOBUFS,
        rustix::io::Errno::NOMEM,
    ]
    .iter()
    .any(|errno| error.raw_os_error() == Some(errno.raw_os_error()));
    if is_short {
        thread::sleep(Duration::from_millis(100));
    }
    is_short
        || matches!(
            error.kind(),
            ErrorKind::Interrupted | ErrorKind::ConnectionAborted
        )
}

type Open = Mutex<BTreeMap<u32, usize>>;

struct Connection<'o> {
    stream: UnixStream,
    caller: Caller,
    open: &'o Open,
}

impl<'o> Connection<'o> {
    fn admit(mut stream: UnixStream, policy: &Policy, open: &'o Open) -> Option<Self> {
        // The user that connected. A process that gave the socket away since speaks for that user.
        let caller = Caller::new(socket_peercred(&stream).ok()?.uid.as_raw());
        for set in [UnixStream::set_read_timeout, UnixStream::set_write_timeout] {
            set(&stream, Some(PATIENCE)).ok()?;
        }
        let mut counts = open.lock().unwrap_or_else(PoisonError::into_inner);
        let is_ordinary = |uid: u32| !policy.is_administrator(Caller::new(uid));
        let ordinary: usize = counts
            .iter()
            .filter(|(uid, _)| is_ordinary(**uid))
            .map(|(_, count)| count)
            .sum();
        let own = counts.entry(caller.uid()).or_default();
        if is_ordinary(caller.uid()) && (*own >= PER_USER || ordinary >= ORDINARY) {
            drop(counts);
            let message = Redacted::new("there are too many connections; try again later");
            // It is a few bytes into an empty buffer, so this does not wait.
            let _ = refuse(&mut stream, Refusal::new(ErrorCode::Busy, message));
            return None;
        }
        *own += 1;
        drop(counts);
        Some(Self {
            stream,
            caller,
            open,
        })
    }

    fn answer(mut self, policy: &Policy, system: &System) {
        // How a connection ends says nothing about the daemon.
        let _ = serve(&Guard::new(policy, self.caller, system), &mut self.stream);
    }
}

impl Drop for Connection<'_> {
    fn drop(&mut self) {
        let mut counts = self.open.lock().unwrap_or_else(PoisonError::into_inner);
        if let Some(count) = counts.get_mut(&self.caller.uid()) {
            *count -= 1;
            if *count == 0 {
                counts.remove(&self.caller.uid());
            }
        }
    }
}

/// Tells systemd that callers can come, if it started this and waits for it.
pub fn notify_ready() -> io::Result<()> {
    let Some(path) = env::var_os("NOTIFY_SOCKET").filter(|path| !path.is_empty()) else {
        return Ok(());
    };
    UnixDatagram::unbound()?.send_to(b"READY=1", path)?;
    Ok(())
}
