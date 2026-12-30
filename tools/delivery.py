"""Build native candidates and assemble a complete, verified set without publishing."""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import zipfile

from .client import Compiler, MAC_ARM, NAME, ROOT, TARGETS, VERSION

PACKAGE = f"{NAME}-{VERSION}"
OUT = ROOT / "out"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def executable(target):
    return NAME + ".exe" if target.endswith("-msvc") else NAME


def filename(target):
    check(target in TARGETS, "Unknown target")
    return f"{PACKAGE}-{target}" + (".zip" if target.endswith("-msvc") else ".tar.gz")


def check_binary(target, data):
    # Confirm the OS and CPU from the binary, not the archive name.
    arm = target.startswith("aarch64-")
    if target.endswith("-msvc"):
        pos = int.from_bytes(data[60:64], "little")
        ok = data.startswith(b"MZ") and data[pos:pos+4] == b"PE\0\0" and (
            int.from_bytes(data[pos+4:pos+6], "little") == (0xaa64 if arm else 0x8664))
    elif target.endswith("-musl"):
        ok = data.startswith(b"\x7fELF\x02\x01") and int.from_bytes(data[18:20], "little") == (183 if arm else 62)
    else:
        ok = data.startswith(b"\xcf\xfa\xed\xfe") and int.from_bytes(data[4:8], "little") == (0x100000c if arm else 0x1000007)
    check(ok, f"Binary format or architecture mismatch: {target}")
    if target == MAC_ARM:
        from .daemon import verify_embedded
        verify_embedded(data)
    for path in (ROOT, Path.home()):
        for prefix in {str(path), path.as_posix()}:
            check(prefix.encode() not in data, "Found a build machine path in executable")


def verify_archive(path, target):
    """Validate membership before reading. Never extract arbitrary paths in the fan-in job."""
    check(path.name == filename(target) and path.is_file() and not path.is_symlink(), "Wrong archive")
    prefix = f"{PACKAGE}-{target}/"
    exe = prefix + executable(target)
    seen = set()

    def accept(name, regular, size):
        check(name == exe and not seen and regular and 0 < size < 16 * 1024**2,
              f"Invalid archive member: {name}")
        seen.add(name)

    contents = {}
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            for entry in z.infolist():
                accept(entry.filename, stat.S_ISREG(entry.external_attr >> 16), entry.file_size)
                contents[entry.filename] = z.read(entry)
    else:
        with tarfile.open(path, "r:gz") as archive:
            for entry in archive:
                accept(entry.name, entry.isfile(), entry.size)
                check(entry.mode == 0o755, "Invalid tar permissions")
                contents[entry.name] = archive.extractfile(entry).read()
    check(seen == {exe}, "Incomplete archive")
    check_binary(target, contents[exe])
    return contents[exe]


def smoke_test(target, data, directory):
    with tempfile.TemporaryDirectory(dir=directory, prefix=f"{NAME} install ") as tmp:
        binary = Path(tmp) / executable(target)
        binary.write_bytes(data)
        binary.chmod(0o755)
        env = dict(os.environ, IJCTL_HOME=str(binary.parent / "state"), IJCTL_PROJECT=str(binary.parent / "sample"),
                   IJCTL_SERVER_HOME=str(binary.parent / "missing-engine"))
        project = Path(env["IJCTL_PROJECT"])
        project.mkdir()
        (project / "pom.xml").write_text("<project/>")

        def run(*args, code=0):
            result = subprocess.run([binary, *args], cwd=project, env=env, capture_output=True, timeout=10)
            check(result.returncode == code, f"Unexpected exit {result.returncode} for {NAME} {' '.join(args)}")
            return result.stdout

        check(run("--version").strip() == f"{NAME} {VERSION}".encode(), "Wrong packaged CLI version")
        help_text = run("--help")
        check(f"Usage: {NAME} ".encode() in help_text, "Wrong CLI name in help")
        for op in ("status", "stop"):
            check(json.loads(run("--json", op)) == {"running": False}, f"Unexpected initial {op}")
        state = Path(env["IJCTL_HOME"])
        runtime = binary.parent / ".work"
        check(not state.exists() and not runtime.exists(), "Offline commands initialized runtime state")
        error = json.loads(run("--json", "start", code=3))["error"]
        if target == MAC_ARM:
            check("IJCTL_SERVER_HOME" in error, "Packaged standalone did not diagnose a missing engine")
        else:
            check(b"Client build:" in help_text and "Missing private ijctl runtime" in error,
                  "Expected a thin client with no local runtime")
            check(not state.exists() and not runtime.exists(), "Client unexpectedly provisioned a runtime")


def package(target, binary, directory, *, smoke):
    path = directory / filename(target)
    directory.mkdir(parents=True, exist_ok=True)
    check(binary.resolve() == binary and binary.is_file(), "Expected regular executable")
    entries = {executable(target): binary.read_bytes()}
    prefix = f"{PACKAGE}-{target}/"
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        candidate = Path(tmp) / path.name
        if path.suffix == ".zip":
            with zipfile.ZipFile(candidate, "w") as z:
                for name, content in entries.items():
                    info = zipfile.ZipInfo(prefix + name)
                    info.create_system = 3
                    info.external_attr = (stat.S_IFREG | 0o644) << 16
                    z.writestr(info, content, compress_type=zipfile.ZIP_DEFLATED)
        else:
            with gzip.GzipFile(str(candidate), "wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tar:
                for name, content in entries.items():
                    info = tarfile.TarInfo(prefix + name)
                    info.mode = 0o755
                    info.size = len(content)
                    tar.addfile(info, io.BytesIO(content))
        data = verify_archive(candidate, target)
        check(data == entries[executable(target)], "Packaged binary changed")
        if smoke:
            smoke_test(target, data, directory)
        candidate.replace(path)
    return path


def copy_licenses(directory):
    # Ship the notices beside the single-file archives, not inside them.
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            staged = Path(tmp) / name
            shutil.copyfile(ROOT / name, staged)
            staged.replace(directory / name)


def native(target, *, target_dir=None):
    rust = Compiler()
    # The Linux runner itself is GNU; the release artifact is self-contained musl.
    check(rust.host.replace("-linux-gnu", "-linux-musl") == target, "Use a matching native runner")
    dest = target_dir or OUT / "target"
    from .daemon import JAR, verify
    daemon = JAR if target == MAC_ARM else None
    if daemon:
        verify(daemon.read_bytes())
    rust.cargo(target, dest, "test", "--all-targets", daemon=daemon)
    rust.cargo(target, dest, "build", daemon=daemon)
    binary = dest / target / "release" / executable(target)
    archive = package(target, binary, OUT / "candidate", smoke=True)
    copy_licenses(archive.parent)
    print(archive)
    return binary


def assemble(incoming, dest, commit):
    check(re.fullmatch("[0-9a-f]{40}", commit), "Missing source revision")
    archives = {target: incoming / f"candidate-{target}" / filename(target) for target in TARGETS}
    check({p for p in incoming.rglob("*") if not p.is_dir()} == set(archives.values()), "Expected exactly six archives")
    for target, archive in archives.items():
        verify_archive(archive, target)

    # Never silently incorporate files from a previous delivery.
    dest.mkdir(parents=True, exist_ok=False)
    sums = []
    for archive in archives.values():
        copy = dest / archive.name
        shutil.copyfile(archive, copy)
        sums.append(f"{hashlib.sha256(copy.read_bytes()).hexdigest()}  {copy.name}\n")
    (dest / "SHA256SUMS").write_bytes("".join(sorted(sums)).encode())
    (dest / "REVISION").write_bytes(f"{NAME} {VERSION}\n{commit}\n".encode())
    copy_licenses(dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preflight", "native", "assemble"])
    parser.add_argument("--target", choices=TARGETS)
    args = parser.parse_args()
    if args.action == "native":
        if not args.target:
            parser.error("--target required")
        native(args.target)
    elif args.action == "assemble":
        assemble(OUT / "incoming", OUT / "delivery", os.environ["GITHUB_SHA"])
    else:
        ref = os.environ["GITHUB_REF"]
        check(ref in ("refs/heads/main", f"refs/tags/v{VERSION}"), "Select main or the matching version tag")
        print(f"{NAME} {VERSION}: {ref}")


if __name__ == "__main__":
    main()
