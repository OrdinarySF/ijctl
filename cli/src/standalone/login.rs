//! Only JetBrains handles the browser redirect, authorization code and license store.
use super::{
    setup::{Login, Step},
    subpath, Config, Installation, Result, Setup,
};
use crate::lifecycle::{license, lock_file};
use std::{
    fs,
    path::Path,
    process::{Command, Stdio},
};

pub(super) fn ensure(i: &Installation, cfg: &Config, setup: &mut Setup) -> Result<()> {
    if license::active(cfg)? {
        return Ok(());
    }
    let Some(method) = setup.login else {
        return Err(format!(
            "No active IntelliJ Server license. Run ijctl start in an interactive terminal with sign-in enabled, or authorize {:?} using JetBrains, then retry.",
            cfg.bundle.join("bin/intellij-server")
        ).into());
    };
    // Different project launch locks can be held at once. Serialize account changes and
    // recheck after waiting: another invocation might already have completed sign-in.
    let guard = lock_file(i.state.join("runtime/login.lock"))?;
    guard.lock()?;
    verify_after_wait(
        || license::active(cfg),
        || {
            verify_launcher(&cfg.bundle)?;
            if !setup.allow(Step::Login)? {
                return Err("JetBrains sign-in is disabled".into());
            }
            sign_in(i, &cfg.bundle, method)
        },
    )
}

fn verify_after_wait(
    mut licensed: impl FnMut() -> Result<bool>,
    login: impl FnOnce() -> Result<()>,
) -> Result<()> {
    if !licensed()? {
        login()?;
        if !licensed()? {
            return Err("Sign-in finished but no valid IntelliJ Server license was found. Check your JetBrains entitlement, then retry.".into());
        }
    }
    Ok(())
}

// The login process needs network and keychain access. Do not hand the terminal to a
// script or an unsigned launcher found on PATH. Both native executables must be JetBrains'.
fn verify_launcher(bundle: &Path) -> Result<()> {
    for name in ["bin/intellij-server", "jbr/Contents/Home/bin/java"] {
        let exe = bundle.join(name);
        if exe.canonicalize()? != exe
            || !Command::new("/usr/bin/codesign")
                .env_clear()
                .args([
                    "--verify",
                    "--strict",
                    "-R=anchor apple generic and certificate leaf[subject.OU] = \"2ZEFAR8TH3\"",
                ])
                .arg(&exe)
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status()?
                .success()
        {
            return Err("Cannot verify the JetBrains launcher and runtime. Use an original, trusted IntelliJ Server distribution.".into());
        }
    }
    Ok(())
}

fn command(i: &Installation, bundle: &Path, dir: &Path, method: Login) -> Result<Command> {
    // Login is an interactive vendor process, separate from the analysis JVM.
    // Do not expose the checkout, project snapshots, inherited tokens or Java options.
    let policy = format!(
        "(version 1)(allow default)(deny file-read-data file-write* {} {})(deny file-write* {})",
        subpath(&i.project)?,
        subpath(&i.state.join("projects"))?,
        subpath(bundle)?
    );
    let mut cmd = Command::new("/usr/bin/sandbox-exec");
    cmd.args(["-p", &policy])
        .arg(bundle.join("bin/intellij-server"))
        .arg("--data-sharing=none")
        .arg(format!("--system-path={}", dir.join("system").display()))
        .args([
            "license",
            "login",
            match method {
                Login::Browser => "--browser",
                Login::Code => "--code",
            },
            "--timeout=5m",
        ])
        .current_dir(dir)
        .env_clear()
        .env("HOME", &i.home)
        .env("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
        .env("LANG", "en_US.UTF-8")
        .env("TMPDIR", dir.join("tmp"))
        .env(
            "IJ_JAVA_OPTIONS",
            "-Didea.log.path=log -Djava.io.tmpdir=tmp -XX:-UsePerfData",
        )
        .stdin(Stdio::inherit())
        .stdout(Stdio::inherit())
        .stderr(Stdio::inherit());
    Ok(cmd)
}

fn sign_in(i: &Installation, bundle: &Path, method: Login) -> Result<()> {
    // Outside runtime/ and projects/ so it is not a daemon class or project root.
    let dir = i.state.join(format!(".login-{}", std::process::id()));
    fs::create_dir(&dir)?;
    let result = (|| {
        for sub in ["tmp", "system", "log"] {
            fs::create_dir(dir.join(sub))?;
        }
        let instructions = match method {
            Login::Browser => "Sign in using the browser opened by JetBrains. If no browser opens, retry with IJCTL_LOGIN=code.",
            Login::Code => "Open the JetBrains URL in your browser. Paste the code only into the official prompt below, not into chat.",
        };
        eprintln!("ijctl: {instructions}");
        // Never pipe the code, browser URL or account information through ijctl.
        if !command(i, bundle, &dir, method)?.status()?.success() {
            return Err("JetBrains sign-in did not complete. Retry in a terminal with IJCTL_LOGIN=code or check your account.".into());
        }
        Ok(())
    })();
    let _ = fs::remove_dir_all(dir);
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn login_must_be_followed_by_a_successful_license_check() {
        verify_after_wait(|| Ok(true), || panic!("already signed in")).unwrap();
        let mut responses = [false, true].into_iter();
        verify_after_wait(|| Ok(responses.next().unwrap()), || Ok(())).unwrap();
        assert!(responses.next().is_none());
        assert!(verify_after_wait(|| Ok(false), || Ok(())).is_err());
        assert!(verify_after_wait(|| Ok(false), || Err("cancelled".into())).is_err());
        assert!(
            verify_after_wait(|| Err("failed".into()), || panic!("unknown license state")).is_err()
        );
    }

    #[test]
    fn login_only_passes_the_selected_official_flow() {
        let i = Installation {
            home: "/home/user".into(),
            state: "/private/state".into(),
            project: "/checkout".into(),
        };
        for (method, expected) in [(Login::Browser, "--browser"), (Login::Code, "--code")] {
            let cmd = command(&i, Path::new("/engine"), Path::new("/session"), method).unwrap();
            let args: Vec<_> = cmd.get_args().map(|s| s.to_str().unwrap()).collect();
            assert_eq!(
                &args[2..],
                &[
                    "/engine/bin/intellij-server",
                    "--data-sharing=none",
                    "--system-path=/session/system",
                    "license",
                    "login",
                    expected,
                    "--timeout=5m"
                ]
            );
            assert_eq!(cmd.get_envs().count(), 5);
        }
    }
}
