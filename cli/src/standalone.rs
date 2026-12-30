//! Installed macOS bundle: the JVM command is constructed here, never loaded from a checkout.
use crate::lifecycle::{private, Config};
use crate::Result;
use serde::Deserialize;
use std::{
    collections::HashMap,
    env, fs,
    fs::File,
    io::{self, Write},
    os::unix::fs::OpenOptionsExt,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::OnceLock,
};

#[cfg(not(all(target_os = "macos", target_arch = "aarch64")))]
compile_error!("The standalone engine currently requires macOS ARM64");

const ENGINE: &str = "ILS-271.4960.0";
const JAR: &[u8] = include_bytes!(env!("IJCTL_DAEMON_JAR"));
mod engine;
mod login;
mod maven;
mod project;
mod setup;
pub mod uninstall;
use setup::Setup;

struct Installation {
    home: PathBuf,
    state: PathBuf,
    project: PathBuf,
}
// Share the directory lock for this CLI invocation. The JVM retains only its
// per-project command.lock, so uninstall can still ask it to shut down.
static INSTALL: OnceLock<(Installation, File)> = OnceLock::new();

fn sha(bytes: &[u8]) -> String {
    unsafe extern "C" {
        fn CC_SHA256(data: *const u8, len: u32, out: *mut u8) -> *mut u8;
    }
    let mut hash = [0u8; 32];
    // SAFETY: CommonCrypto reads exactly len bytes and writes one 32-byte digest.
    unsafe {
        CC_SHA256(
            bytes.as_ptr(),
            bytes.len().try_into().unwrap(),
            hash.as_mut_ptr(),
        )
    };
    hash.iter().map(|b| format!("{b:02x}")).collect()
}

fn setting(name: &str) -> Result<Option<PathBuf>> {
    let value = env::var_os(name).map(PathBuf::from);
    if value.as_ref().is_some_and(|p| !p.is_absolute()) {
        return Err(format!("{name} must be an absolute path").into());
    }
    Ok(value)
}

fn present(path: &Path) -> io::Result<bool> {
    // A dangling link still occupies a path.
    match path.symlink_metadata() {
        Ok(_) => Ok(true),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e),
    }
}

fn directory(path: &Path) -> Result<()> {
    match fs::create_dir(path) {
        Err(e) if e.kind() != io::ErrorKind::AlreadyExists => return Err(e.into()),
        _ => (),
    }
    private(path)?;
    if path.canonicalize()? != path {
        return Err(format!("Linked runtime path: {}", path.display()).into());
    }
    Ok(())
}

fn state_dir() -> Result<(PathBuf, PathBuf)> {
    let home = setting("HOME")?.ok_or("Missing HOME")?.canonicalize()?;
    let state = setting("IJCTL_HOME")?.unwrap_or_else(|| home.join(".ijctl"));
    Ok((home, state))
}

fn state_lock(state: &Path, exclusive: bool) -> Result<File> {
    use std::os::unix::fs::MetadataExt;
    private(state)?;
    let guard = File::open(state)?;
    if exclusive {
        guard.try_lock()
    } else {
        guard.try_lock_shared()
    }
    .map_err(|_| "ijctl is busy. Wait for other commands to finish and retry")?;
    let path = state.symlink_metadata()?;
    let locked = guard.metadata()?;
    if path.ino() != locked.ino() || path.dev() != locked.dev() || state.canonicalize()? != state {
        return Err("Linked or replaced IJCTL_HOME".into());
    }
    Ok(guard)
}

pub fn workspace(create: bool) -> Result<Option<PathBuf>> {
    let project = match setting("IJCTL_PROJECT")? {
        Some(p) => Some(p),
        None => project::discover(&env::current_dir()?)?,
    };
    let Some(project) = project else {
        if !create {
            return Ok(None);
        }
        return Err(
            "No pom.xml, Gradle build or .idea/modules.xml found. Set IJCTL_PROJECT to the project root".into(),
        );
    };
    let project = project.canonicalize()?;
    if create {
        project::entry(&project)?;
    }
    let (home, state) = state_dir()?;
    if state.starts_with(&project) || project.starts_with(&state) {
        return Err("IJCTL_HOME and the checkout must be separate directories".into());
    }
    let projects = state.join("projects");
    let work = projects.join(sha(project.as_os_str().as_encoded_bytes()));
    if !create && !work.try_exists()? {
        return Ok(None);
    }
    if create {
        directory(&state)?;
    }
    let guard = state_lock(&state, false)?;
    for folder in [&projects, &work] {
        if create {
            directory(folder)?
        } else {
            private(folder)?
        }
    }
    INSTALL
        .set((
            Installation {
                home,
                state,
                project,
            },
            guard,
        ))
        .map_err(|_| "Project already selected")?;
    Ok(Some(work))
}

// Publish only complete verified files. Different projects can initialize concurrently.
fn publish(path: &Path, bytes: &[u8]) -> Result<()> {
    if path.symlink_metadata().is_ok_and(|m| !m.is_file()) {
        return Err(format!("Not a regular file: {}", path.display()).into());
    }
    if fs::read(path).is_ok_and(|b| b == bytes) {
        return Ok(());
    }
    let temp = path.with_extension(format!("tmp-{}", std::process::id()));
    let mut file = File::options()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open(&temp)?;
    let result = file
        .write_all(bytes)
        .and_then(|_| file.sync_all())
        .and_then(|_| fs::rename(&temp, path));
    if result.is_err() {
        let _ = fs::remove_file(temp);
    }
    result?;
    Ok(())
}

fn text(path: &Path) -> Result<String> {
    let s = path.to_str().ok_or("Expected UTF-8 installation paths")?;
    if s.contains([':', '"', '\n', '\r']) {
        return Err(format!("Unsupported JVM path: {s}").into());
    }
    Ok(s.to_owned())
}

fn subpath(path: &Path) -> Result<String> {
    Ok(format!(
        "(subpath {})",
        serde_json::to_string(&text(path)?)?
    ))
}

fn roots_on_path(binary: &str) -> Vec<PathBuf> {
    env::split_paths(&env::var_os("PATH").unwrap_or_default())
        .filter(|d| d.is_absolute())
        .filter_map(|d| d.join(binary).canonicalize().ok())
        .filter_map(|p| p.parent()?.parent().map(Path::to_owned))
        .collect()
}

fn find_tool(
    name: &str,
    binary: &str,
    candidates: Vec<PathBuf>,
    project: &Path,
) -> Result<PathBuf> {
    let choices = setting(name)?.map(|p| vec![p]).unwrap_or(candidates);
    for dir in choices {
        let Ok(root) = dir.canonicalize() else {
            continue;
        };
        if root.starts_with(project) {
            continue;
        }
        let Ok(exe) = root.join("bin").join(binary).canonicalize() else {
            continue;
        };
        if exe.is_file() && exe.starts_with(&root) {
            return Ok(root);
        }
    }
    Err(format!("Missing {binary}. Install it outside the project and set {name}").into())
}

fn project_sdk(i: &Installation, jdk: &Path) -> Result<PathBuf> {
    let mut candidates: Vec<_> = setting("JAVA_HOME")?.into_iter().collect();
    if let Ok(out) = Command::new("/usr/libexec/java_home")
        .args(["-F", "-v", "17"])
        .env_clear()
        .output()
    {
        if out.status.success() {
            candidates.push(String::from_utf8(out.stdout)?.trim().into());
        }
    }
    candidates.push(jdk.to_owned());
    find_tool("IJCTL_JDK_17", "java", candidates, &i.project)
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Launch {
    boot_class_path_jar_names: Vec<String>,
    additional_jvm_arguments: Vec<String>,
}

fn jars(dir: &Path, recursive: bool, out: &mut Vec<PathBuf>) -> Result<()> {
    let mut entries = fs::read_dir(dir)?.collect::<io::Result<Vec<_>>>()?;
    entries.sort_by_key(|e| e.file_name());
    for entry in entries {
        let path = entry.path();
        if recursive && entry.file_type()?.is_dir() {
            jars(&path, true, out)?;
        }
        if path.extension().is_some_and(|s| s == "jar")
            && entry.file_type()?.is_file()
            && !out.contains(&path)
        {
            out.push(path);
        }
    }
    Ok(())
}

fn classpath(bundle: &Path, jar: PathBuf, launch: &Launch) -> Result<String> {
    let lib = bundle.join("lib");
    let mut files = vec![jar];
    files.extend(
        launch
            .boot_class_path_jar_names
            .iter()
            .map(|p| lib.join(p))
            .filter(|p| p.is_file()),
    );
    jars(&lib, false, &mut files)?;
    let mut plugins = fs::read_dir(bundle.join("plugins"))?.collect::<io::Result<Vec<_>>>()?;
    plugins.sort_by_key(|e| e.file_name());
    for plugin in plugins {
        let dir = plugin.path().join("lib");
        if dir.is_dir() {
            jars(&dir, true, &mut files)?;
        }
    }
    Ok(env::join_paths(files)?
        .into_string()
        .map_err(|_| "Invalid engine classpath")?)
}

pub fn bootstrap(human: bool, lock: &File) -> Result<Config> {
    let mut setup = Setup::new(human)?;
    let (i, _) = INSTALL.get().ok_or("Missing project")?;
    let cfg = config(i, &mut setup)?;
    login::ensure(i, &cfg, &mut setup)?;
    if human {
        eprintln!("ijctl: license verified. Preparing project snapshot…");
    }
    prepare(i, &cfg, lock, setup.fetch_tools)?;
    if human {
        eprintln!("ijctl: opening the IntelliJ index (online import may take several minutes)…");
    }
    Ok(cfg)
}

fn config(i: &Installation, setup: &mut Setup) -> Result<Config> {
    let work = env::current_dir()?;
    let bundle = engine::locate(i, setup)?;
    let jdk = find_tool(
        "IJCTL_JDK_25",
        "java",
        vec![bundle.join("jbr/Contents/Home")],
        &i.project,
    )?;
    let sdk = project_sdk(i, &jdk)?;
    let entry = project::entry(&i.project)?;
    let tool = match entry {
        project::MAVEN => "maven",
        project::JPS => "jps",
        _ => "gradle",
    };
    let maven = (tool == "maven").then(|| maven::locate(i)).transpose()?;
    let version = fs::read_to_string(jdk.join("release"))?;
    if !version
        .lines()
        .any(|line| line.starts_with("JAVA_VERSION=\"25.") || line == "JAVA_VERSION=\"25\"")
    {
        return Err(
            "IntelliJ Server requires Java 25; unset IJCTL_JDK_25 to use its bundled runtime"
                .into(),
        );
    }
    let runtime = i.state.join("runtime");
    directory(&runtime)?;
    let jar = runtime.join(format!("ijctl-daemon-{}.jar", sha(JAR)));
    publish(&jar, JAR)?;
    for sub in ["system", "log", "tmp", "config", "index"] {
        directory(&work.join(sub))?;
    }
    let w = text(&work)?;
    let base = format!("(version 1)(allow default)(deny file-write*)(allow file-write* {} (literal \"/dev/null\"))", subpath(&work)?);
    // On first use, license status creates both directories before it can report
    // "not licensed". Allow mkdir only, and only for the status subprocess.
    let vendor = i.home.join("Library/Application Support/JetBrains");
    let license_policy = format!(
        "{base}(allow file-write-create (require-all (vnode-type DIRECTORY) \
         (require-any (literal {}) (literal {}))))",
        serde_json::to_string(&text(&vendor)?)?,
        serde_json::to_string(&text(&vendor.join("IntelliJServer"))?)?,
    );
    let mut allowed = vec![&work, &runtime, &bundle, &jdk, &sdk];
    let source_roots = if tool == "jps" {
        "/(src|test)/"
    } else {
        "/src/(main|test)/(java|kotlin)/"
    };
    let mut policy = format!(
        "{base}(deny file-read-data {} {})(allow file-read-data (require-all {} \
         (regex #\"{source_roots}.*[.](java|kt)$\")))",
        subpath(&i.home)?,
        subpath(&i.project)?,
        subpath(&i.project)?
    );
    let m2 = i.home.join(".m2");
    if let Some(dir) = &maven {
        if i.project.starts_with(&m2) || m2.starts_with(&i.project) {
            return Err("The Maven checkout must be separate from ~/.m2".into());
        }
        allowed.extend([dir, &m2]);
        policy.push_str(&format!(
            "(allow file-write-create (literal {}))(allow file-write* {})",
            serde_json::to_string(&text(&m2)?)?,
            subpath(&m2.join("repository"))?
        ));
    }
    let allowed = allowed
        .into_iter()
        .map(|p| subpath(p))
        .collect::<Result<Vec<_>>>()?
        .join(" ");
    policy.push_str(&format!("(allow file-read-data {allowed})"));
    let info: serde_json::Value =
        serde_json::from_slice(&fs::read(bundle.join("product-info.json"))?)?;
    let launch: Launch = serde_json::from_value(info["launch"][0].clone())?;
    let cp = classpath(&bundle, jar, &launch)?;
    let b = text(&bundle)?;
    let mut command = vec![
        "/usr/bin/sandbox-exec".into(),
        "-p".into(),
        policy,
        text(&jdk.join("bin/java"))?,
    ];
    command.extend(launch.additional_jvm_arguments.into_iter().filter(|s| {
        s.starts_with("--add-opens")
            || s.starts_with("--enable-native-access")
            || s.starts_with("-Didea.platform.prefix=")
    }));
    command.extend([
        format!("-Dintellij.platform.runtime.repository.path={b}/modules/module-descriptors.dat"),
        format!("-Didea.home.path={b}"),
        format!("-Didea.system.path={w}/system"),
        format!("-Didea.log.path={w}/log"),
        format!("-Didea.config.path={w}/config"),
        // Use the Server's Kotlin plugin layout, not IDEA's separate kotlinc installation.
        "-Dkotlin.plugin.layout=LSP".into(),
        "-Djava.awt.headless=true".into(),
        format!("-Djava.library.path={b}/lib/rocksdbjni"),
        "-Xmx2600m".into(),
        "-cp".into(),
        cp,
    ]);
    let mut vars = HashMap::from([
        ("HOME".into(), text(&i.home)?),
        ("TMPDIR".into(), format!("{w}/tmp")),
        // The Server's import worker is a separate JVM; on macOS it ignores TMPDIR.
        (
            "JAVA_TOOL_OPTIONS".into(),
            format!("-Djava.io.tmpdir=\"{w}/tmp\" -XX:-UsePerfData"),
        ),
        ("LANG".into(), "en_US.UTF-8".into()),
        ("JAVA_HOME".into(), text(&sdk)?),
        ("IJCTL_SOURCE_ROOT".into(), text(&i.project)?),
        ("IJCTL_BUILD_FILE".into(), entry.to_owned()),
        ("IJCTL_BUILD_TOOL".into(), tool.to_owned()),
    ]);
    let mut path = format!("{}/bin:/usr/bin:/bin:/usr/sbin:/sbin", text(&sdk)?);
    if let Some(dir) = maven {
        let dir = text(&dir)?;
        path = format!("{dir}/bin:{path}");
        vars.insert("MAVEN_HOME".into(), dir.clone());
        vars.insert("M2_HOME".into(), dir);
    } else if tool == "gradle" {
        // Never connect a build script to the user's unsandboxed Gradle daemon.
        let cache = work.join("gradle");
        directory(&cache)?;
        vars.insert("GRADLE_USER_HOME".into(), text(&cache)?);
    }
    vars.insert("PATH".into(), path);
    Ok(Config {
        work,
        bundle,
        license_policy,
        command,
        env: vars,
    })
}

fn prepare(i: &Installation, cfg: &Config, lock: &File, fetch_tools: bool) -> Result<()> {
    if let Some(maven) = cfg.env.get("MAVEN_HOME") {
        let lock = crate::lifecycle::lock_file(i.state.join("runtime/tools.lock"))?;
        lock.lock()?;
        maven::prepare(i, Path::new(maven), fetch_tools)?;
    }
    let mut command = cfg.command.clone();
    // Only the snapshot helper may inspect build files in the original checkout.
    command[2].push_str(&format!("(allow file-read-data {})", subpath(&i.project)?));
    let key = format!(
        "{}:{ENGINE}:{}:{}:{}:{}:{}",
        sha(JAR),
        cfg.env["JAVA_HOME"],
        cfg.env["IJCTL_BUILD_FILE"],
        cfg.env.get("MAVEN_HOME").map_or("", String::as_str),
        cfg.env["HOME"],
        command[3]
    );
    let log = cfg.work.join("prepare.log");
    let output = File::create(&log)?;
    let status = Command::new(&command[0])
        .args(&command[1..])
        .arg("SnapshotKt")
        .arg(key)
        .env_clear()
        .envs(&cfg.env)
        .stdin(Stdio::from(lock.try_clone()?))
        .stdout(output.try_clone()?)
        .stderr(output)
        .status()?;
    if !status.success() {
        return Err(format!(
            "Project snapshot failed. Check build files and source links; see {}",
            log.display()
        )
        .into());
    }
    Ok(())
}
