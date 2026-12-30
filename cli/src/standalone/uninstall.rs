//! Uninstall the current standalone copy, never a checkout or a shared toolchain.
use super::{maven, present, setup, sha, state_dir, state_lock};
use crate::{lifecycle, wire::Request, Result};
use std::{
    env,
    fs::{self, File},
    io::ErrorKind,
    os::unix::fs::{MetadataExt, OpenOptionsExt},
    path::{Path, PathBuf},
};

pub const USAGE: &str = "ijctl [--json] uninstall [--dry-run | --yes]
  Stops all projects in IJCTL_HOME and removes their snapshots, indexes, logs,
  private runtime and this executable. Keeps IntelliJ Server, licenses and user repositories.
  --dry-run previews without stopping or removing anything.
  --yes skips confirmation; required for non-interactive removal.";

fn regular(path: &Path) -> Result<File> {
    if path.canonicalize()? != path {
        return Err(format!("Linked ijctl file: {}", path.display()).into());
    }
    let file = File::options()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)?;
    let m = file.metadata()?;
    // SAFETY: geteuid has no arguments or preconditions.
    if !m.is_file() || m.nlink() != 1 || m.uid() != unsafe { libc::geteuid() } {
        return Err(format!("Not a private ijctl file: {}", path.display()).into());
    }
    Ok(file)
}

fn executable() -> Result<PathBuf> {
    let exe = env::current_exe()?;
    let mut invoked = PathBuf::from(env::args_os().next().ok_or("Missing executable name")?);
    if invoked.components().count() == 1 {
        invoked = env::split_paths(&env::var_os("PATH").unwrap_or_default())
            .map(|dir| dir.join(&invoked))
            .find(|p| p.is_file())
            .ok_or("Cannot locate ijctl on PATH")?;
    }
    if invoked.is_symlink()
        || exe.is_symlink()
        || exe
            .file_name()
            .is_none_or(|name| name != env!("CARGO_PKG_NAME"))
        || invoked.canonicalize()? != exe.canonicalize()?
    {
        return Err("Run the installed ijctl file directly, not a link or a renamed binary".into());
    }
    Ok(exe.canonicalize()?)
}

fn managed_dir(path: &Path) -> Result<()> {
    lifecycle::private(path)?;
    if path.canonicalize()? != path
        || super::project::marker(path)?.is_some()
        || present(&path.join(".git"))?
    {
        return Err(format!(
            "Refusing to remove linked directory or checkout: {}",
            path.display()
        )
        .into());
    }
    Ok(())
}

fn digest(name: &str) -> bool {
    name.len() == 64 && name.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'))
}

#[derive(Default)]
struct Plan {
    projects: Vec<PathBuf>,
    files: Vec<PathBuf>,
    maven: Option<PathBuf>,
}

impl Plan {
    // IJCTL_HOME is configurable. Recognize individual generated objects, not the
    // entire directory. Unknown files, legacy engines and user caches stay put.
    fn inspect(state: &Path) -> Result<Self> {
        let mut plan = Self::default();
        let projects = state.join("projects");
        if present(&projects)? {
            lifecycle::private(&projects)?;
            for item in fs::read_dir(&projects)? {
                let item = item?;
                if !digest(&item.file_name().to_string_lossy()) {
                    continue;
                }
                let path = item.path();
                managed_dir(&path)?;
                regular(&path.join("launch.lock"))?;
                regular(&path.join("command.lock"))?;
                plan.projects.push(path);
            }
        }
        let runtime = state.join("runtime");
        if present(&runtime)? {
            lifecycle::private(&runtime)?;
            for item in fs::read_dir(&runtime)? {
                let item = item?;
                let name = item.file_name();
                let Some(hash) = name
                    .to_str()
                    .and_then(|n| n.strip_prefix("ijctl-daemon-"))
                    .and_then(|n| n.strip_suffix(".jar"))
                    .filter(|h| digest(h))
                else {
                    continue;
                };
                let path = item.path();
                if regular(&path)?.metadata()?.len() >= 1 << 20 || sha(&fs::read(&path)?) != hash {
                    return Err(format!("Unexpected daemon file: {}", path.display()).into());
                }
                plan.files.push(path);
            }
            let dist = runtime.join(maven::MAVEN);
            if !plan.files.is_empty() && present(&dist)? {
                managed_dir(&dist)?;
                regular(&runtime.join("tools.lock"))?;
                regular(&dist.join("bin/mvn"))?;
                regular(&dist.join("lib/maven-core-3.9.16.jar"))?;
                plan.maven = Some(dist);
            }
        }
        if !plan.projects.is_empty() || !plan.files.is_empty() {
            for name in ["install.lock", "runtime/tools.lock", "runtime/login.lock"] {
                let path = state.join(name);
                if present(&path)? {
                    regular(&path)?;
                    plan.files.push(path);
                }
            }
        }
        Ok(plan)
    }

    fn remove(&self, state: &Path) -> Result<usize> {
        if self.projects.is_empty() && self.files.is_empty() {
            return Ok(0);
        }
        // Also exclude launches by older clients that predate the IJCTL_HOME lock.
        let mut launches = Vec::new();
        for project in &self.projects {
            let lock = regular(&project.join("launch.lock"))?;
            lock.try_lock()
                .map_err(|_| "Project is starting or stopping; retry later")?;
            launches.push(lock);
        }
        let mut stopped = 0;
        for project in &self.projects {
            let command = regular(&project.join("command.lock"))?;
            match command.try_lock() {
                Ok(()) => continue, // No live JVM, even if a stale endpoint remains.
                Err(fs::TryLockError::WouldBlock) => (),
                Err(e) => return Err(e.into()),
            }
            // UDS names are relative. Use the normal authenticated stop and wait
            // for the index to flush. Never signal a PID from a file.
            env::set_current_dir(project)?;
            let connection = lifecycle::connection(false, false)?
                .ok_or("Project is busy without a reachable daemon; retry later")?;
            let reply = connection.call(&Request {
                op: "stop",
                arg: "",
            })?;
            if let Some(error) = reply.error {
                return Err(error.into());
            }
            lifecycle::wait_stopped()?;
            stopped += 1;
        }
        env::set_current_dir(state.parent().ok_or("Invalid IJCTL_HOME")?)?;
        for path in self.projects.iter().chain(&self.maven) {
            managed_dir(path)?;
            fs::remove_dir_all(path)?;
        }
        for path in &self.files {
            fs::remove_file(path)?;
        }
        for dir in [
            state.join("projects"),
            state.join("runtime"),
            state.to_owned(),
        ] {
            if let Err(e) = fs::remove_dir(dir) {
                if !matches!(e.kind(), ErrorKind::NotFound | ErrorKind::DirectoryNotEmpty) {
                    return Err(e.into());
                }
            }
        }
        Ok(stopped)
    }
}

pub fn run(dry_run: bool, yes: bool, json: bool) -> Result<u8> {
    if !dry_run && !yes && (json || !setup::interactive()) {
        return Err("Uninstall requires confirmation. Preview with ijctl uninstall --dry-run, then use ijctl uninstall --yes".into());
    }
    let exe = executable()?;
    let binary = regular(&exe)?;
    let (home, state) = state_dir()?;
    if home.starts_with(&state) || exe.starts_with(&state) || state.ends_with(".work") {
        return Err("Refusing unsafe IJCTL_HOME for uninstall".into());
    }
    let preview = format!(
        "Stop all ijctl daemons in {} and remove their snapshots, indexes, logs and private runtime.\n\
         Remove {}. Keep IntelliJ Server, licenses and user repositories.",
        state.display(), exe.display()
    );
    // Don't hold the installation lock while waiting for a human.
    if !dry_run && !yes && !setup::confirm(&preview)? {
        return Err("Uninstall cancelled.".into());
    }
    let guard = present(&state)?
        .then(|| state_lock(&state, !dry_run))
        .transpose()?;
    let plan = if guard.is_some() {
        Plan::inspect(&state)?
    } else {
        Plan::default()
    };
    let projects = plan.projects.len();
    let mut stopped = 0;
    if !dry_run {
        // A concurrent upgrade may have replaced the file while we waited.
        let check = || -> Result<()> {
            let now = regular(&exe)?.metadata()?;
            let original = binary.metadata()?;
            if now.ino() != original.ino() || now.dev() != original.dev() {
                return Err("The ijctl executable changed; refusing to remove it".into());
            }
            Ok(())
        };
        check()?;
        stopped = plan.remove(&state)?;
        check()?;
        fs::remove_file(&exe)?;
    }
    if json {
        println!(
            "{}",
            serde_json::json!({
                "uninstalled": !dry_run, "dryRun": dry_run, "executable": exe, "state": state,
                "projects": projects, "stopped": stopped, "privateMaven": plan.maven.is_some(),
                "stateRetained": present(&state)?
            })
        );
    } else if dry_run {
        println!(
            "Dry run: {preview}\nProjects: {projects}, private Maven: {}",
            plan.maven.is_some()
        );
    } else {
        println!("Uninstalled ijctl ({projects} projects, {stopped} daemons stopped).");
        if present(&state)? {
            println!("Preserved other files in {}", state.display());
        }
    }
    Ok(0)
}
