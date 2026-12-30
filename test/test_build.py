"""Local build policy. Synthetic class files exercise packaging, not the JVM."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import daemon


@unittest.skipIf(os.name == 'nt', 'The local compiler driver uses Unix build locks')
class LocalBuild(unittest.TestCase):
    def setUp(self):
        from tools import kotlin
        self.kotlin = kotlin
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / 'daemon/Example.kt'
        self.source.parent.mkdir()
        self.source.write_text('fun main() {}')
        self.jar = self.root / 'ijctl-daemon.jar'
        self.lock = self.root / 'reviewed.lock'
        self.classes = self.root / 'classes'
        self.classes.mkdir()
        for name in ('SnapshotKt', 'ServerKt', 'IndexKt', 'Analysis'):
            (self.classes / (name + '.class')).write_bytes(name.encode())
        paths = patch.multiple(daemon, ROOT=self.root, JAR=self.jar, LOCK=self.lock)
        paths.start()
        self.addCleanup(paths.stop)

    def reviewed(self):
        daemon.bundle(self.classes)
        self.lock.write_bytes(self.jar.with_suffix('.lock').read_bytes())
        daemon.verify(self.jar.read_bytes())

    def test_reuse_needs_no_compiler_or_engine(self):
        self.reviewed()
        with patch.dict(os.environ, {}, clear=True), patch.object(self.kotlin, 'compile_daemon') as compile_:
            self.kotlin.prepare()
            compile_.assert_not_called()
            self.jar.write_bytes(b'x' * self.jar.stat().st_size)
            self.kotlin.prepare()
            self.jar.unlink()
            self.kotlin.prepare()
            self.assertEqual(compile_.call_count, 2)

    def test_candidate_cannot_approve_itself(self):
        self.reviewed()
        original = self.lock.read_bytes()
        self.source.write_text('fun main() = println(1)')
        (self.classes / 'ServerKt.class').write_bytes(b'local change')
        with patch.object(self.kotlin, 'compile_daemon', side_effect=lambda: daemon.bundle(self.classes)):
            self.kotlin.prepare()
        self.assertNotEqual(self.jar.with_suffix('.lock').read_bytes(), original)
        self.assertEqual(self.lock.read_bytes(), original)
        with self.assertRaisesRegex(ValueError, 'review tools/daemon.lock'):
            daemon.verify(self.jar.read_bytes())

    def test_identical_output_preserves_cargo_input(self):
        self.reviewed()
        os.utime(self.jar, (100, 100))
        daemon.bundle(self.classes)
        self.assertEqual(self.jar.stat().st_mtime, 100)
        (self.classes / 'Analysis.class').write_bytes(b'changed compiler output')
        daemon.bundle(self.classes)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            daemon.verify(self.jar.read_bytes())

    def test_engine_boot_classpath_comes_first(self):
        info = {'launch': [{'bootClassPathJarNames': ['z.jar', 'missing.jar', 'b.jar']}]}
        (self.root / 'product-info.json').write_text(json.dumps(info))
        jars = [self.root / p for p in ('lib/z.jar', 'lib/b.jar', 'lib/a.jar',
                                        'plugins/a/lib/nested/c.jar', 'plugins/z/lib/d.jar')]
        for jar in reversed(jars):
            jar.parent.mkdir(parents=True, exist_ok=True)
            jar.touch()
        self.assertEqual(self.kotlin.classpath(self.root), jars)

    def test_explicit_compiler_home_must_match(self):
        home = self.root / 'Kotlin CLI'
        driver = home / 'bin/kotlinc'
        driver.parent.mkdir(parents=True)
        driver.touch(mode=0o700)
        with patch.dict(os.environ, KOTLIN_HOME=str(home)):
            (home / 'build.txt').write_text('2.3.0')
            with self.assertRaisesRegex(SystemExit, 'Expected the kotlinc'):
                self.kotlin.compiler()
            (home / 'build.txt').write_text(self.kotlin.KOTLIN + '-release-377')
            self.assertEqual(self.kotlin.compiler(), driver)
