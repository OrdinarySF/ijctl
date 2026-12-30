//! Consent lasts for this invocation only. Environment permissions are per component.
use super::{
    engine::{AGREEMENT, FOLDER},
    Result, ENGINE,
};
use std::{
    env,
    io::{self, IsTerminal, Write},
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Login {
    Browser,
    Code,
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Step {
    Engine,
    Login,
}

pub(super) struct Setup {
    pub terminal: bool,
    pub login: Option<Login>,
    engine: Option<bool>,
    pub fetch_tools: bool,
    sign_in_confirmed: bool,
}

pub(super) fn interactive() -> bool {
    env::var_os("CI").is_none()
        && io::stdin().is_terminal()
        && io::stdout().is_terminal()
        && io::stderr().is_terminal()
}

pub(super) fn confirm(prompt: &str) -> Result<bool> {
    eprint!("ijctl: {prompt}\nType yes to continue, or press Enter to cancel: ");
    io::stderr().flush()?;
    let mut answer = String::new();
    io::stdin().read_line(&mut answer)?;
    Ok(answer.trim().eq_ignore_ascii_case("yes"))
}

impl Setup {
    pub fn new(human: bool) -> Result<Self> {
        let terminal = human && interactive();
        let ssh = ["SSH_TTY", "SSH_CLIENT", "SSH_CONNECTION"]
            .iter()
            .any(|k| env::var_os(k).is_some());
        let read = |key| env::var_os(key).map(|s| s.into_string().unwrap_or_default());
        Self::options(
            terminal,
            ssh,
            read("IJCTL_LOGIN").as_deref(),
            read("IJCTL_FETCH_ENGINE").as_deref(),
            read("IJCTL_FETCH_IMPORTER").as_deref(),
        )
    }

    fn options(
        terminal: bool,
        ssh: bool,
        mode: Option<&str>,
        engine: Option<&str>,
        tools: Option<&str>,
    ) -> Result<Self> {
        let login = match mode {
            Some("off") => None,
            None if engine == Some("0") && tools == Some("0") => None,
            None | Some("auto") => Some(if ssh { Login::Code } else { Login::Browser }),
            Some("browser") => Some(Login::Browser),
            Some("code") => Some(Login::Code),
            _ => return Err("IJCTL_LOGIN must be auto, browser, code or off".into()),
        };
        Ok(Self {
            terminal,
            login: login.filter(|_| terminal),
            engine: engine.map(|v| v == ENGINE),
            fetch_tools: matches!(tools, None | Some("1")),
            sign_in_confirmed: false,
        })
    }

    pub fn allow(&mut self, step: Step) -> Result<bool> {
        self.ask(step, confirm)
    }

    fn ask(&mut self, step: Step, confirm: impl FnOnce(&str) -> Result<bool>) -> Result<bool> {
        match step {
            Step::Engine if self.engine.is_some() => return Ok(self.engine == Some(true)),
            Step::Login if self.login.is_none() => return Ok(false),
            Step::Login if self.sign_in_confirmed => return Ok(true),
            _ if !self.terminal => return Ok(false),
            _ => (),
        }
        let mut prompt = match step {
            Step::Engine => format!(
                "IntelliJ Server {ENGINE} is missing. Download it from JetBrains to ~/Applications/{FOLDER} (~375 MiB)?\n\
                 Downloading or installing means you agree to the JetBrains User Agreement 2.0:\n\
                 {AGREEMENT}\nOnly proceed if you have read and agree to the terms. A separate license is required."
            ),
            Step::Login => "No active IntelliJ Server license was found.".into(),
        };
        if let Some(method) = self.login {
            prompt.push_str(match method {
                Login::Browser => "\nIf needed, ijctl will open the JetBrains sign-in page in your browser.",
                Login::Code => {
                    "\nIf needed, ijctl will start JetBrains sign-in with a link and a code in this terminal."
                }
            });
        }
        if self.fetch_tools {
            prompt.push_str("\nFor Maven builds, ijctl downloads Apache Maven 3.9.16 from Maven Central if needed.");
        }
        prompt.push_str("\nBuilds can run code and download dependencies. Maven uses your settings and local repository. Gradle may download its distribution. Only use trusted projects.");
        if !confirm(&prompt)? {
            return Err("Setup cancelled.".into());
        }
        self.sign_in_confirmed |= self.login.is_some();
        Ok(true)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn terminal_setup_once_only_for_disclosed_steps() {
        for (ssh, method, hint) in [
            (false, Login::Browser, "browser"),
            (true, Login::Code, "a code"),
        ] {
            let mut s = Setup::options(true, ssh, None, None, None).unwrap();
            assert_eq!(s.login, Some(method));
            assert!(s
                .ask(Step::Engine, |text| {
                    assert!(
                        text.contains(AGREEMENT)
                            && text.contains(hint)
                            && text.contains(FOLDER)
                            && text.contains("Maven Central")
                            && text.contains("local repository")
                    );
                    Ok(true)
                })
                .unwrap());
            assert!(s
                .ask(Step::Login, |_| panic!("unexpected second prompt"))
                .unwrap());
        }
    }

    #[test]
    fn unattended_downloads_never_authorize_login() {
        for value in [
            None,
            Some("0"),
            Some("1"),
            Some("yes"),
            Some("ILS-old"),
            Some(ENGINE),
        ] {
            let mut s = Setup::options(false, false, Some("browser"), value, None).unwrap();
            assert_eq!(s.login, None);
            assert_eq!(s.allow(Step::Engine).unwrap(), value == Some(ENGINE));
            assert!(s.fetch_tools);
            assert!(!s.allow(Step::Login).unwrap());
        }
        let mut s = Setup::options(true, true, Some("code"), Some(ENGINE), None).unwrap();
        assert!(s.allow(Step::Engine).unwrap());
        assert!(s.ask(Step::Login, |_| Ok(false)).is_err());
        assert!(!s.sign_in_confirmed);
    }

    #[test]
    fn explicit_setup_opt_outs_take_precedence() {
        let mut s = Setup::options(true, false, Some("off"), None, Some("0")).unwrap();
        assert!(s
            .ask(Step::Engine, |text| {
                assert!(!text.contains("sign-in") && !text.contains("Maven Central"));
                assert!(text.contains("local repository"));
                Ok(true)
            })
            .unwrap());
        assert!(!s.allow(Step::Login).unwrap());
        assert!(!s.fetch_tools);
        assert!(Setup::options(true, false, None, Some("0"), Some("0"))
            .unwrap()
            .login
            .is_none());
        assert!(Setup::options(true, false, Some("unknown"), None, None).is_err());
    }
}
