//! Optional, version-bound JetBrains download. No activation flags or stored consent.
use super::{
    directory, find_tool, present, roots_on_path, setting, setup::Step, subpath, Installation,
    Result, Setup, ENGINE,
};
use crate::lifecycle::lock_file;
use std::{
    fs, io,
    os::unix::fs::{MetadataExt, PermissionsExt},
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

pub(super) const AGREEMENT: &str = "https://www.jetbrains.com/legal/docs/toolbox/user/2.0/";
// Preserve the standalone distribution name rather than fabricating a .app bundle.
pub(super) const FOLDER: &str = "intellij-server-2027.1";
const PACKAGE: &str =
    "/language-server/intellij-server/271.4960.0/intellij-server-271.4960.0-aarch64.sit";
const SIZE: u64 = 393_245_603;
const SHA256: &str = "e1607ebb9666c52dcde756b5678ee6e30c6a1c03b9fc2ad38dec7225d2fab6bc";

pub(super) fn locate(i: &Installation, setup: &mut Setup) -> Result<PathBuf> {
    // An explicit configuration error must never trigger a download or silent fallback.
    if setting("IJCTL_SERVER_HOME")?.is_some() {
        let root = find_tool("IJCTL_SERVER_HOME", "intellij-server", vec![], &i.project)?;
        if !compatible(&root) {
            return Err(
                format!("Incompatible IntelliJ Server. Set IJCTL_SERVER_HOME to {ENGINE}").into(),
            );
        }
        return Ok(root);
    }
    let apps = i.home.join("Applications");
    let mut choices = jetbrains_locations(&i.home);
    for base in [apps.clone(), PathBuf::from("/Applications")] {
        choices.push(base.join(FOLDER));
        choices.push(base.join("IntelliJ Server.app/Contents"));
    }
    choices.extend(roots_on_path("intellij-server"));
    if let Some(root) = existing(i, choices)? {
        return Ok(root);
    }
    if apps.starts_with(&i.project) || i.project.starts_with(apps.join(FOLDER)) {
        return Err("IntelliJ Server must be installed outside the checkout".into());
    }
    let target = apps.join(FOLDER);
    if present(&target)? {
        return Err(format!(
            "IntelliJ Server destination {} is occupied. Not replacing it; set IJCTL_SERVER_HOME.",
            target.display()
        )
        .into());
    }
    if !setup.allow(Step::Engine)? {
        return Err(format!(
            "Missing IntelliJ Server {ENGINE}. Set IJCTL_SERVER_HOME or run ijctl start in a terminal. \
             Download implies agreement to {AGREEMENT} — only after acceptance, set \
             IJCTL_FETCH_ENGINE={ENGINE} for unattended download."
        )
        .into());
    }
    let interactive = setup.terminal;
    install(&apps, &i.state, |archive| {
        if interactive {
            eprintln!("ijctl: downloading IntelliJ Server {ENGINE} from JetBrains (~375 MiB)…");
        }
        download(archive, interactive)?;
        if interactive {
            eprintln!("ijctl: verifying and unpacking IntelliJ Server…");
        }
        verify(archive, SIZE, SHA256)
    })
}

// Clients choose the extraction parent. Only probe known product/version roots,
// never walk a cache looking for arbitrary executables.
fn jetbrains_locations(home: &Path) -> Vec<PathBuf> {
    let mut roots = Vec::new();
    for base in ["Library/Application Support", "Library/Caches"] {
        let product = home.join(base).join("JetBrains/IntelliJServer");
        for dir in [
            product.clone(),
            product.join(ENGINE),
            product.join(ENGINE.trim_start_matches("ILS-")),
        ] {
            roots.push(dir.join(FOLDER));
            roots.push(dir.join("intellij-server"));
            roots.push(dir);
        }
    }
    roots
}

fn existing(i: &Installation, choices: Vec<PathBuf>) -> Result<Option<PathBuf>> {
    for candidate in choices {
        let Ok(root) = candidate.canonicalize() else {
            continue;
        };
        if !root.starts_with(&i.project) && !i.project.starts_with(&root) && compatible(&root) {
            check(&root)?;
            return Ok(Some(root));
        }
    }
    // Reuse old installations in place. Never migrate or overwrite user files.
    let engines = i.state.join("engines");
    let legacy = engines.join(ENGINE);
    if present(&legacy)? {
        directory(&engines)?;
        check(&legacy)?;
        return Ok(Some(legacy));
    }
    Ok(None)
}

fn compatible(root: &Path) -> bool {
    fs::read_to_string(root.join("build.txt")).is_ok_and(|s| s.trim() == ENGINE)
}

fn check(root: &Path) -> Result<()> {
    let executable = |path: &str| {
        root.join(path)
            .symlink_metadata()
            .is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
    };
    if !root.symlink_metadata()?.is_dir()
        || !compatible(root)
        || !executable("bin/intellij-server")
        || !executable("jbr/Contents/Home/bin/java")
        || ![
            "product-info.json",
            "EULA.txt",
            "modules/module-descriptors.dat",
        ]
        .iter()
        .all(|p| root.join(p).is_file())
        || !["lib", "plugins"].iter().all(|p| root.join(p).is_dir())
    {
        return Err(format!("Incomplete or incompatible IntelliJ Server at {}. Not replacing it; check IJCTL_SERVER_HOME.", root.display()).into());
    }
    Ok(())
}

// JetBrains returns a temporary signed URL. Allow one hop to the exact same CDN object;
// never follow arbitrary redirects, forward credentials or log the query string.
fn allowed_redirect(url: &str) -> bool {
    let object = url.split('?').next().unwrap_or_default();
    matches!(
        object.strip_suffix(PACKAGE),
        Some("https://download-cdn.jetbrains.com" | "https://download-cdn.clf.jetbrains.com.cn")
    ) && !url.contains(['#', '\\'])
        && url.bytes().all(|c| c.is_ascii_graphic())
}

fn download(archive: &Path, progress: bool) -> Result<()> {
    let mut url = format!("https://download.jetbrains.com{PACKAGE}");
    for hop in 0..=1 {
        let out = Command::new("/usr/bin/curl")
            .env_clear()
            .args([
                "-q",
                "--proto",
                "=https",
                "--globoff",
                "--fail",
                "--connect-timeout",
                "15",
                "--max-time",
                "900",
                "--max-filesize",
                &SIZE.to_string(),
                "--write-out",
                "%{http_code} %{redirect_url}",
            ])
            .arg(if progress {
                "--progress-bar"
            } else {
                "--silent"
            })
            .arg("--output")
            .arg(archive)
            .arg(&url)
            .stdin(Stdio::null())
            .stderr(if progress {
                Stdio::inherit()
            } else {
                Stdio::null()
            })
            .output()?;
        let response = std::str::from_utf8(&out.stdout)?;
        let (code, next) = response.split_once(' ').unwrap_or(("unknown", ""));
        if !out.status.success() {
            return Err(format!(
                "JetBrains download failed (HTTP {code}, curl {}). Retry or set IJCTL_SERVER_HOME.",
                out.status
            )
            .into());
        }
        match code {
            "200" => return Ok(()),
            "301" | "302" | "303" | "307" | "308" if hop == 0 && allowed_redirect(next) => {
                url = next.to_owned();
            }
            _ => {
                return Err(
                    format!("Unexpected JetBrains response or redirect (HTTP {code})").into(),
                )
            }
        }
    }
    unreachable!()
}

fn verify(archive: &Path, size: u64, digest: &str) -> Result<()> {
    let file = fs::File::open(archive)?;
    if file.metadata()?.len() != size {
        return Err("Unexpected IntelliJ Server download size".into());
    }
    // Stream the archive through macOS's system tool instead of loading 375 MiB into Rust.
    let out = Command::new("/usr/bin/openssl")
        .env_clear()
        .args(["dgst", "-sha256", "-r"])
        .stdin(file)
        .output()?;
    if !out.status.success()
        || std::str::from_utf8(&out.stdout)?.split_whitespace().next() != Some(digest)
    {
        return Err("IntelliJ Server SHA-256 mismatch; refusing to unpack".into());
    }
    Ok(())
}

fn install(
    apps: &Path,
    state: &Path,
    fetch_verified: impl FnOnce(&Path) -> Result<()>,
) -> Result<PathBuf> {
    // Keep lock files out of the user's Applications folder.
    let lock = lock_file(state.join("install.lock"))?;
    lock.lock()?;
    if !present(apps)? {
        fs::create_dir(apps)?;
    }
    let meta = apps.symlink_metadata()?;
    // SAFETY: geteuid takes no arguments.
    if !meta.is_dir() || meta.uid() != unsafe { libc::geteuid() } || meta.mode() & 0o022 != 0 {
        return Err(
            "Use an owned, unlinked ~/Applications directory or set IJCTL_SERVER_HOME".into(),
        );
    }
    let target = apps.join(FOLDER);
    if present(&target)? {
        check(&target)?;
        return Ok(target);
    }
    let staging = apps.join(format!(".intellij-server-{}", std::process::id()));
    fs::create_dir(&staging)?;
    let result = (|| {
        let archive = staging.join("engine.sit");
        fetch_verified(&archive)?;
        let unpacked = staging.join("unpacked");
        fs::create_dir(&unpacked)?;
        // macOS bsdtar detects ZIP by its contents, not the JetBrains .sit extension.
        let policy = format!("(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* {} (literal \"/dev/null\"))", subpath(&unpacked)?);
        let status = Command::new("/usr/bin/sandbox-exec")
            .args(["-p", &policy, "/usr/bin/tar", "-xf"])
            .arg(&archive)
            .current_dir(&unpacked)
            .env_clear()
            .env("TMPDIR", &unpacked)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .status()?;
        if !status.success() {
            return Err("Cannot extract IntelliJ Server; check available disk space".into());
        }
        let root = if unpacked.join("build.txt").is_file() {
            unpacked
        } else {
            let mut roots = fs::read_dir(&unpacked)?
                .collect::<io::Result<Vec<_>>>()?
                .into_iter()
                .map(|e| e.path())
                .filter(|p| p.join("build.txt").is_file());
            let root = roots.next().ok_or("Missing IntelliJ Server in archive")?;
            if roots.next().is_some() {
                return Err("Multiple IntelliJ Server roots in archive".into());
            }
            root
        };
        check(&root)?;
        if present(&target)? {
            return Err("IntelliJ Server destination changed during download".into());
        }
        fs::rename(root, &target)?;
        Ok(target)
    })();
    let _ = fs::remove_dir_all(staging);
    result
}

#[cfg(test)]
mod tests;
