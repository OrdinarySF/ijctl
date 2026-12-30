"""Exercise the native CLI suites without a JVM, credentials or release artifacts."""
import argparse
import os
from pathlib import Path
import tempfile

from tools.client import Compiler, MAC_ARM, ROOT, TARGETS
from tools.delivery import executable, package, smoke_test


def main():
    rust = Compiler()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default=rust.host, help="native Rust target (default: host)")
    target = parser.parse_args().target
    # Linux runners use a GNU host compiler for the self-contained musl target.
    if target not in (rust.host, rust.host.replace("-linux-gnu", "-linux-musl")):
        parser.error(f"Expected a native runner for {target}, got {rust.host}")

    parent = ROOT / ".work"
    parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, prefix="ci-") as tmp:
        work = Path(tmp)
        # Keep local project paths and setup preferences out of the test subprocesses.
        for key in list(os.environ):
            if key.startswith("IJCTL_"):
                del os.environ[key]
        os.environ.update(CI="true", IJCTL_LOGIN="off", IJCTL_FETCH_ENGINE="0", IJCTL_FETCH_IMPORTER="0",
                          IJCTL_SERVER_HOME=str(work / "missing"))

        def suite(daemon=None):
            print(f"Testing {target}: {'standalone launcher' if daemon else 'thin client'}", flush=True)
            rust.cargo(target, work, "clippy", "--all-targets", "--", "-D", "warnings", daemon=daemon)
            rust.cargo(target, work, "test", "--all-targets", daemon=daemon)

        suite()
        if target == MAC_ARM:
            # include_bytes! needs a file. This marker never enters a packaging directory.
            marker = work / "test-only.txt"
            marker.write_bytes(b"ijctl CI placeholder - not a daemon")
            suite(marker)

        # Smoke-test the same variant that would ship on this platform.
        binary = work / target / "release" / executable(target)
        if target in TARGETS and target != MAC_ARM:
            # Test the actual tar.gz/ZIP path, but leave no publishable CI artifacts.
            archive = package(target, binary, work, smoke=True)
            print(f"PASS: clean install from {archive.name}")
        else:
            # No release archive for the placeholder launcher or local GNU builds.
            smoke_test(target, binary.read_bytes(), work)
            print(f"PASS: isolated CLI smoke test ({target})")


if __name__ == "__main__":
    main()
