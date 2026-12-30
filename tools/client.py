"""Rust build shared by the local cross-check and native CI jobs (including Windows)."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from . import OUT, ROOT, WORK

MANIFEST = (ROOT / "cli/Cargo.toml").read_text()
NAME, = re.findall(r'^name = "([a-z][a-z0-9_-]*)"$', MANIFEST, re.M)
VERSION, = re.findall(r'^version = "([0-9]+\.[0-9]+\.[0-9]+)"$', MANIFEST, re.M)
STANDALONE_RELEASE = OUT / "release" / NAME
MAC_ARM = "aarch64-apple-darwin"
TARGETS = (MAC_ARM, "x86_64-apple-darwin",
           "aarch64-unknown-linux-musl", "x86_64-unknown-linux-musl",
           "x86_64-pc-windows-msvc", "aarch64-pc-windows-msvc")


def executable(target):
    return NAME + ".exe" if "-windows-" in target else NAME


def output(*cmd):
    return subprocess.check_output(cmd, text=True).strip()


class Compiler:
    def __init__(self):
        version = output("rustc", "-vV").splitlines()
        info = dict(line.split(": ", 1) for line in version if ": " in line)
        self.version = version[0]
        self.host = info["host"]
        self.release = info["release"]
        self.root = Path(output("rustc", "--print", "sysroot"))
        self.rustlib = self.root / "lib/rustlib"
        self.lld = self.rustlib / self.host / "bin/rust-lld"

    def cargo(self, target, target_dir, command, *args, sysroot=None, daemon=None, release=True):
        # Do not embed local source paths (including those of std and registry crates)
        # in panic locations. Cargo applies these flags to the target, not host build scripts.
        cargo_home = Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo"))
        flags = [f"--remap-path-prefix={path}={alias}" for path, alias in (
            (Path.home(), "/home/build"), (ROOT, f"/{NAME}"), (cargo_home, "/cargo"), (self.root, "/rust")
        )]
        if sysroot:
            flags.append(f"--sysroot={sysroot}")
        if target.endswith("-musl") and self.lld.is_file():
            flags += [f"-Clinker={self.lld}", "-Clink-self-contained=yes"]
        env = dict(os.environ, CARGO_TARGET_DIR=str(target_dir), CARGO_ENCODED_RUSTFLAGS="\x1f".join(flags))
        features = []
        if daemon:
            if target != MAC_ARM:
                raise ValueError("Embedded daemon requires macOS ARM64")
            env["IJCTL_DAEMON_JAR"] = str(daemon.resolve(strict=True))
            features = ["--features", "standalone"]
        profile = ["--release"] if release else []
        # Caller arguments may include Clippy's "--"; keep Cargo options before them.
        subprocess.run(["cargo", command, *features, "--locked", "--offline", *profile,
                        "--manifest-path", ROOT / "cli/Cargo.toml", "--target", target, *args],
                       check=True, cwd=ROOT, env=env)


def publish(binary, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        copy = shutil.copy2(binary, tmp)
        os.replace(copy, destination)
    print("Built", destination)


def build_client(*, release):
    """Keep thin clients separate from standalone builds, even on Apple silicon."""
    rust = Compiler()
    WORK.mkdir(mode=0o700, exist_ok=True)
    target = WORK / "target"
    profile = "release" if release else "debug"
    if release:
        rust.cargo(rust.host, target, "test", "--all-targets")
    rust.cargo(rust.host, target, "build", release=release)
    name = executable(rust.host)
    publish(target / rust.host / profile / name, OUT / "client" / profile / name)


if __name__ == "__main__":
    build_client(release=False)
