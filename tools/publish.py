"""Tag-only release state machine. Build, verify, GitHub write and npm OIDC are separate jobs."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from . import ROOT, daemon
from .delivery import check, smoke_test, MAC_ARM
from .release import (ASSETS, BUNDLE, NAME, NPM, REGISTRY, REPO, TAG, TGZ, URL, VERSION,
                      clean, manifest, matching, notes, output, readme, regular, revision, source, validate, version)

API = f'repos/{REPO}'
PACKAGE = REGISTRY + '@wahr%2fijctl'
TARBALL = REGISTRY + f'{NPM}/-/ijctl-{VERSION}.tgz'


def get(url, *, pending=False):
    args = ['curl', '-qsS', '--proto', '=https', '--max-time', '60', '--max-filesize', str(16 * 1024**2),
            '--header', 'Cache-Control: no-cache', '--write-out', '%{http_code}']
    if url.startswith(URL):
        args.extend(['--location', '--proto-redir', '=https', '--max-redirs', '4'])
    result = subprocess.check_output([*args, url])
    if pending and result[-3:] == b'404':
        return None
    check(result[-3:] == b'200', 'Failed to read public release')
    return result[:-3]


def github(path, method='GET', **fields):
    args = ['gh', 'api', '--hostname', 'github.com', API + path, '--method', method]
    if fields:
        args += ['--input', '-']
    return json.loads(subprocess.check_output(args, input=json.dumps(fields).encode() if fields else None))


def check_ref(sha):
    ref = github('/git/ref/tags/' + TAG)['object']
    if ref['type'] == 'tag':
        ref = github('/git/tags/' + ref['sha'])['object']
    check(ref['type'] == 'commit' and ref['sha'] == sha, 'Release tag changed')
    comparison = github(f'/compare/{sha}...main')
    check(comparison['status'] in ('ahead', 'identical') and comparison['merge_base_commit']['sha'] == sha,
          'Not a mainline commit')


def check_tests(sha):
    runs = github('/actions/workflows/test.yml/runs?branch=main&event=push&per_page=1&head_sha=' + sha)
    run, = runs['workflow_runs']
    check(run['path'] == '.github/workflows/test.yml' and run['head_branch'] == 'main' and run['event'] == 'push'
          and run['head_sha'] == sha and run['status'] == 'completed' and run['conclusion'] == 'success',
          'The exact main push must pass ijctl tests before release')


def assets(folder):
    return {k: 'sha256:' + daemon.sha(regular(folder / k)) for k in ASSETS}


def find_release(sha):
    pages = json.loads(subprocess.check_output(['gh', 'api', '--hostname', 'github.com', '--paginate', '--slurp',
                                                API + '/releases?per_page=100']))
    matches = [r for page in pages for r in page if r['tag_name'] == TAG]
    check(len(matches) <= 1, 'Ambiguous release')
    if not matches:
        return None
    r = matches[0]
    check(r['target_commitish'] == sha and r['name'] == 'ijctl ' + TAG and not r['prerelease']
          and r['body'].replace('\r\n', '\n').strip() == notes(), 'Conflicting release metadata')
    return r


def check_assets(r, expected, *, partial=False):
    actual = {a['name']: a['digest'] for a in r['assets']}
    check(len(actual) == len(r['assets']) and all(a['state'] == 'uploaded' for a in r['assets']) and
          actual.items() <= expected.items() and (partial or actual == expected), 'Conflicting release assets')
    return [name for name in expected if name not in actual]


def registry():
    data = json.loads(get(PACKAGE + '?write=true'))
    check(data['name'] == NPM, 'Wrong registry package')
    current = version(VERSION)
    latest = data['dist-tags']['latest']
    versions = data['versions']
    check(version(latest) <= current and latest in versions and
          all(version(v) <= current for v in versions if re.fullmatch(r'[0-9.]+', v)), 'Refusing npm downgrade')
    return versions.get(VERSION)


def plan(sha):
    check(version(VERSION) > (0, 0, 2), 'Do not modify pre-CI releases')
    check_tests(sha)
    release = find_release(sha)
    latest = github('/releases/latest')['tag_name']
    check(latest.startswith('v') and version(latest[1:]) <= version(VERSION), 'Refusing GitHub downgrade')
    resume = release is not None and not release['draft']
    check(registry() is None or resume, 'npm version already exists without the corresponding GitHub release')
    output(mode='resume' if resume else 'new')


def publish_github(sha, expected):
    validate(BUNDLE, sha, expected)
    release = find_release(sha)
    if release is None:
        release = github('/releases', 'POST', tag_name=TAG, target_commitish=sha, name='ijctl ' + TAG,
                         body=notes(), draft=True, prerelease=False)
    files = assets(BUNDLE)
    missing = check_assets(release, files, partial=release['draft'])
    if not release['draft']:
        return
    if missing:
        subprocess.run(['gh', 'release', 'upload', TAG, '--repo', REPO, *(BUNDLE / k for k in missing)], check=True)
    ready = find_release(sha)
    check(ready['id'] == release['id'] and ready['draft'], 'Draft changed')
    check_assets(ready, files)
    check_ref(sha)
    check(version(github('/releases/latest')['tag_name'].removeprefix('v')) < version(VERSION), 'Not a new release')
    published = github(f"/releases/{ready['id']}", 'PATCH', draft=False, make_latest='true')
    check(not published['draft'], 'GitHub did not publish the release')
    check_assets(published, files)


def integrity(data):
    return 'sha512-' + base64.b64encode(hashlib.sha512(data).digest()).decode()


def check_npm(meta, tgz, sha):
    clean(json.dumps(meta).encode())
    pkg = manifest(sha)
    check(all(meta.get(k) == pkg[k] for k in ('name', 'version', 'gitHead', 'os', 'cpu', 'bin', 'license', 'repository'))
          and not set(meta).intersection({'scripts', 'dependencies', 'optionalDependencies', 'peerDependencies', '_where'}) and
          all(meta.get(k, URL + TGZ) == URL + TGZ for k in ('_from', '_resolved')) and
          meta['dist']['tarball'] == TARBALL and meta['dist']['shasum'] == hashlib.sha1(tgz).hexdigest() and
          meta['dist']['integrity'] == integrity(tgz),
          'Conflicting npm version, source or integrity')


def dry_run(tgz):
    args = ['npm', 'publish', './' + TGZ, '--offline', '--ignore-scripts', '--access=public', '--tag=latest',
            '--registry=' + REGISTRY, '--json', '--dry-run']
    report = json.loads(subprocess.check_output(args, cwd=BUNDLE))[NPM]
    check(report['name'] == NPM and report['version'] == VERSION and report['integrity'] == integrity(tgz)
          and report['entryCount'] == 5 and not report['bundled'], 'npm resolved an unexpected archive')


def verify_public(sha, expected):
    from .apple import verify
    release = find_release(sha)
    check(release and not release['draft'] and release['id'] == github('/releases/latest')['id'],
          'Expected the public GitHub latest release')
    os.environ.pop('GH_TOKEN', None)
    BUNDLE.mkdir(parents=True, exist_ok=False)
    for name in ASSETS:
        (BUNDLE / name).write_bytes(get(URL + name))
    check_assets(release, assets(BUNDLE))
    binary, fingerprint = validate(BUNDLE, sha, expected)
    with tempfile.TemporaryDirectory() as tmp:
        cli = Path(tmp).resolve() / NAME
        cli.write_bytes(binary)
        cli.chmod(0o755)
        verify(cli, notarized=True)
        smoke_test(MAC_ARM, binary, cli.parent)
    tgz = regular(BUNDLE / TGZ)
    existing = registry()
    if existing is not None:
        check_npm(existing, tgz, sha)
    else:
        dry_run(tgz)
        validate(BUNDLE, sha, fingerprint)
    output(bundle=fingerprint, integrity=daemon.sha(tgz), publish='yes' if existing is None else 'no')


def publish_npm(sha, digest):
    check(os.environ.get('ACTIONS_ID_TOKEN_REQUEST_URL') and os.environ.get('ACTIONS_ID_TOKEN_REQUEST_TOKEN')
          and not any(os.environ.get(k) for k in ('NPM_TOKEN', 'NODE_AUTH_TOKEN', 'NPM_ID_TOKEN')),
          'Expected GitHub OIDC only')
    path = BUNDLE / TGZ
    stat = path.lstat()
    tgz = matching(path, digest)
    validate(BUNDLE, sha, os.environ['BUNDLE_SHA256'])
    existing = registry()
    if existing is not None:
        check_npm(existing, tgz, sha)
        print('Identical version already published; verifying without another publish')
        return
    # validate() already matched package.json and README byte-for-byte to this checkout.
    # Preserve a public source URL in registry metadata without using it as a fetch spec.
    meta = dict(manifest(sha), readme=readme().decode(), readmeFilename='README.md',
                _from=URL + TGZ, _resolved=URL + TGZ, _integrity=integrity(tgz))
    clean(json.dumps(meta).encode())
    request = dict(manifest=meta, sha256=digest, identity=[str(stat.st_dev), str(stat.st_ino), str(stat.st_ctime_ns)])
    subprocess.run(['node', ROOT / 'tools/npm.cjs', Path(shutil.which('npm')).resolve()],
                   input=json.dumps(request).encode(), cwd=BUNDLE, check=True)


def installed(sha, digest):
    # The public packument may precede the tarball by several minutes. No publish retries here.
    for retry in range(31):
        if retry:
            time.sleep(20)
        root = json.loads(get(PACKAGE))
        if VERSION not in root['versions'] or root['dist-tags']['latest'] != VERSION:
            continue
        tgz = get(TARBALL, pending=True)
        if tgz is not None:
            break
    else:
        raise RuntimeError('Registry propagation incomplete; retry verification only')
    check(daemon.sha(tgz) == digest and root['readme'].strip() == readme().decode().strip(), 'npm content mismatch')
    check_npm(root['versions'][VERSION], tgz, sha)
    from .apple import verify
    with tempfile.TemporaryDirectory() as tmp:
        prefix = Path(tmp).resolve()
        subprocess.run(['npm', 'install', '--global', '--prefix', prefix, '--cache', prefix / 'cache',
                        '--ignore-scripts', '--registry=' + REGISTRY, NPM], cwd=prefix, check=True)
        binary = prefix / 'lib/node_modules/@wahr/ijctl/bin/ijctl'
        check((prefix / 'bin/ijctl').resolve() == binary, 'Wrong npm link')
        from .release import check_tgz, package_files
        data = regular(binary)
        check_tgz(tgz, package_files(data, sha))
        verify(binary, notarized=True)
        smoke_test(MAC_ARM, data, prefix)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['plan', 'github', 'verify', 'npm', 'installed'])
    action = parser.parse_args().action
    sha = revision()
    source(sha)
    if action in ('plan', 'github', 'verify', 'npm'):
        check_ref(sha)
        # Only gh API operations need this token. Do not pass it through to npm.
        if action == 'npm':
            os.environ.pop('GH_TOKEN', None)
    if action == 'plan':
        plan(sha)
    elif action == 'github':
        publish_github(sha, os.environ['BUNDLE_SHA256'])
    elif action == 'verify':
        verify_public(sha, None if os.environ['MODE'] == 'resume' else os.environ['BUNDLE_SHA256'])
    elif action == 'npm':
        publish_npm(sha, os.environ['TGZ_SHA256'])
    else:
        installed(sha, os.environ['TGZ_SHA256'])


if __name__ == '__main__':
    main()
