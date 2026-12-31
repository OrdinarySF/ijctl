"""macOS release jobs. Only the exact checked-in scripts run with Apple credentials."""
import argparse
import base64
import binascii
from contextlib import contextmanager
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import stat
import subprocess
import time
import uuid
import zipfile

from . import daemon, delivery, OUT
from .delivery import MAC_ARM, check
from .release import SIGNED, candidate, matching, output, regular, revision

SECURITY = '/usr/bin/security'
CODESIGN = '/usr/bin/codesign'


def tool(*args, timeout=120, required=True, stdin=b''):
    # Never print commands, raw credentials, service responses or exception arguments.
    env = {k: os.environ[k] for k in ('HOME', 'TMPDIR', 'DEVELOPER_DIR') if k in os.environ}
    env['PATH'] = '/usr/bin:/bin:/usr/sbin:/sbin'
    try:
        result = subprocess.run(args, env=env, capture_output=True, input=stdin, timeout=timeout)
    except (subprocess.SubprocessError, OSError, ValueError):
        raise RuntimeError('Apple subprocess failed or timed out') from None
    if required and result.returncode:
        raise RuntimeError(f'{Path(args[0]).name} failed (exit {result.returncode})')
    return result


def identity():
    team = os.environ['APPLE_TEAM_ID']
    cert = os.environ['APPLE_CERTIFICATE_SHA1']
    check(re.fullmatch('[A-Z0-9]{10}', team) and re.fullmatch('[0-9A-F]{40}', cert),
          'Configure the public Apple team and Developer ID certificate fingerprint')
    return team, cert


def verify(binary, *, notarized=False):
    team, cert = identity()
    delivery.check_binary(MAC_ARM, regular(binary))
    req = (f'identifier "ijctl.cli" and anchor apple generic and certificate leaf = H"{cert}" '
           f'and certificate leaf[subject.OU] = "{team}" '
           'and certificate leaf[field.1.2.840.113635.100.6.1.13] exists')
    tool(CODESIGN, '--verify', '--strict', '-R=' + req, binary)
    info = tool(CODESIGN, '-dvvv', binary).stderr.decode()
    cdhash = re.search(r'^CDHash=([a-f0-9]{40})$', info, re.M)
    check(cdhash and '(runtime)' in info and 'Timestamp=' in info and f'TeamIdentifier={team}\n' in info,
          'Expected Developer ID Application, hardened runtime and secure timestamp')
    if notarized:
        # Accepted can precede ticket propagation. Never resubmit to refresh a ticket.
        for delay in (0, 5, 15, 30, 60, 90, 120):
            time.sleep(delay)
            if not tool(CODESIGN, '--verify', '--strict', '--check-notarization',
                        '-R=' + req + ' and notarized', binary, required=False).returncode:
                break
        else:
            raise RuntimeError('Notarization ticket not available')
    return cdhash[1]


def check_config(action):
    identity()
    required = {
        'sign': ('APPLE_P12_BASE64', 'APPLE_P12_PASSWORD'),
        'notarize': ('APPLE_KEY_BASE64', 'APPLE_KEY_ID', 'APPLE_ISSUER_ID'),
    }
    missing = [key for key in required[action] if not os.environ.get(key)]
    if missing:
        raise SystemExit('Missing apple-release configuration: ' + ', '.join(missing))


def secret_file(path, key):
    try:
        data = base64.b64decode(os.environ.pop(key), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError(f'Invalid base64 for {key}') from None
    check(data, f'Missing {key}')
    with path.open('xb') as f:
        f.write(data)


@contextmanager
def private_dir():
    # Separate ephemeral hosted runners; a workflow always() step covers early cancellation.
    path = Path(os.environ['RUNNER_TEMP']) / 'ijctl-apple'
    path.mkdir(mode=0o700)
    try:
        yield path
    finally:
        shutil.rmtree(path)


def keychain_command(*tokens):
    # Feed one command over a pipe: no password in argv, shell, history or logs.
    # Only allow single tokens understood literally by security's interactive parser.
    check(all(re.fullmatch(r'[A-Za-z0-9_./:+,=@-]+', str(t)) for t in tokens), 'Unsafe keychain argument')
    command = ' '.join(map(str, tokens)) + '\n'
    check(len(command) < 1024, 'Keychain command too long')
    tool(SECURITY, '-i', stdin=command.encode())


def sign(folder, binary):
    _, cert = identity()
    p12 = folder / 'identity.p12'
    secret_file(p12, 'APPLE_P12_BASE64')
    password = os.environ.pop('APPLE_P12_PASSWORD')
    check(password, 'Missing Apple PKCS#12 password')
    keychain = folder / 'sign.keychain-db'
    unlock = secrets.token_hex(32)
    try:
        keychain_command('create-keychain', '-p', unlock, keychain)
        keychain_command('unlock-keychain', '-p', unlock, keychain)
        keychain_command('import', p12, '-k', keychain, '-P', password, '-T', CODESIGN)
        p12.unlink()
        keychain_command('set-key-partition-list', '-S', 'apple-tool:,apple:,codesign:', '-s', '-k', unlock, keychain)
        identities = tool(SECURITY, 'find-identity', '-v', '-p', 'codesigning', keychain).stdout.decode()
        check(re.findall(r'\b[0-9A-F]{40}\b', identities) == [cert], 'Expected only the pinned identity')
        tool(CODESIGN, '--force', '--sign', cert, '--keychain', keychain, '--identifier', 'ijctl.cli',
             '--options', 'runtime', '--timestamp', '--strict', binary)
    finally:
        if keychain.exists():
            tool(SECURITY, 'delete-keychain', keychain)
    verify(binary)


def archive(folder, binary):
    data = regular(binary)
    path = folder / f'ijctl-{daemon.sha(data)}.zip'
    entry = zipfile.ZipInfo('ijctl')
    entry.create_system = 3
    entry.external_attr = (stat.S_IFREG | 0o755) << 16
    with zipfile.ZipFile(path, 'x') as z:
        z.writestr(entry, data)
    return path


def accepted(call, path, cdhash):
    # A failed-job retry reuses the signed artifact and its content-addressed submission.
    previous = [r for r in call('history')['history'] if r['name'] == path.name]
    check(len(previous) <= 1, 'Ambiguous notarization history')
    if previous:
        record = previous[0]
    else:
        record = call('submit', path, '--no-wait')
    job = str(uuid.UUID(record['id']))
    print('Notarization ID:', job, flush=True)
    if not previous or record['status'] == 'In Progress':
        record = call('wait', job, '--timeout', '20m')
    check(record['id'].lower() == job and record['status'] == 'Accepted', 'Apple did not accept the submission')
    log = call('log', job)
    check(log['jobId'].lower() == job and log['status'] == 'Accepted' and log['archiveFilename'] == path.name
          and log['sha256'].lower() == daemon.sha(regular(path)) and any(
              row['arch'] == 'arm64' and row['cdhash'].lower() == cdhash for row in log['ticketContents']),
          'Apple ticket does not match the signed CLI')


def notarize(folder, binary):
    cdhash = verify(binary)
    key_id = os.environ.pop('APPLE_KEY_ID')
    issuer = os.environ.pop('APPLE_ISSUER_ID')
    check(re.fullmatch('[0-9A-Z]{10}', key_id) and str(uuid.UUID(issuer)) == issuer.lower(), 'Invalid team API key IDs')
    key = folder / 'notary.p8'
    secret_file(key, 'APPLE_KEY_BASE64')
    notary = tool('/usr/bin/xcrun', '--find', 'notarytool').stdout.decode().strip()
    tool(CODESIGN, '--verify', '--strict', '-R=identifier "com.apple.gke.notary.tool" and anchor apple', notary)

    def call(*args):
        result = tool(notary, *args, '--key', key, '--key-id', key_id, '--issuer', issuer,
                      '--no-progress', '--output-format', 'json', timeout=1300)
        return json.loads(result.stdout)

    accepted(call, archive(folder, binary), cdhash)
    key.unlink()
    verify(binary, notarized=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['sign', 'notarize'])
    action = parser.parse_args().action
    os.umask(0o077)
    check(platform.system() == 'Darwin' and platform.machine() == 'arm64', 'Expected Apple silicon')
    sha = revision()
    check_config(action)
    if action == 'sign':
        data = candidate(OUT / 'delivery', sha, os.environ['ARCHIVE_SHA256'])
        SIGNED.parent.mkdir(parents=True, exist_ok=False)
        SIGNED.write_bytes(data)
        SIGNED.chmod(0o755)
        with private_dir() as folder:
            sign(folder, SIGNED)
        output(signed=daemon.sha(regular(SIGNED)))
    else:
        expected = os.environ['SIGNED_SHA256']
        matching(SIGNED, expected)
        SIGNED.chmod(0o755)
        with private_dir() as folder:
            notarize(folder, SIGNED)
        matching(SIGNED, expected)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        # Even malformed secret inputs and tool diagnostics must not leak into CI logs.
        raise SystemExit(f'Apple release step failed ({type(exc).__name__}); check configuration and submission status') from None
