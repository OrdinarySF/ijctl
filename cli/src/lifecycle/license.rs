//! Official license status check for the standalone launcher. Never forward account output.
use super::{Config, Result};
use std::{
    env, fs,
    process::{Command, Stdio},
};

pub fn active(cfg: &Config) -> Result<bool> {
    if fs::read_to_string(cfg.bundle.join("build.txt"))?.trim() != "ILS-271.4960.0" {
        return Err("Unexpected IntelliJ Server build".into());
    }
    let output = Command::new("/usr/bin/sandbox-exec")
        .args(["-p", &cfg.license_policy])
        .arg(cfg.bundle.join("bin/intellij-server"))
        .arg("--data-sharing=none")
        .arg(format!(
            "--system-path={}",
            cfg.work.join("system").display()
        ))
        .args(["license", "status"])
        .env_clear()
        .env("HOME", env::var_os("HOME").ok_or("Missing HOME")?)
        .env("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
        .env(
            "IJ_JAVA_OPTIONS",
            "-Didea.log.path=log -Djava.io.tmpdir=tmp",
        )
        .env("NO_COLOR", "1")
        .env("TMPDIR", cfg.work.join("tmp"))
        .stdin(Stdio::null())
        .output()?;
    parse(output.status.code(), &output.stdout).ok_or_else(|| format!(
        "Cannot verify IntelliJ Server license ({}). Check {:?} license status and the bundled user agreement.",
        output.status, cfg.bundle.join("bin/intellij-server")
    ).into())
}

// ILS-271.4960.0 exits 2 and may append a reason to its negative status.
// Never open a sign-in flow on an unknown error or an ambiguous diagnostic.
fn parse(code: Option<i32>, stdout: &[u8]) -> Option<bool> {
    let text = std::str::from_utf8(stdout).ok()?;
    let mut states = text
        .lines()
        .filter_map(|line| line.trim().strip_prefix("License: "));
    let state = states.next()?;
    if states.next().is_some() {
        return None;
    }
    match (code, state) {
        (Some(0), "licensed") => Some(true),
        (Some(2), s) if s == "not licensed" || s.starts_with("not licensed, ") => Some(false),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::parse;
    #[test]
    fn requires_matching_exit_code_and_one_explicit_state() {
        assert_eq!(parse(Some(0), b"License: licensed\n"), Some(true));
        assert_eq!(
            parse(
                Some(2),
                b"License: not licensed, feature requests are parked (NoLicenseDiscovered)\n"
            ),
            Some(false)
        );
        for (code, text) in [
            (0, "License: not licensed"),
            (2, "License: licensed"),
            (11, "Bundled license agreement (EULA.txt) is not accepted."),
            (2, "License: unknown"),
            (2, "License: not licensed incorrectly"),
            (0, "License: licensed\nLicense: not licensed"),
        ] {
            assert_eq!(parse(Some(code), text.as_bytes()), None);
        }
    }
}
