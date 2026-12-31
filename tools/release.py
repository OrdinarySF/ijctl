"""Data contract shared by the credential-free packager and the publishers."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

from . import daemon, delivery, OUT, ROOT
from .delivery import MAC_ARM, NAME, VERSION, check

REPO = 'OrdinarySF/ijctl'
TAG = 'v' + VERSION
GITHUB = 'https://github.com/' + REPO
REGISTRY = 'https://registry.npmjs.org/'
NPM = '@wahr/ijctl'
TGZ = f'wahr-ijctl-{VERSION}.tgz'
ARCHIVE = delivery.filename(MAC_ARM)
NOTICES = ('LICENSE', 'THIRD_PARTY_NOTICES.md')
ASSETS = (ARCHIVE, TGZ, 'SHA256SUMS', *NOTICES)
URL = f'{GITHUB}/releases/download/{TAG}/'
SIGNED = OUT / 'signed' / NAME
BUNDLE = OUT / 'release-assets'


def version(value):
    check(re.fullmatch(r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}', value) and len(value) <= 256,
          'Expected a stable semantic version')
    parts = tuple(map(int, value.split('.')))
    check(max(parts) < 2**53, 'Version exceeds npm safe integer range')
    return parts


def output(**items):
    with open(os.environ['GITHUB_OUTPUT'], 'a') as f:
        for key, value in items.items():
            check(re.fullmatch('[a-zA-Z0-9.:-]+', value), 'Unsafe workflow output')
            print(f'{key}={value}', file=f)


def revision():
    sha = os.environ['GITHUB_SHA']
    check(re.fullmatch('[0-9a-f]{40}', sha) and os.environ['GITHUB_REF'] == 'refs/tags/' + TAG and
          os.environ['GITHUB_REPOSITORY'] == REPO and os.environ['GITHUB_EVENT_NAME'] == 'push' and
          subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip() == sha,
          'Wrong release checkout')
    return sha


def clean(data):
    check(not re.search(rb'/Users/|/home/runner/|/private/var/|/github/workspace|\.work/|file:/|[?&]X-Amz-|'
                        rb'-----BEGIN (?:[A-Z]+ )?PRIVATE KEY|npm_[a-zA-Z0-9]{28}', data, re.I),
          'Local path, temporary URL or credential in package')


def manifest(sha):
    check(re.fullmatch('[0-9a-f]{40}', sha), 'Invalid gitHead')
    pkg = json.loads((ROOT / 'npm/package.json').read_bytes())
    check(set(pkg) == {'name', 'version', 'private', 'description', 'license', 'homepage', 'repository', 'bugs',
                       'keywords', 'os', 'cpu', 'bin', 'files', 'publishConfig'} and pkg.pop('private') is True,
          'Unexpected npm field or publishable template')
    check(NAME == 'ijctl' and pkg['name'] == NPM and pkg['version'] == VERSION and pkg['license'] == 'Apache-2.0'
          and pkg['os'] == ['darwin'] and pkg['cpu'] == ['arm64'] and pkg['bin'] == {NAME: 'bin/ijctl'}
          and pkg['files'] == ['bin/ijctl', *NOTICES, 'README.md']
          and pkg['repository'] == {'type': 'git', 'url': f'git+{GITHUB}.git'}
          and pkg['publishConfig'] == {'access': 'public', 'registry': REGISTRY}, 'Unexpected npm metadata')
    return dict(pkg, gitHead=sha)


def readme():
    text = (ROOT / 'README.md').read_text()
    return re.sub(r'\]\((?!https://)([^)]+)\)', rf']({GITHUB}/blob/{TAG}/\1)', text).encode()


def notes():
    _, _, entries = (ROOT / 'CHANGELOG.md').read_text().partition('\n## ')
    text = entries.partition('\n## ')[0]
    header, _, changes = text.partition('\n')
    check(header.startswith(f'[{VERSION}]({GITHUB}/releases/tag/{TAG})') and changes.strip(),
          'Missing release entry at top of CHANGELOG.md')
    return (f'**macOS Apple silicon** · [English]({GITHUB}/tree/{TAG}#readme) · '
            f'[简体中文]({GITHUB}/blob/{TAG}/README.zh-CN.md)\n\n'
            'The archive and npm package contain the same Developer ID–signed, Apple-notarized CLI. '
            'Run `ijctl stop` in each active project before upgrading. Only import trusted projects. '
            'A licensed IntelliJ Server is required and is not bundled.\n\n'
            f'[Download]({URL}{ARCHIVE}) · [SHA256SUMS]({URL}SHA256SUMS) · '
            f'`npm install -g {NPM}@{VERSION}`\n\n{changes.strip()}\n\n'
            f'[安装与许可]({GITHUB}/blob/{TAG}/docs/INSTALL.md) · [Apache-2.0]({URL}LICENSE) · '
            f'[Third-party notices]({URL}THIRD_PARTY_NOTICES.md)')


def source(sha):
    version(VERSION)
    lock = (ROOT / 'cli/Cargo.lock').read_text()
    check(re.findall(r'^name = "ijctl"\nversion = "([^"]+)"', lock, re.M) == [VERSION], 'Cargo.lock mismatch')
    daemon.locked()
    for name in ('README.md', 'README.zh-CN.md', 'docs/INSTALL.md'):
        text = (ROOT / name).read_text()
        check(f'npm install -g {NPM}@{VERSION}\n' in text and f'{GITHUB}/releases/tag/{TAG})' in text,
              f'Update {name} for this version')
    clean(json.dumps(manifest(sha)).encode() + readme() + notes().encode())


def regular(path, limit=16 * 1024**2):
    check(path.resolve() == path and path.is_file() and 0 < path.stat().st_size <= limit, 'Unsafe release input')
    return path.read_bytes()


def matching(path, expected):
    data = regular(path)
    check(daemon.sha(data) == expected, 'Artifact digest mismatch')
    return data


def candidate(folder, sha, digest):
    check(regular(folder / 'REVISION') == f'{NAME} {VERSION}\n{sha}\n'.encode(), 'Wrong delivery revision')
    path = folder / ARCHIVE
    matching(path, digest)
    return delivery.verify_archive(path, MAC_ARM)


def package_files(binary, sha):
    files = {'bin/ijctl': binary, 'package.json': (json.dumps(manifest(sha), indent=2) + '\n').encode(),
             'README.md': readme(), **{k: regular(ROOT / k) for k in NOTICES}}
    for data in files.values():
        clean(data)
    return files


def check_tgz(data, files):
    seen = set()
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
        for entry in tar:
            name = entry.name.removeprefix('package/')
            check(entry.name == 'package/' + name and name in files and name not in seen and entry.isfile()
                  and entry.size == len(files[name]) and entry.mode == (0o755 if name == 'bin/ijctl' else 0o644)
                  and not (entry.uid or entry.gid or entry.uname or entry.gname or entry.pax_headers)
                  and tar.extractfile(entry).read() == files[name], 'Invalid npm archive member')
            seen.add(name)
    check(seen == set(files), 'Incomplete npm archive')


def checksums(folder):
    return ''.join(f'{daemon.sha(regular(folder / k))}  {k}\n' for k in (ARCHIVE, TGZ)).encode()


def validate(folder, sha, expected=None):
    check({p.name for p in folder.iterdir()} == set(ASSETS), 'Unexpected release files')
    check(regular(folder / 'SHA256SUMS') == checksums(folder), 'Invalid checksums')
    for name in NOTICES:
        check(regular(folder / name) == regular(ROOT / name), 'License mismatch')
    fingerprint = daemon.sha(b''.join(hashlib.sha256(regular(folder / name)).digest() for name in ASSETS))
    if expected is not None:
        check(fingerprint == expected, 'Release bundle changed')
    binary = delivery.verify_archive(folder / ARCHIVE, MAC_ARM)
    check_tgz(regular(folder / TGZ), package_files(binary, sha))
    return binary, fingerprint


def pack(binary, sha, folder):
    folder.mkdir(parents=True, exist_ok=False)
    delivery.package(MAC_ARM, binary, folder, smoke=False)
    delivery.copy_licenses(folder)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        for name, content in package_files(regular(binary), sha).items():
            path = Path(tmp) / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(content)
            path.chmod(0o755 if name == 'bin/ijctl' else 0o644)
        subprocess.run(['npm', 'pack', '--offline', '--ignore-scripts', '--pack-destination', folder],
                       cwd=tmp, check=True)
    (folder / 'SHA256SUMS').write_bytes(checksums(folder))
    result, digest = validate(folder, sha)
    check(result == binary.read_bytes(), 'Signing output changed')
    return digest


def bootstrap():
    # Only a data source for the exact already-published daemon. Never run the downloaded CLI.
    check(daemon.locked()['sha256'] == '7bcf83896eab6d4f381680f8f297a427272ed3413bcfdbe8ca1bc2b9977a6fa6',
          'New daemon: configure IJCTL_DAEMON_URL with the reviewed JAR')
    base = 'ijctl-0.0.2-aarch64-apple-darwin'
    data = subprocess.check_output(['curl', '-qfsSL', '--proto', '=https', '--proto-redir', '=https',
                                    '--max-filesize', '461473', '--max-time', '90',
                                    f'{GITHUB}/releases/download/v0.0.2/{base}.tar.gz'])
    check(daemon.sha(data) == '7d4cd44ae2fa4b10596b19f47e03841d49421b4132a25ce44cb29e575ee21b57',
          'Wrong bootstrap archive')
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
        jar = daemon.verify_embedded(tar.extractfile(base + '/ijctl').read())
    daemon.JAR.parent.mkdir(parents=True, exist_ok=True)
    with daemon.JAR.open('xb') as f:
        f.write(jar)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['bootstrap', 'pack', 'rehearse'])
    args = parser.parse_args()
    if args.action == 'bootstrap':
        bootstrap()
    elif args.action == 'pack':
        from .apple import verify
        sha = revision()
        data = matching(SIGNED, os.environ['SIGNED_SHA256'])
        SIGNED.chmod(0o755)
        verify(SIGNED, notarized=True)
        delivery.smoke_test(MAC_ARM, data, OUT)
        output(bundle=pack(SIGNED, sha, BUNDLE))
    else:
        # Offline only. No publication path consumes this temporary directory.
        sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
        source(sha)
        OUT.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            print('Unsigned rehearsal:', pack(OUT / 'release' / NAME, sha, Path(tmp) / 'rehearsal'))


if __name__ == '__main__':
    main()
