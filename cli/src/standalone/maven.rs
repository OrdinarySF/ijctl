//! Install only Maven itself. Its resolver owns the repository, settings and artifacts.
//! No repository URLs, coordinates, credentials or executable scripts from the project.
use super::{find_tool, publish, roots_on_path, setting, sha, Installation, Result};
use std::{
    fs,
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

pub(super) const MAVEN: &str = "apache-maven-3.9.16";
const ARCHIVE: &str = "org/apache/maven/apache-maven/3.9.16/apache-maven-3.9.16-bin.tar.gz";
const DIGEST: &str = "80ffca22aed9e8b9713a232f3394fd81d7f20322df75efdb2b047dbd3e3a23bb";

fn central(path: &str, digest: &str) -> Result<Vec<u8>> {
    let out = Command::new("/usr/bin/curl")
        .env_clear()
        .args([
            "-q",
            "--proto",
            "=https",
            "--fail",
            "--silent",
            "--connect-timeout",
            "10",
            "--max-time",
            "60",
            "--max-filesize",
            "16777216",
        ])
        .arg(format!("https://repo.maven.apache.org/maven2/{path}"))
        .output()?;
    if !out.status.success() || sha(&out.stdout) != digest {
        return Err(format!("Cannot fetch or verify Maven Central artifact: {path}").into());
    }
    Ok(out.stdout)
}

pub(super) fn locate(i: &Installation) -> Result<PathBuf> {
    let mut choices: Vec<_> = setting("M2_HOME")?.into_iter().collect();
    // Use already installed wrapper distributions, never execute ./mvnw or a project installer.
    let wrapper = i.project.join(".mvn/wrapper/maven-wrapper.properties");
    if wrapper.canonicalize().is_ok_and(|p| p == wrapper) {
        if let Ok(props) = fs::read_to_string(wrapper) {
            if let Some(version) = props
                .lines()
                .find_map(|l| l.strip_prefix("distributionUrl="))
                .and_then(|s| s.rsplit('/').next())
                .and_then(|s| s.strip_suffix("-bin.zip"))
                .filter(|s| {
                    s.starts_with("apache-maven-3.")
                        && s.bytes()
                            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'.')
                })
            {
                let dists = i.home.join(".m2/wrapper/dists").join(version);
                for dist in fs::read_dir(dists).into_iter().flatten().flatten() {
                    choices.push(dist.path());
                    choices.push(dist.path().join(version));
                }
            }
        }
    }
    choices.extend(roots_on_path("mvn"));
    for base in [i.home.join("Applications"), PathBuf::from("/Applications")] {
        choices.push(base.join("IntelliJ IDEA.app/Contents/plugins/maven-plugin/lib/maven3"));
    }
    let managed = i.state.join("runtime").join(MAVEN);
    choices.push(managed.clone());
    match find_tool("MAVEN_HOME", "mvn", choices, &i.project) {
        Ok(p) => Ok(p),
        // Resolve the planned path now, but defer installation until the license check passes.
        Err(_) if !managed.try_exists()? && setting("MAVEN_HOME")?.is_none_or(|p| p == managed) => {
            Ok(managed)
        }
        Err(e) => Err(e),
    }
}

fn install(i: &Installation, path: &Path) -> Result<()> {
    let runtime = i.state.join("runtime");
    if path != runtime.join(MAVEN) || path.try_exists()? {
        return Err("Invalid Maven installation; set MAVEN_HOME".into());
    }
    let bytes = central(ARCHIVE, DIGEST)?;
    let staging = runtime.join(format!(".maven-{}", std::process::id()));
    fs::create_dir(&staging)?;
    let result = (|| {
        let archive = staging.join("maven.tar.gz");
        publish(&archive, &bytes)?;
        let status = Command::new("/usr/bin/tar")
            .env_clear()
            .env("TMPDIR", &staging)
            .args(["-xzf", "maven.tar.gz"])
            .current_dir(&staging)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .status()?;
        if !status.success() || !staging.join(MAVEN).join("bin/mvn").is_file() {
            return Err("Cannot extract Apache Maven".into());
        }
        fs::rename(staging.join(MAVEN), path)?;
        Ok(())
    })();
    let _ = fs::remove_dir_all(staging);
    result
}

pub(super) fn prepare(i: &Installation, maven: &Path, fetch_tools: bool) -> Result<()> {
    if maven.join("bin/mvn").is_file() {
        return Ok(());
    }
    if !fetch_tools {
        return Err("Missing Maven 3. Set MAVEN_HOME or allow IJCTL_FETCH_IMPORTER=1".into());
    }
    install(i, maven)
}
