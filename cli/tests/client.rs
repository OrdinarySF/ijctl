//! Execute the real CLI against a one-shot protocol fixture, not the IntelliJ engine.
use serde_json::{json, Value};
use std::io::{Read, Write};
use std::net::TcpListener;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::{env, fs, thread, time::Duration};

const TOKEN: &str = "00000000-0000-4000-8000-000000000000";
const SYMBOL: &str = "Example#lookup(Long)";

struct Fixture(PathBuf);
impl Fixture {
    fn new(name: &str) -> Self {
        let base = PathBuf::from(env!("CARGO_TARGET_TMPDIR"));
        fs::create_dir_all(&base).unwrap();
        let root = base.join(format!("ijctl-{}-{name}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let fixture = Self(root);
        let dir = fixture.0.join(".work");
        let binary = env!("CARGO_BIN_EXE_ijctl");
        // On Linux a concurrent fork can inherit a copy's write handle and make
        // exec fail with ETXTBSY. Link the immutable Cargo binary when possible.
        if !cfg!(target_os = "linux") || fs::hard_link(binary, fixture.exe()).is_err() {
            fs::copy(binary, fixture.exe()).unwrap();
        }
        #[cfg(feature = "standalone")]
        {
            // Have the real launcher select its state, without loading any engine.
            let project = fixture.0.join("project");
            fs::create_dir(&project).unwrap();
            fs::write(project.join("pom.xml"), "<project/>").unwrap();
            let failure = fixture
                .command()
                .args(["--json", "start"])
                .output()
                .unwrap();
            assert_eq!(failure.status.code(), Some(3));
            assert!(String::from_utf8(failure.stdout)
                .unwrap()
                .contains("IJCTL_SERVER_HOME"));
            let mut projects = fs::read_dir(fixture.0.join("state/projects")).unwrap();
            let runtime = projects.next().unwrap().unwrap().path();
            assert!(projects.next().is_none());
            // Just a short alias for the test listener's bind; the CLI ignores this path.
            std::os::unix::fs::symlink(runtime, dir).unwrap();
        }
        #[cfg(not(feature = "standalone"))]
        {
            fs::create_dir(&dir).unwrap();
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                fs::set_permissions(dir, fs::Permissions::from_mode(0o700)).unwrap();
            }
        }
        fixture
    }

    fn command(&self) -> Command {
        let mut cmd = Command::new(self.exe());
        cmd.env("IJCTL_PROJECT", self.0.join("project"))
            .env("IJCTL_HOME", self.0.join("state"))
            .env("IJCTL_SERVER_HOME", self.0.join("missing"));
        cmd
    }

    fn exe(&self) -> PathBuf {
        self.0.join(format!("ijctl{}", env::consts::EXE_SUFFIX))
    }

    fn check<S: Read + Write>(
        &self,
        port: u16,
        reply_pid: u64,
        mut accept: impl FnMut() -> std::io::Result<S>,
    ) {
        let endpoint = json!({"port":port,"token":TOKEN,"pid":42,"version":1});
        let path = self.0.join(".work/endpoint.json");
        fs::write(&path, endpoint.to_string()).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(path, fs::Permissions::from_mode(0o600)).unwrap();
        }
        let mut child = self
            .command()
            .args(["--json", "refs", SYMBOL])
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let mut stream = (0..500)
            .find_map(|_| match accept() {
                Ok(stream) => Some(stream),
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                    assert!(
                        child.try_wait().unwrap().is_none(),
                        "CLI exited before connect"
                    );
                    thread::sleep(Duration::from_millis(10));
                    None
                }
                Err(e) => panic!("Accept failed: {e}"),
            })
            .expect("No client connected");
        let mut header = [0u8; 41];
        stream.read_exact(&mut header).unwrap();
        assert_eq!(&header[..36], TOKEN.as_bytes());
        assert_eq!(header[36], 1);
        let size = u32::from_be_bytes(header[37..].try_into().unwrap()) as usize;
        assert!(size < 16384);
        let mut request = vec![0; size];
        stream.read_exact(&mut request).unwrap();
        assert_eq!(
            serde_json::from_slice::<Value>(&request).unwrap(),
            json!({"op":"refs","arg":SYMBOL})
        );
        let reply = json!({"pid":reply_pid,"workspace":"fixture","project":"test","snapshot":true,
            "transport":if port==0 {"uds"} else {"tcp"},"modules":1,"sources":1,"tests":0,
            "operation":"refs","argument":SYMBOL,"symbol":"a.Example#lookup(java.lang.Long)",
            "raw":1,"locations":["目录/Example File.java:12"],"elapsedUs":1,"error":null});
        let body = reply.to_string();
        stream.write_all(&[1]).unwrap();
        stream
            .write_all(&(body.len() as u32).to_be_bytes())
            .unwrap();
        stream.write_all(body.as_bytes()).unwrap();
        drop(stream);
        let out = child.wait_with_output().unwrap();
        let result: Value = serde_json::from_slice(&out.stdout).unwrap();
        if reply_pid != endpoint["pid"] {
            assert_eq!(out.status.code(), Some(3));
            assert_eq!(result["error"], "Reply does not match this request");
            return;
        }
        assert!(out.status.success(), "{out:?}");
        assert_eq!(result["locations"], reply["locations"]);
        assert_eq!(result["symbol"], reply["symbol"]);
        assert_eq!(result["running"], true);
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[cfg(feature = "standalone")]
#[test]
fn installed_client_selects_reactor_without_trusting_checkout_state() {
    let fixture = Fixture::new("project");
    let root = fixture.0.join("project");
    let nested = root.join("module/src/main/java");
    fs::create_dir_all(&nested).unwrap();
    fs::write(root.join("module/pom.xml"), "<project/>").unwrap();
    fs::create_dir(root.join(".work")).unwrap();
    fs::write(root.join(".work/launch.json"), "not a launcher").unwrap();
    let run = |dir: &std::path::Path, op: &str| {
        fixture
            .command()
            .env_remove("IJCTL_PROJECT")
            .current_dir(dir)
            .args(["--json", op])
            .output()
            .unwrap()
    };
    let projects = fixture.0.join("state/projects");
    let r = run(&nested, "start");
    assert_eq!(r.status.code(), Some(3));
    assert!(String::from_utf8(r.stdout)
        .unwrap()
        .contains("IJCTL_SERVER_HOME"));
    assert_eq!(fs::read_dir(&projects).unwrap().count(), 1);
    let other = fixture.0.join("other");
    fs::create_dir(&other).unwrap();
    fs::create_dir(other.join(".git")).unwrap();
    let r = run(&other, "refs");
    assert_eq!(r.status.code(), Some(2));
    let r = run(&other, "start");
    assert!(String::from_utf8(r.stdout).unwrap().contains("pom.xml"));
    fs::write(other.join("pom.xml"), "<project/>").unwrap();
    assert!(run(&other, "status").status.success());
    assert_eq!(fs::read_dir(&projects).unwrap().count(), 1);
    assert_eq!(run(&other, "start").status.code(), Some(3));
    assert_eq!(fs::read_dir(projects).unwrap().count(), 2);
    assert!(!other.join(".work").exists());
}

#[cfg(feature = "standalone")]
#[test]
fn gradle_root_uses_settings_across_nested_modules_and_stops_at_git() {
    let f = Fixture::new("gradle");
    let root = f.0.join("gradle");
    let module = root.join("modules/service");
    let src = module.join("src/main/kotlin");
    fs::create_dir_all(&src).unwrap();
    fs::write(root.join("settings.gradle.kts"), "").unwrap();
    fs::write(module.join("build.gradle"), "").unwrap();
    let start = |explicit: bool| {
        let mut cmd = f.command();
        if explicit {
            cmd.env("IJCTL_PROJECT", &root);
        } else {
            cmd.env_remove("IJCTL_PROJECT");
        }
        let r = cmd
            .current_dir(&src)
            .args(["--json", "start"])
            .output()
            .unwrap();
        assert_eq!(r.status.code(), Some(3));
        serde_json::from_slice::<Value>(&r.stdout).unwrap()["error"]
            .as_str()
            .unwrap()
            .to_owned()
    };
    let count = || fs::read_dir(f.0.join("state/projects")).unwrap().count();
    assert!(start(false).contains("IJCTL_SERVER_HOME"));
    assert!(start(true).contains("IJCTL_SERVER_HOME"));
    assert_eq!(count(), 2); // Maven fixture + one Gradle build
    fs::create_dir(module.join(".git")).unwrap();
    assert!(start(false).contains("IJCTL_SERVER_HOME"));
    assert_eq!(count(), 3);
    fs::remove_file(root.join("settings.gradle.kts")).unwrap();
    std::os::unix::fs::symlink(module.join("build.gradle"), root.join("build.gradle.kts")).unwrap();
    assert!(start(true).contains("unlinked"));
}

#[cfg(feature = "standalone")]
#[test]
fn idea_project_requires_modules_and_prefers_the_build_system() {
    let f = Fixture::new("jps");
    let root = f.0.join("jps");
    let src = root.join("src/sample");
    fs::create_dir_all(&src).unwrap();
    fs::create_dir(root.join(".git")).unwrap();
    fs::create_dir(root.join(".idea")).unwrap();
    let run = || {
        let r = f
            .command()
            .env_remove("IJCTL_PROJECT")
            .current_dir(&src)
            .args(["--json", "start"])
            .output()
            .unwrap();
        assert_eq!(r.status.code(), Some(3));
        String::from_utf8(r.stdout).unwrap()
    };
    fs::write(root.join(".idea/workspace.xml"), "").unwrap();
    assert!(!run().contains("IJCTL_SERVER_HOME"));
    fs::write(root.join(".idea/modules.xml"), "").unwrap();
    assert!(run().contains("IJCTL_SERVER_HOME"));
    std::os::unix::fs::symlink("missing", root.join("build.gradle")).unwrap();
    assert!(run().contains("unlinked build.gradle"));
}

#[cfg(feature = "standalone")]
#[test]
fn first_license_check_can_create_only_the_vendor_directories() {
    use std::os::unix::fs::PermissionsExt;

    let f = Fixture::new("license");
    let support = f.0.join("Library/Application Support");
    let engine = f.0.join("engine");
    fs::create_dir_all(&support).unwrap();
    for dir in ["bin", "lib", "plugins"] {
        fs::create_dir_all(engine.join(dir)).unwrap();
    }
    fs::write(engine.join("build.txt"), "ILS-271.4960.0").unwrap();
    fs::write(engine.join("release"), "JAVA_VERSION=\"25\"").unwrap();
    for tool in ["bin/java", "bin/mvn"] {
        fs::write(engine.join(tool), "").unwrap();
    }
    fs::write(
        engine.join("product-info.json"),
        r#"{"launch":[{"bootClassPathJarNames":[],"additionalJvmArguments":[]}]}"#,
    )
    .unwrap();

    // Exercise the real macOS sandbox without running a JVM or accessing an account.
    let launcher = engine.join("bin/intellij-server");
    fs::write(
        &launcher,
        r#"#!/bin/sh
vendor="$HOME/Library/Application Support/JetBrains"
product="$vendor/IntelliJServer"
/bin/ln -s "$HOME" "$vendor" && exit 1
/bin/mkdir -p "$product" || exit 1
/bin/mkdir "$vendor/OtherProduct"
/bin/mkdir "$product/extra"
/usr/bin/touch "$product/file"
echo 'License: not licensed'
exit 2
"#,
    )
    .unwrap();
    fs::set_permissions(&launcher, fs::Permissions::from_mode(0o700)).unwrap();

    let out = f
        .command()
        .env("HOME", &f.0)
        .env("IJCTL_SERVER_HOME", &engine)
        .env("IJCTL_JDK_25", &engine)
        .env("IJCTL_JDK_17", &engine)
        .env("MAVEN_HOME", &engine)
        .args(["--json", "start"])
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(3));
    let body: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert!(
        body["error"]
            .as_str()
            .unwrap()
            .starts_with("No active IntelliJ Server license."),
        "{body}"
    );
    let vendor = support.join("JetBrains");
    assert!(vendor.join("IntelliJServer").is_dir());
    assert!(!vendor.join("OtherProduct").exists());
    assert!(!vendor.join("IntelliJServer/extra").exists());
    assert!(!vendor.join("IntelliJServer/file").exists());
}

#[cfg(feature = "standalone")]
#[test]
fn uninstall_requires_consent_and_preserves_unmanaged_files() {
    let f = Fixture::new("uninstall");
    let state = f.0.join("state");
    let run = |flags: &[&str]| {
        let out = f
            .command()
            .env("HOME", &f.0)
            .env_remove("IJCTL_PROJECT")
            .env("IJCTL_LOGIN", "not-a-setup-command")
            .current_dir(&f.0)
            .args(["--json", "uninstall"])
            .args(flags)
            .output()
            .unwrap();
        (
            out.status.code(),
            serde_json::from_slice::<Value>(&out.stdout).unwrap(),
        )
    };
    let project = f.0.join("project");
    std::os::unix::fs::symlink(&project, f.0.join(".work/source")).unwrap();
    for file in [
        "engines/ILS-old/bin/intellij-server",
        "projects/unrelated/pom.xml",
        "notes",
    ] {
        let path = state.join(file);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, "keep").unwrap();
    }
    assert_eq!(run(&[]).0, Some(3));
    assert_eq!(run(&["--yes", "--dry-run"]).0, Some(2));
    let (code, preview) = run(&["--dry-run"]);
    assert_eq!(code, Some(0), "{preview}");
    assert_eq!(preview["projects"], 1);
    assert_eq!(preview["uninstalled"], false);
    assert!(f.exe().exists() && f.0.join(".work/command.lock").exists());

    let (code, result) = run(&["--yes"]);
    assert_eq!(code, Some(0), "{result}");
    assert_eq!(result["uninstalled"], true);
    assert_eq!(result["stateRetained"], true);
    assert!(!f.exe().exists() && !f.0.join(".work").exists());
    assert!(project.join("pom.xml").is_file());
    assert!(state.join("projects/unrelated/pom.xml").is_file());
    assert!(state.join("engines/ILS-old/bin/intellij-server").is_file());
    assert!(state.join("notes").is_file());
}

#[cfg(feature = "standalone")]
#[test]
fn uninstall_rejects_links_unsafe_roots_and_busy_projects() {
    let f = Fixture::new("uninstall-guard");
    let state = f.0.join("state");
    let alias = f.0.join("linked-state");
    std::os::unix::fs::symlink(&state, &alias).unwrap();
    let refuse = |root: &std::path::Path| {
        let out = f
            .command()
            .env("HOME", &f.0)
            .env("IJCTL_HOME", root)
            .args(["--json", "uninstall", "--yes"])
            .output()
            .unwrap();
        assert_eq!(out.status.code(), Some(3), "{out:?}");
        assert!(f.exe().exists() && f.0.join(".work/command.lock").exists());
    };
    refuse(&alias);
    refuse(&f.0);
    for path in [
        state.clone(),
        f.0.join(".work/launch.lock"),
        f.0.join(".work/command.lock"),
    ] {
        let busy = fs::File::open(path).unwrap();
        busy.try_lock().unwrap();
        refuse(&state);
    }
    fs::create_dir(f.0.join(".work/.idea")).unwrap();
    for file in [
        "pom.xml",
        "build.gradle",
        "settings.gradle.kts",
        ".idea/modules.xml",
    ] {
        let marker = f.0.join(".work").join(file);
        fs::write(&marker, "not an ijctl snapshot").unwrap();
        refuse(&state);
        assert_eq!(
            fs::read_to_string(&marker).unwrap(),
            "not an ijctl snapshot"
        );
        fs::remove_file(marker).unwrap();
    }
    std::os::unix::fs::symlink(f.0.join("project"), state.join("runtime")).unwrap();
    refuse(&state);
    assert!(f.0.join("project/pom.xml").exists());
}

#[cfg(feature = "standalone")]
#[test]
fn default_state_is_isolated_from_legacy_installs() {
    let f = Fixture::new("migration");
    let legacy = f.0.join(".ij");
    fs::create_dir(&legacy).unwrap();
    fs::write(legacy.join("keep"), "original").unwrap();
    let run = |args: &[&str]| {
        Command::new(f.exe())
            .env_clear()
            .env("HOME", &f.0)
            .env("IJ_HOME", &legacy)
            .env("IJ_PROJECT", "invalid")
            .env("IJCTL_SERVER_HOME", f.0.join("missing"))
            .current_dir(f.0.join("project"))
            .arg("--json")
            .args(args)
            .output()
            .unwrap()
    };
    let start = run(&["start"]);
    assert_eq!(start.status.code(), Some(3));
    let error: Value = serde_json::from_slice(&start.stdout).unwrap();
    assert!(error["error"]
        .as_str()
        .unwrap()
        .contains("IJCTL_SERVER_HOME"));
    let state = f.0.join(".ijctl");
    assert!(state.join("projects").is_dir());
    let preview = run(&["uninstall", "--dry-run"]);
    let body: Value = serde_json::from_slice(&preview.stdout).unwrap();
    assert_eq!(body["state"], state.to_str().unwrap());
    assert_eq!(body["projects"], 1);
    assert!(run(&["uninstall", "--yes"]).status.success());
    assert!(!state.exists());
    assert_eq!(fs::read_to_string(legacy.join("keep")).unwrap(), "original");
    assert_eq!(fs::read_dir(legacy).unwrap().count(), 1);
}

#[cfg(feature = "standalone")]
#[test]
fn uninstall_without_state_removes_only_the_selected_copy() {
    let f = Fixture::new("uninstall-new");
    let run = |exe: PathBuf, flags: &[&str]| {
        Command::new(exe)
            .env_clear()
            .env("HOME", &f.0)
            .current_dir(&f.0)
            .arg("uninstall")
            .args(flags)
            .output()
            .unwrap()
    };
    let alias = f.0.join("alias");
    std::os::unix::fs::symlink(f.exe(), &alias).unwrap();
    assert_eq!(run(alias, &["--yes"]).status.code(), Some(3));
    assert_eq!(run(f.exe(), &[]).status.code(), Some(3));
    assert!(run(f.exe(), &["--dry-run"]).status.success());
    assert!(run(f.exe(), &["--yes"]).status.success());
    assert!(!f.exe().exists() && !f.0.join(".ijctl").exists());
    assert!(f.0.join("state/projects").is_dir());
}

#[test]
fn offline_commands_do_not_launch() {
    let fixture = Fixture::new("offline");
    for (args, code) in [
        (vec!["status"], 0),
        (vec!["stop"], 0),
        (vec!["refs"], 2),
        (vec!["refresh", ""], 2),
        (vec!["index"], 2),
        (vec!["start"], 3),
    ] {
        let output = fixture
            .command()
            .arg("--json")
            .args(&args)
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(code), "{args:?}");
        let body: Value = serde_json::from_slice(&output.stdout).unwrap();
        if code == 0 {
            assert_eq!(body, json!({"running":false}));
        } else {
            assert!(body["error"].is_string());
        }
    }
}

#[cfg(unix)]
#[test]
fn refuses_public_runtime_and_endpoint() {
    use std::os::unix::fs::PermissionsExt;
    let fixture = Fixture::new("permissions");
    let dir = fixture.0.join(".work");
    let path = dir.join("endpoint.json");
    fs::write(&path, "{}").unwrap();
    fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
    for (mode, hint) in [(0o700, "0600"), (0o755, "0700")] {
        fs::set_permissions(&dir, fs::Permissions::from_mode(mode)).unwrap();
        let output = fixture
            .command()
            .args(["--json", "status"])
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(3));
        assert!(String::from_utf8(output.stdout).unwrap().contains(hint));
    }
}

fn tcp_fixture(name: &str, reply_pid: u64) {
    let fixture = Fixture::new(name);
    let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
    listener.set_nonblocking(true).unwrap();
    fixture.check(listener.local_addr().unwrap().port(), reply_pid, || {
        let (stream, _) = listener.accept()?;
        // On macOS accepted sockets inherit O_NONBLOCK; only accept should poll.
        stream.set_nonblocking(false)?;
        stream.set_read_timeout(Some(Duration::from_secs(5)))?;
        Ok(stream)
    });
}

#[test]
fn tcp() {
    tcp_fixture("tcp", 42);
}

#[test]
fn rejects_reply_from_another_process() {
    tcp_fixture("wrong-pid", 43);
}

#[cfg(unix)]
#[test]
fn uds() {
    use std::os::unix::net::UnixListener;
    let fixture = Fixture::new("uds");
    // A deep runner checkout can overflow sun_path. Bind relative to the crate
    // without changing the working directory shared by parallel tests.
    let socket = fixture.0.join(".work/ijctl.sock");
    let path = env::current_dir()
        .unwrap()
        .parent()
        .and_then(|root| socket.strip_prefix(root).ok())
        .map(|relative| PathBuf::from("..").join(relative))
        .unwrap_or(socket);
    let listener = UnixListener::bind(path).unwrap();
    listener.set_nonblocking(true).unwrap();
    fixture.check(0, 42, || {
        let (stream, _) = listener.accept()?;
        stream.set_nonblocking(false)?;
        stream.set_read_timeout(Some(Duration::from_secs(5)))?;
        Ok(stream)
    });
}
