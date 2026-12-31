"""Package only our compiled classes. No IntelliJ or Kotlin runtime is redistributed."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import urllib.parse
import urllib.request
import zipfile

from . import OUT, ROOT

LOCK = ROOT / 'tools/daemon.lock'
JAR = OUT / 'daemon/ijctl-daemon.jar'
ENGINE = 'ILS-271.4960.0'
MARKER = 'META-INF/ijctl-engine'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def source_id():
    digest = hashlib.sha256()
    for p in sorted((ROOT / 'daemon').glob('*.kt')):
        digest.update(p.name.encode() + b'\0' + p.read_bytes().replace(b'\r\n', b'\n') + b'\0')
    return digest.hexdigest()


def bundle(classes):
    # The compiler's output directory is newly created for this invocation. No fat JAR.
    files = {MARKER: ENGINE.encode()}
    for path in sorted(classes.glob('*.class')):
        if not re.fullmatch(r'[\w$]+\.class', path.name) or path.is_symlink():
            raise ValueError('Unexpected daemon compiler output')
        files[path.name] = path.read_bytes()
    if not {'SnapshotKt.class', 'ServerKt.class', 'IndexKt.class', 'Analysis.class'} <= files.keys():
        raise ValueError('Incomplete Kotlin build')
    JAR.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=JAR.parent) as tmp:
        path = Path(tmp) / JAR.name
        with zipfile.ZipFile(path, 'w') as z:
            for name, data in files.items():
                if b'/Users/' in data or str(ROOT).encode() in data:
                    raise ValueError('Local path leaked into daemon')
                z.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        data = path.read_bytes()
        manifest = dict(engine=ENGINE, sources=source_id(), sha256=sha(data), size=len(data))
        candidate = path.with_suffix('.lock')
        candidate.write_text(json.dumps(manifest, indent=2) + '\n')
        # Cargo tracks the mtime of the include_bytes! input. Don't dirty it on identical output.
        for source, dest in ((path, JAR), (candidate, JAR.with_suffix('.lock'))):
            if (dest.is_symlink() or not dest.is_file() or source.stat().st_size != dest.stat().st_size
                    or source.read_bytes() != dest.read_bytes()):
                source.replace(dest)
    print('Built', JAR, 'sha256:', manifest['sha256'])


def locked():
    meta = json.loads(LOCK.read_bytes())
    if meta['engine'] != ENGINE or meta['sources'] != source_id() or not 0 < meta['size'] < 2**20:
        raise ValueError('Rebuild the daemon for these sources and review tools/daemon.lock')
    return meta


def verify(data):
    meta = locked()
    if len(data) != meta['size'] or sha(data) != meta['sha256']:
        raise ValueError('Daemon does not match tools/daemon.lock')


def verify_embedded(binary):
    # The ZIP local header of the first, deterministic entry is part of include_bytes!.
    offset = binary.find(MARKER.encode()) - 30
    if offset < 0:
        raise ValueError('Missing embedded daemon')
    data = binary[offset:offset + locked()['size']]
    verify(data)
    return data


def fetch():
    """CI fetches a maintainer-produced, pinned JAR, never the commercial engine."""
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            raise ValueError('Daemon downloads must not redirect')

    meta = locked()
    url = os.environ.get('IJCTL_DAEMON_URL', '')
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('Configure IJCTL_DAEMON_URL with a direct HTTPS URL to the reviewed daemon JAR')
    with urllib.request.build_opener(NoRedirect).open(url, timeout=60) as response:
        data = response.read(meta['size'] + 1)
    verify(data)
    JAR.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with JAR.open('xb') as f:
        f.write(data)


if __name__ == '__main__':
    fetch()
