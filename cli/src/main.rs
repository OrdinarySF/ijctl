mod lifecycle;
#[cfg(feature = "standalone")]
mod standalone;
mod wire;
use std::{env, process::ExitCode};
use wire::Request;

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
const USAGE: &str = concat!(
    env!("CARGO_PKG_NAME"),
    " ",
    env!("CARGO_PKG_VERSION"),
    " — local IntelliJ Java and Kotlin analysis
Usage: ijctl [--json] start | status | stop | refs SYMBOL | refresh SOURCE_PATH
  ijctl refs 'UserApi#validateUser(Long)'
  ijctl --json refs 'com.example.UserService#getUser(java.lang.Long)'
Paths are relative to the project root. Kotlin symbols use JVM signatures."
);

fn run(args: &[String], json: bool) -> Result<u8> {
    let request = match args {
        [] | [_] if args.is_empty() || matches!(args[0].as_str(), "--help" | "-h") => {
            println!("{USAGE}");
            #[cfg(feature = "standalone")]
            println!("{}\n\nAuto-detects Maven, Gradle and IntelliJ JPS roots (IJCTL_PROJECT). Requires licensed IntelliJ Server ILS-271.4960.0 (IJCTL_SERVER_HOME).
If missing, ijctl asks before downloading from JetBrains (download implies agreement):
https://www.jetbrains.com/legal/docs/toolbox/user/2.0/
After accepting the terms, use IJCTL_FETCH_ENGINE=ILS-271.4960.0 for unattended download.
For Maven projects, ijctl can install Apache Maven 3.9.16 from Maven Central.
IJCTL_FETCH_ENGINE=0 or IJCTL_FETCH_IMPORTER=0 disables the respective setup download only.
Interactive setup offers JetBrains sign-in if needed (browser locally, code over SSH).
IJCTL_LOGIN=auto|browser|code|off. No prompts or sign-in with --json, CI or redirected I/O.
Private state: IJCTL_HOME or ~/.ijctl.
Online imports can run build code, including with --json. Only analyze trusted projects.
Gradle uses a private cache and may download a distribution and dependencies.
Maven uses its own settings and local repository (normally ~/.m2/repository).
New IntelliJ Server installations go to ~/Applications/intellij-server-2027.1.", standalone::uninstall::USAGE);
            #[cfg(not(feature = "standalone"))]
            println!("Client build: requires a provisioned local daemon runtime.");
            return Ok(0);
        }
        #[cfg(feature = "standalone")]
        [op, flag] if op == "uninstall" && matches!(flag.as_str(), "-h" | "--help") => {
            println!("{}", standalone::uninstall::USAGE);
            return Ok(0);
        }
        #[cfg(feature = "standalone")]
        [op] if op == "uninstall" => return standalone::uninstall::run(false, false, json),
        #[cfg(feature = "standalone")]
        [op, flag] if op == "uninstall" && matches!(flag.as_str(), "--dry-run" | "--yes") => {
            return standalone::uninstall::run(flag == "--dry-run", flag == "--yes", json)
        }
        [op] if op == "--version" => {
            println!("{} {}", env!("CARGO_PKG_NAME"), env!("CARGO_PKG_VERSION"));
            return Ok(0);
        }
        [op] if matches!(op.as_str(), "status" | "start" | "stop") => Request {
            op: if op == "start" { "status" } else { op },
            arg: "",
        },
        [op, arg] if matches!(op.as_str(), "refs" | "refresh") && !arg.is_empty() => {
            Request { op, arg }
        }
        _ => {
            if json {
                println!(
                    "{}",
                    serde_json::json!({"error":"Invalid arguments. Run ijctl --help."})
                );
            } else {
                eprintln!("{USAGE}");
            }
            return Ok(2);
        }
    };
    if request.arg.encode_utf16().count() > 2048 {
        return Err("Argument exceeds 2048 UTF-16 code units".into());
    }
    let auto_start = matches!(args[0].as_str(), "start" | "refs" | "refresh");
    let available = lifecycle::enter_runtime(auto_start)?;
    // Wait for an in-flight cold start, then exclude new launches through shutdown.
    let _stopping = (available && request.op == "stop")
        .then(lifecycle::launch_lock)
        .transpose()?;
    let conn = if available {
        lifecycle::connection(auto_start, !json)?
    } else {
        None
    };
    let Some(conn) = conn else {
        if json {
            println!("{{\"running\":false}}")
        } else {
            println!("stopped")
        }
        return Ok(0);
    };
    let reply = conn.call(&request)?;
    if request.op == "stop" && reply.error.is_none() {
        lifecycle::wait_stopped()?;
    }
    if json {
        #[derive(serde::Serialize)]
        struct Output<'a> {
            running: bool,
            #[serde(flatten)]
            reply: &'a wire::Reply,
        }
        let body = Output {
            running: request.op != "stop" || reply.error.is_some(),
            reply: &reply,
        };
        println!("{}", serde_json::to_string(&body)?);
    } else if let Some(error) = &reply.error {
        eprintln!("{error}")
    } else if request.op == "refs" {
        println!(
            "{}: {} production calls ({} raw)",
            reply.symbol.as_deref().unwrap_or(request.arg),
            reply.locations.len(),
            reply.raw
        );
        for loc in &reply.locations {
            println!("{loc}")
        }
    } else if request.op == "refresh" {
        println!("Notified snapshot watcher: {}", request.arg)
    } else if request.op == "stop" {
        println!("stopped pid={}", reply.pid)
    } else {
        println!(
            "{} snapshot: pid={} {} modules={} sources={} tests={}",
            reply.project, reply.pid, reply.transport, reply.modules, reply.sources, reply.tests
        )
    }
    Ok(u8::from(reply.error.is_some()))
}

fn main() -> ExitCode {
    let mut args: Vec<String> = env::args().skip(1).collect();
    let json = args.iter().any(|arg| arg == "--json");
    args.retain(|arg| arg != "--json");
    match run(&args, json) {
        Ok(code) => ExitCode::from(code),
        Err(e) => {
            if json {
                println!("{}", serde_json::json!({"error":e.to_string()}))
            } else {
                eprintln!("ijctl: {e}")
            }
            ExitCode::from(3)
        }
    }
}
