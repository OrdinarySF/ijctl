use crate::{
    wire::{self, Connection, Endpoint},
    Result,
};
use std::{
    env,
    fs::File,
    io, thread,
    time::{Duration, Instant},
};

#[cfg(feature = "standalone")]
pub(crate) mod license;

#[cfg(feature = "standalone")]
pub struct Config {
    pub work: std::path::PathBuf,
    pub bundle: std::path::PathBuf,
    pub license_policy: String,
    pub command: Vec<String>,
    pub env: std::collections::HashMap<String, String>,
}

pub fn enter_runtime(create: bool) -> Result<bool> {
    #[cfg(unix)]
    unsafe {
        // SAFETY: this client is single-threaded and all runtime state is private.
        libc::umask(0o077);
    }
    #[cfg(feature = "standalone")]
    let dir = match crate::standalone::workspace(create)? {
        Some(dir) => dir,
        None => return Ok(false),
    };
    #[cfg(not(feature = "standalone"))]
    let dir = {
        let path = env::current_exe()?
            .parent()
            .ok_or("Missing installation directory")?
            .join(".work");
        if !create && !path.try_exists()? {
            return Ok(false);
        }
        path
    };
    private(&dir)?;
    // Short relative UDS path, even if the user's checkout is deeply nested.
    env::set_current_dir(dir)?;
    Ok(true)
}

pub fn private(dir: &std::path::Path) -> Result<()> {
    let meta = dir
        .symlink_metadata()
        .map_err(|_| "Missing private ijctl runtime directory")?;
    if !meta.is_dir() {
        return Err("Expected an ijctl runtime directory".into());
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        // SAFETY: geteuid has no arguments or preconditions.
        if meta.mode() & 0o077 != 0 || meta.uid() != unsafe { libc::geteuid() } {
            return Err("The ijctl runtime directory must be private (0700)".into());
        }
    }
    Ok(())
}

fn discover() -> Result<Option<Connection>> {
    let mut options = File::options();
    options.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    let file = match options.open("endpoint.json") {
        Ok(file) => file,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(e.into()),
    };
    let meta = file.metadata()?;
    if !meta.is_file() || meta.len() > 4096 {
        return Err("Invalid endpoint file".into());
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        // SAFETY: geteuid has no arguments or preconditions.
        if meta.mode() & 0o077 != 0 || meta.uid() != unsafe { libc::geteuid() } {
            return Err("Expected a private daemon endpoint (0600)".into());
        }
    }
    let ep: Endpoint = serde_json::from_reader(io::BufReader::new(file))?;
    if ep.version != 1 || ep.token.len() != 36 || !ep.token.is_ascii() || ep.pid == 0 {
        return Err("Unsupported daemon endpoint; check the installed version".into());
    }
    match wire::connect(ep) {
        Ok(conn) => Ok(Some(conn)),
        Err(e)
            if matches!(
                e.kind(),
                io::ErrorKind::NotFound | io::ErrorKind::ConnectionRefused
            ) =>
        {
            Ok(None)
        }
        Err(e) => Err(e.into()),
    }
}

pub fn lock_file(name: impl AsRef<std::path::Path>) -> Result<File> {
    let mut opts = File::options();
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    let file = opts.create(true).read(true).append(true).open(name)?;
    if !file.metadata()?.is_file() {
        return Err("Expected a regular lock file".into());
    }
    Ok(file)
}

pub fn launch_lock() -> Result<File> {
    // LockFileEx on Windows cannot lock an append-only handle.
    let guard = lock_file("launch.lock")?;
    guard.lock()?;
    Ok(guard)
}

pub fn connection(auto_start: bool, _interactive: bool) -> Result<Option<Connection>> {
    if let Some(c) = discover()? {
        return Ok(Some(c));
    }
    if !auto_start {
        return Ok(None);
    }
    let _guard = launch_lock()?;
    if let Some(c) = discover()? {
        return Ok(Some(c));
    }
    #[cfg(feature = "standalone")]
    {
        launch::spawn(_interactive).map(Some)
    }
    #[cfg(not(feature = "standalone"))]
    {
        Err("No local launcher for this installation; start the daemon first".into())
    }
}

pub fn wait_stopped() -> Result<()> {
    let start = Instant::now();
    while std::path::Path::new("endpoint.json").exists() || !index_released()? {
        if start.elapsed() > Duration::from_secs(20) {
            return Err("Daemon did not finish flushing within 20 seconds".into());
        }
        thread::sleep(Duration::from_millis(25));
    }
    Ok(())
}

#[cfg(target_os = "macos")]
fn index_released() -> Result<bool> {
    let file = File::open("command.lock")?;
    match file.try_lock() {
        Ok(()) => Ok(true),
        Err(std::fs::TryLockError::WouldBlock) => Ok(false),
        Err(std::fs::TryLockError::Error(e)) => Err(e.into()),
    }
}

#[cfg(not(target_os = "macos"))]
fn index_released() -> Result<bool> {
    Ok(true)
}

#[cfg(feature = "standalone")]
mod launch {
    use super::*;
    use std::{
        fs,
        os::unix::{fs::FileTypeExt, process::CommandExt},
        path::Path,
        process::{Command, Stdio},
    };

    pub fn spawn(_interactive: bool) -> Result<Connection> {
        let transport = env::var("IJCTL_TRANSPORT").unwrap_or_else(|_| "uds".into());
        if !matches!(transport.as_str(), "uds" | "tcp") {
            return Err("IJCTL_TRANSPORT must be uds or tcp".into());
        }
        let idle = env::var("IJCTL_IDLE_SECONDS")
            .unwrap_or_else(|_| "900".into())
            .parse::<u64>()?;
        if !(1..=86400).contains(&idle) {
            return Err("IJCTL_IDLE_SECONDS must be 1..86400".into());
        }
        // The child's stdin holds this open file
        // description until the JVM has flushed RocksDB and exited.
        let lock = lock_file("command.lock")?;
        lock.try_lock()
            .map_err(|_| "Index busy. Stop the active daemon before starting another.")?;
        let cfg = crate::standalone::bootstrap(_interactive, &lock)?;
        if let Ok(m) = fs::symlink_metadata(wire::SOCKET) {
            if !m.file_type().is_socket() {
                return Err(format!("Refusing to overwrite non-socket {}", wire::SOCKET).into());
            }
            fs::remove_file(wire::SOCKET)?;
        }
        if Path::new("endpoint.json").exists() {
            fs::remove_file("endpoint.json")?;
        }
        let log = File::create("daemon.log")?;
        // Only the sandboxed JVM is part of the analysis runtime.
        let mut command = Command::new(cfg.command.first().ok_or("Missing JVM command")?);
        command
            .args(&cfg.command[1..])
            .arg("ServerKt")
            .arg(transport)
            .arg(idle.to_string())
            .current_dir(&cfg.work)
            .env_clear()
            .envs(&cfg.env)
            .stdin(Stdio::from(lock))
            .stdout(log.try_clone()?)
            .stderr(log);
        // SAFETY: only async-signal-safe syscalls between fork and exec.
        unsafe {
            command.pre_exec(|| {
                if libc::setsid() == -1 {
                    return Err(io::Error::last_os_error());
                }
                libc::umask(0o077);
                Ok(())
            });
        }
        let mut child = command.spawn()?;
        // Import + indexing timeouts in Index.kt plus 30s for JVM startup.
        let timeout = 870;
        let start = Instant::now();
        loop {
            if let Some(code) = child.try_wait()? {
                return Err(format!(
                    "Daemon exited ({code}). Check project import, repositories and dependencies; see {}",
                    cfg.work.join("daemon.log").display()
                )
                .into());
            }
            if let Some(conn) = discover()? {
                return Ok(conn);
            }
            if start.elapsed() > Duration::from_secs(timeout) {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!(
                    "Startup timed out; see {}",
                    cfg.work.join("daemon.log").display()
                )
                .into());
            }
            thread::sleep(Duration::from_millis(40));
        }
    }
}
