"""Project-local cross sysroots. Trust only the installed rustup compiler's manifest."""
from pathlib import Path
import re
import subprocess
import tempfile

from .local import WORK, private_dir, require, sha


def component(manifest, target, release):
    # Python 3.9 on macOS has no tomllib. Only read two literal fields of this exact table.
    section = f"[pkg.rust-std.target.{target}]"
    parts = manifest.split(section)
    require(len(parts) == 2, f"No unique rust-std entry for {target}")
    table = parts[1].split("\n[", 1)[0]
    fields = dict(re.findall(r'^(xz_url|xz_hash) = "([^"]+)"$', table, re.M))
    url, digest = fields.get("xz_url", ""), fields.get("xz_hash", "")
    archive = f"rust-std-{release}-{target}.tar.xz"
    require(re.fullmatch(r"https://static\.rust-lang\.org/dist/\d{4}-\d{2}-\d{2}/" + re.escape(archive), url)
            and re.fullmatch(r"[a-f0-9]{64}", digest), f"Invalid rust-std source for {target}")
    return url, digest


def installed(rustlib, target):
    return any((rustlib / target / "lib").glob("libstd-*.rlib"))


def sysroot(rustlib, target, release, fetch):
    """Use an existing installation or a separate sysroot for precisely this rustc."""
    if installed(rustlib, target):
        return None, {"source": "toolchain"}
    manifest = rustlib / "multirust-channel-manifest.toml"
    if not manifest.is_file() and not fetch:
        return None, {"level": "skipped: no local rust-std"}
    require(manifest.is_file(), "Fetching rust-std requires a rustup toolchain manifest")
    url, digest = component(manifest.read_text(), target, release)
    cache = WORK / "rust-std"
    private_dir(cache)
    cache /= release
    private_dir(cache)
    archive = cache / url.rsplit("/", 1)[1]
    prefix = archive.name.removesuffix(".tar.xz")
    root = cache / target
    if not archive.exists() and not fetch:
        return None, {"level": "skipped: no local rust-std"}

    with tempfile.TemporaryDirectory(dir=cache) as temp:
        if not archive.exists():
            print(f"Fetching {archive.name}", flush=True)
            partial = Path(temp) / archive.name
            # -q ignores curlrc. No redirects, no installers, no changes to rustup.
            subprocess.run(["curl", "-q", "--proto", "=https", "--fail", "--silent", "--show-error",
                            "--retry", "2", "--connect-timeout", "12", "--max-time", "180",
                            "--output", partial, url], check=True)
            require(sha(partial) == digest, f"SHA-256 mismatch: {archive.name}")
            partial.rename(archive)
        else:
            require(archive.resolve() == archive and sha(archive) == digest,
                    f"Invalid local archive: {archive.name}")

        if not root.exists():
            stage = Path(temp) / "sysroot"
            stage.mkdir()
            subtree = f"{prefix}/rust-std-{target}/lib/rustlib/{target}"
            subprocess.run(["tar", "-xf", archive, "-C", stage, "--strip-components=2", subtree],
                           check=True)
            require(installed(stage / "lib/rustlib", target), f"Missing libstd: {target}")
            (stage / "archive.sha256").write_text(digest + "\n")
            stage.rename(root)
    require(root.resolve() == root and installed(root / "lib/rustlib", target)
            and (root / "archive.sha256").read_text().strip() == digest,
            f"Invalid cached sysroot: {root}")
    return root, {"source": "project", "url": url, "rustStdSha256": digest}
