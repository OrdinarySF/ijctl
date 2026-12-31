"""Offline release policy tests. No signing identity, network or real release side effects."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

from tools import apple, daemon, publish, release
from test.test_delivery import header

SHA = '1' * 40
JOB = '12345678-1234-1234-1234-123456789abc'


class Policy(unittest.TestCase):
    def test_release_version(self):
        release.source(SHA)
        self.assertEqual(release.version('10.23.0'), (10, 23, 0))
        for v in ('v1.2.3', '01.2.3', '1.02.3', '1.2.03', '1.2', '1.2.3-rc.1', '1.2.3+build',
                  '１.2.3', '1.2.3\n', '1.2.3/a', '1.2.9007199254740992'):
            with self.subTest(version=v), self.assertRaises(ValueError):
                release.version(v)
        with patch.object(publish, 'VERSION', '0.0.2'), self.assertRaisesRegex(ValueError, 'pre-CI'):
            publish.plan(SHA)

    def test_source_mismatch(self):
        with patch.object(release, 'VERSION', '3.2.1'):
            with self.assertRaisesRegex(ValueError, 'npm metadata'):
                release.manifest(SHA)
            with self.assertRaisesRegex(ValueError, 'Cargo.lock'):
                release.source(SHA)
        template = json.loads((release.ROOT / 'npm/package.json').read_bytes())
        for change in ({'scripts': {}}, {'dependencies': {}}, {'private': False}, {'name': 'ijctl'},
                       {'publishConfig': {'registry': 'http://local.invalid'}}):
            with self.subTest(change=change), patch.object(release.json, 'loads', return_value={**template, **change}):
                with self.assertRaises(ValueError):
                    release.manifest(SHA)

    @patch('tools.release.subprocess.check_output', return_value=SHA)
    def test_only_exact_push_checkout(self, git):
        with patch.dict(os.environ, GITHUB_EVENT_NAME='push', GITHUB_SHA=SHA, GITHUB_REPOSITORY=release.REPO,
                        GITHUB_REF='refs/tags/' + release.TAG):
            self.assertEqual(release.revision(), SHA)
            for change in ({'GITHUB_REF': 'refs/heads/main'}, {'GITHUB_REF': 'refs/tags/v01.0.1'},
                           {'GITHUB_REPOSITORY': 'other/ijctl'}, {'GITHUB_EVENT_NAME': 'pull_request'},
                           {'GITHUB_SHA': '2' * 40}):
                with patch.dict(os.environ, change), self.assertRaises(ValueError):
                    release.revision()

    @patch('tools.publish.github')
    def test_tag_peeling_ancestry_and_main_ci(self, gh):
        tag = {'object': {'type': 'tag', 'sha': 'a' * 40}}
        commit = {'object': {'type': 'commit', 'sha': SHA}}
        comparison = {'status': 'ahead', 'merge_base_commit': {'sha': SHA}}
        gh.side_effect = [tag, commit, comparison]
        publish.check_ref(SHA)
        for invalid in ([tag, tag], [commit, dict(comparison, status='diverged')],
                        [commit, dict(comparison, merge_base_commit={'sha': '2' * 40})],
                        [{'object': {'type': 'commit', 'sha': '3' * 40}}]):
            gh.side_effect = invalid
            with self.assertRaises(ValueError):
                publish.check_ref(SHA)
        run = dict(event='push', head_branch='main', head_sha=SHA, path='.github/workflows/test.yml',
                   status='completed', conclusion='success')
        gh.side_effect = None
        gh.return_value = {'workflow_runs': [run]}
        publish.check_tests(SHA)
        for change in ({'head_branch': 'fork'}, {'event': 'pull_request'}, {'head_sha': '4' * 40},
                       {'path': 'other.yml'}, {'status': 'in_progress'}, {'conclusion': 'cancelled'}):
            gh.return_value = {'workflow_runs': [{**run, **change}]}
            with self.assertRaises(ValueError):
                publish.check_tests(SHA)

    def test_workflow_permissions_and_inputs(self):
        workflows = release.ROOT / '.github/workflows'
        text = (workflows / 'release.yml').read_text()
        self.assertNotRegex(text, r'pull_request|workflow_dispatch|secrets: inherit|actions/cache|NPM_TOKEN|NODE_AUTH_TOKEN')
        self.assertIn("tags: ['v*.*.*']", text)
        self.assertIn('uses: ./.github/workflows/cli.yml', text)
        self.assertIn('uses: ./.github/workflows/test.yml', (workflows / 'cli.yml').read_text())
        self.assertIn('cancel-in-progress: false', text)
        jobs = dict(re.findall(r'^  (\w+):\n(.*?)(?=^  \w+:\n|\Z)', text.split('\njobs:\n')[1], re.M | re.S))
        self.assertEqual([k for k, v in jobs.items() if 'id-token: write' in v], ['npm'])
        self.assertEqual([k for k, v in jobs.items() if 'contents: write' in v], ['github'])
        self.assertIn('environment: npm-release', jobs['npm'])
        self.assertIn('artifact-ids: ${{ needs.verify.outputs.artifact_id }}', jobs['npm'])
        self.assertIn('BUNDLE_SHA256: ${{ needs.verify.outputs.bundle }}', jobs['npm'])
        self.assertIn('path: out/release-assets/', jobs['verify'])
        self.assertEqual([k for k, v in jobs.items() if 'secrets.' in v], ['sign', 'notarize'])
        for job in ('sign', 'notarize'):
            self.assertIn('environment: apple-release', jobs[job])
            self.assertIn('if: always()', jobs[job])
        for action in re.findall('uses: (actions/[^ ]+)', text):
            self.assertRegex(action, r'@[a-f0-9]{40}$')
        self.assertEqual(text.count('actions/download-artifact@'), text.count('artifact-ids:'))
        self.assertEqual(text.count('actions/checkout@'), text.count('persist-credentials: false'))
        self.assertEqual(text.count('actions/setup-node@'), text.count('package-manager-cache: false'))


class Artifacts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.binary = self.root / 'ijctl'
        self.binary.write_bytes(header(release.MAC_ARM) + b'fixture')

    @patch('tools.daemon.verify_embedded')
    def test_candidate_must_match_run_revision_and_digest(self, _):
        tar = release.delivery.package(release.MAC_ARM, self.binary, self.root / 'in', smoke=False)
        (tar.parent / 'REVISION').write_text(f'ijctl {release.VERSION}\n{SHA}\n')
        digest = daemon.sha(tar.read_bytes())
        self.assertEqual(release.candidate(tar.parent, SHA, digest), self.binary.read_bytes())
        with self.assertRaisesRegex(ValueError, 'revision'):
            release.candidate(tar.parent, '2' * 40, digest)
        with self.assertRaisesRegex(ValueError, 'digest'):
            release.candidate(tar.parent, SHA, '0' * 64)

    @patch('tools.release.subprocess.check_output', return_value=b'wrong archive')
    def test_bootstrap_is_not_a_general_artifact_downloader(self, download):
        with patch('tools.daemon.locked', return_value={'sha256': '0' * 64}), self.assertRaises(ValueError):
            release.bootstrap()
        download.assert_not_called()
        with patch('tools.daemon.locked', return_value={
                'sha256': '7bcf83896eab6d4f381680f8f297a427272ed3413bcfdbe8ca1bc2b9977a6fa6'}):
            with self.assertRaisesRegex(ValueError, 'bootstrap archive'):
                release.bootstrap()
        download.assert_called_once()

    def test_no_links_duplicates_or_private_data(self):
        files = {'package.json': b'{}'}
        for name, kind, count in [('package/../bad', tarfile.REGTYPE, 1), ('package/package.json', tarfile.SYMTYPE, 1),
                                  ('package/package.json', tarfile.REGTYPE, 2), ('package/package.json', tarfile.REGTYPE, 0)]:
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode='w:gz') as t:
                for _ in range(count):
                    info = tarfile.TarInfo(name)
                    info.type, info.size = kind, 2
                    t.addfile(info, io.BytesIO(b'{}'))
            with self.assertRaises(ValueError):
                release.check_tgz(data.getvalue(), files)
        for data in (b'/home/runner/work/foo', b'file:/tmp/a', b'https://x?X-Amz-Signature=bad'):
            with self.assertRaises(ValueError):
                release.clean(data)

    @unittest.skipUnless(shutil.which('npm'), 'npm required for offline pack rehearsal')
    @patch('tools.daemon.verify_embedded')
    def test_real_offline_npm_pack_and_tamper(self, _):
        env = dict(HOME=str(self.root), npm_config_cache=str(self.root / 'cache'), npm_config_logs_max='0',
                   npm_config_userconfig=str(self.root / 'user'), npm_config_globalconfig=str(self.root / 'global'),
                   npm_config_update_notifier='false', npm_config_loglevel='silent')
        dest = self.root / 'bundle'
        with patch.dict(os.environ, env):
            digest = release.pack(self.binary, SHA, dest)
        data, _ = release.validate(dest, SHA, digest)
        self.assertEqual(data, self.binary.read_bytes())
        for sha, expected in [(SHA, '0' * 64), ('0' * 40, digest)]:
            with self.assertRaises(ValueError):
                release.validate(dest, sha, expected)
        (dest / release.TGZ).write_bytes(b'unreviewed')
        with self.assertRaisesRegex(ValueError, 'checksums'):
            release.validate(dest, SHA)

    def test_notary_job_resumes_and_matches_both_hashes(self):
        path = apple.archive(self.root, self.binary)
        accepted = dict(id=JOB, name=path.name, status='Accepted')
        log = dict(jobId=JOB, status='Accepted', archiveFilename=path.name, sha256=daemon.sha(path.read_bytes()),
                   ticketContents=[{'arch': 'arm64', 'cdhash': SHA}])
        pending = dict(accepted, status='In Progress')
        for prior, answers, expected in [([], [pending, accepted], ['submit', 'wait']),
                                         ([pending], [accepted], ['wait']), ([accepted], [], [])]:
            call = Mock(side_effect=[{'history': prior}, *answers, log])
            apple.accepted(call, path, SHA)
            self.assertEqual([c.args[0] for c in call.call_args_list], ['history', *expected, 'log'])
        for record, reply in [([accepted, pending], log), ([dict(accepted, status='Invalid')], log),
                              ([accepted], dict(log, sha256='0' * 64)), ([accepted], dict(log, ticketContents=[]))]:
            call = Mock(side_effect=[{'history': record}, reply])
            with self.assertRaises(ValueError):
                apple.accepted(call, path, SHA)
            self.assertNotIn('submit', [c.args[0] for c in call.call_args_list])

    def test_no_secrets_no_signing_and_no_credentials_in_argv(self):
        with patch.dict(os.environ, {'APPLE_TEAM_ID': 'A' * 10, 'APPLE_CERTIFICATE_SHA1': 'F' * 40}, clear=True):
            with self.assertRaisesRegex(SystemExit, 'APPLE_P12_BASE64, APPLE_P12_PASSWORD'):
                apple.check_config('sign')
            with self.assertRaisesRegex(SystemExit, 'APPLE_KEY_BASE64, APPLE_KEY_ID, APPLE_ISSUER_ID'):
                apple.check_config('notarize')
        with patch('tools.apple.tool') as run:
            with self.assertRaises(ValueError):
                apple.keychain_command('import', '-P', 'invalid\nvalue')
            run.assert_not_called()
            apple.keychain_command('import', '-P', 'fixture+/=')
            self.assertEqual(run.call_args.args, ('/usr/bin/security', '-i'))
            self.assertEqual(run.call_args.kwargs['stdin'], b'import -P fixture+/=\n')

    def test_import_failure_cleans_up_without_exposing_input(self):
        env = dict(RUNNER_TEMP=str(self.root), APPLE_TEAM_ID='A' * 10, APPLE_CERTIFICATE_SHA1='B' * 40,
                   APPLE_P12_BASE64=base64.b64encode(b'fixture').decode(), APPLE_P12_PASSWORD='not-a-real-password')
        with patch.dict(os.environ, env), patch('tools.apple.subprocess.run') as run:
            run.return_value = subprocess.CompletedProcess([], 1, b'', b'not-a-real-password')
            with self.assertRaises(RuntimeError) as error:
                with apple.private_dir() as folder:
                    apple.sign(folder, self.binary)
            self.assertNotIn('not-a-real-password', str(error.exception))
            self.assertFalse(folder.exists())
            self.assertNotIn('APPLE_P12_PASSWORD', run.call_args.kwargs['env'])


class Publication(unittest.TestCase):
    def test_drafts_only_fill_missing_assets(self):
        files = {'LICENSE': 'good', 'archive': 'abc'}
        asset = dict(name='LICENSE', state='uploaded', digest='good')
        self.assertEqual(publish.check_assets({'assets': [asset]}, files, partial=True), ['archive'])
        for entries, partial in [([asset], False), ([asset, asset], True), ([dict(asset, name='extra')], True),
                                 ([dict(asset, state='failed')], True), ([dict(asset, digest='other')], True)]:
            with self.assertRaises(ValueError):
                publish.check_assets({'assets': entries}, files, partial=partial)

    @patch('tools.publish.check_tests')
    @patch('tools.publish.github', return_value={'tag_name': 'v0.0.2'})
    @patch('tools.publish.find_release')
    @patch('tools.publish.registry')
    @patch('tools.publish.output')
    def test_only_resume_matching_public_release(self, output, registry, find, github, tests):
        with patch.object(publish, 'VERSION', '0.0.3'):
            registry.return_value = None
            find.return_value = None
            publish.plan(SHA)
            output.assert_called_once_with(mode='new')
            registry.return_value = {'version': '0.0.3'}
            with self.assertRaisesRegex(ValueError, 'already exists'):
                publish.plan(SHA)
            find.return_value = {'draft': False}
            publish.plan(SHA)
            output.assert_called_with(mode='resume')

    @patch('tools.publish.get')
    def test_never_demote_latest(self, get):
        get.return_value = json.dumps({'name': release.NPM, 'dist-tags': {'latest': '99.2.3'},
                                       'versions': {'99.2.3': {}}}).encode()
        with self.assertRaisesRegex(ValueError, 'downgrade'):
            publish.registry()

    @patch('tools.publish.subprocess.run')
    @patch('tools.publish.registry')
    @patch('tools.publish.get', side_effect=AssertionError('publisher must not refetch the archive'))
    @patch('tools.publish.validate')
    def test_only_verified_local_bytes_can_reach_npm(self, validate, get, registry, invoke):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name).resolve()
        path = folder / release.TGZ
        path.write_bytes(b'bytes')
        digest = daemon.sha(b'bytes')
        with patch.object(publish, 'BUNDLE', folder), patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, 'OIDC'):
                publish.publish_npm(SHA, digest)
            registry.assert_not_called()
            os.environ.update(ACTIONS_ID_TOKEN_REQUEST_URL='test', ACTIONS_ID_TOKEN_REQUEST_TOKEN='test',
                              BUNDLE_SHA256='b' * 64)
            with self.assertRaisesRegex(ValueError, 'digest'):
                publish.publish_npm(SHA, '0' * 64)
            registry.return_value = dict(release.manifest(SHA), dist={
                'tarball': publish.TARBALL, 'shasum': hashlib.sha1(b'bytes').hexdigest(),
                'integrity': publish.integrity(b'bytes')})
            publish.publish_npm(SHA, digest)
            registry.return_value['gitHead'] = '2' * 40
            with self.assertRaisesRegex(ValueError, 'Conflicting npm'):
                publish.publish_npm(SHA, digest)
            registry.return_value = None
            validate.side_effect = ValueError('bad bundle')
            with self.assertRaisesRegex(ValueError, 'bad bundle'):
                publish.publish_npm(SHA, digest)
            invoke.assert_not_called()
            validate.side_effect = None
            with patch('tools.publish.shutil.which', return_value='/bin/npm'):
                publish.publish_npm(SHA, digest)
            validate.assert_called_with(folder, SHA, 'b' * 64)
            invoke.assert_called_once()
            self.assertEqual(invoke.call_args.kwargs['cwd'], folder)
            self.assertNotIn(release.URL + release.TGZ, invoke.call_args.args[0])
            request = json.loads(invoke.call_args.kwargs['input'])
            self.assertEqual(request['sha256'], digest)
            self.assertEqual(request['manifest']['gitHead'], SHA)
            self.assertEqual(request['manifest']['_resolved'], release.URL + release.TGZ)
            self.assertNotIn(str(folder), json.dumps(request))
            get.assert_not_called()

    @unittest.skipUnless(shutil.which('node') and os.name == 'posix', 'Node on a POSIX host required')
    def test_publish_buffer_is_pinned_before_oidc_and_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(['node', release.ROOT / 'test/npm.cjs'], cwd=tmp, check=True,
                           env={'PATH': os.environ['PATH']})

    @patch('tools.publish.subprocess.check_output')
    def test_dry_run_is_local_and_integrity_checked(self, invoke):
        invoke.return_value = json.dumps({release.NPM: {
            'name': release.NPM, 'version': release.VERSION, 'integrity': publish.integrity(b'other'),
            'entryCount': 5, 'bundled': [],
        }}).encode()
        with self.assertRaisesRegex(ValueError, 'unexpected archive'):
            publish.dry_run(b'bytes')
        self.assertEqual(invoke.call_args.kwargs['cwd'], release.BUNDLE)
        self.assertEqual(invoke.call_args.args[0][:3], ['npm', 'publish', './' + release.TGZ])
        self.assertIn('--dry-run', invoke.call_args.args[0])
