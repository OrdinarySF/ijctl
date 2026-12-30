"""macOS integration test using Maven Central. --online also installs Maven and imports JCommander."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from xml.sax.saxutils import escape

from tools.client import STANDALONE_RELEASE
from tools.daemon import verify, verify_embedded
from tools.local import WORK, configured, require, sha


JCOMMANDER = "com/beust/jcommander/1.82/jcommander-1.82"
JAR_SHA = "deeac157c8de6822878d85d0c7bc8467a19cc8484d37788f7804f039dde280b1"


def configure_test_maven(maven, repository):
    # The test JVM's user.home comes from macOS, not HOME. A temporary distribution
    # with its own global settings keeps this test out of the developer's repository.
    path = maven / "conf/settings.xml"
    require(path.resolve() == path and path.is_file(), "Expected a private Maven distribution")
    path.write_text(f"<settings><localRepository>{escape(str(repository))}</localRepository></settings>")


def check_maven_log(log):
    require("maven.repo.local" not in log and "-Duser.home=" not in log, "Forced Maven options")
    require(not any("jansi-" in line and "Operation not permitted" in line for line in log.splitlines()),
            "Maven tried to use a temporary directory outside the sandbox")


def check(folder, online=False):
    # User settings take precedence over the test distribution's global settings.
    require(not os.path.lexists(Path.home() / ".m2/settings.xml"),
            "Run this network test under a user without personal Maven settings")
    install = folder / "bin"
    install.mkdir()
    binary = install / "ijctl"
    shutil.copy2(STANDALONE_RELEASE, binary)
    verify_embedded(binary.read_bytes())
    project = folder / "sample"
    state = folder / "state"
    src = project / "src/main/java/example"
    src.mkdir(parents=True)
    dependencies = ('<dependencies><dependency><groupId>com.beust</groupId><artifactId>jcommander</artifactId>'
                    '<version>1.82</version></dependency></dependencies>') if online else ''
    (project / "pom.xml").write_text(
        '<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
        f'<groupId>local</groupId><artifactId>example</artifactId><version>1</version>{dependencies}</project>')
    java = src / "Sample.java"
    original = 'package example; class Sample { void hello() {} void run() { hello(); } }\n'
    if online:
        original = ('package example; import com.beust.jcommander.JCommander; class Sample { '
                    'void hello() {} void use(JCommander parser) {} void run() { hello(); use(new JCommander()); } }\n')
    (project / "src/main/resources").mkdir()
    (project / "src/main/resources/not-a-source").write_text("omit")
    home = folder / "test-user"
    home.mkdir()
    cache = home / ".m2/repository/test-cache"
    if online:
        # Force the managed installation even when IntelliJ IDEA bundles Maven on the host.
        maven = state / "runtime/apache-maven-3.9.16"
    else:
        maven = folder / "maven"
        shutil.copytree(configured("MAVEN_HOME"), maven)
    bundle = configured("IJCTL_SERVER_HOME")
    env = dict(HOME=str(home), PATH="/usr/bin:/bin", IJCTL_HOME=str(state), MAVEN_HOME=str(maven),
               JAVA_HOME=str(bundle / "jbr/Contents/Home"), IJCTL_IDLE_SECONDS="60")
    if online:
        env["IJCTL_SERVER_HOME"] = str(bundle)
    else:
        # Exercise discovery without modifying the original installation.
        vendor = home / "Library/Application Support/JetBrains/IntelliJServer"
        vendor.mkdir(parents=True)
        (vendor / "intellij-server-2027.1").symlink_to(bundle, target_is_directory=True)

    def call(*args, rc=0, cwd=src, config=env):
        p = subprocess.run([binary, "--json", *args], cwd=cwd, env=config, capture_output=True,
                           text=True, timeout=1000)
        require(p.returncode == rc, (args, p.stdout, p.stderr))
        return json.loads(p.stdout)

    def query():
        return call("refs", "Sample#hello()")

    require(not call("status")["running"] and not state.exists(), "Status wrote state")
    try:
        if online:
            env["IJCTL_FETCH_IMPORTER"] = "0"
            require("MAVEN_HOME" in call("start", rc=3)["error"] and not maven.exists(), "Ignored opt-out")
            del env["IJCTL_FETCH_IMPORTER"]
            # Stop at snapshot validation before invoking the newly installed Maven.
            require("snapshot failed" in call("start", rc=3)["error"], "Expected no sources yet")
        configure_test_maven(maven, cache)
        java.write_text(original)
        with ThreadPoolExecutor(2) as pool:
            a, b = list(pool.map(lambda _: query(), range(2)))
        require(a["pid"] == b["pid"] and a["locations"] == b["locations"] ==
                ["src/main/java/example/Sample.java:1"], "Cold query failed")
        runtime, = (state / "projects").iterdir()
        daemon, = (state / "runtime").glob("*.jar")
        verify(daemon.read_bytes())
        require(daemon.name == f"ijctl-daemon-{sha(daemon)}.jar", "Wrong runtime JAR name")
        require((runtime / "ijctl.sock").is_socket(), "Missing ijctl Unix socket")
        require(not (state / "importer").exists(), "Unexpected custom Maven repository")
        require((cache / "com/jetbrains/ls/imports-maven-plugin").is_dir(), "Maven ignored its settings")
        check_maven_log((runtime / "daemon.log").read_text())
        if online:
            jar = cache / (JCOMMANDER + ".jar")
            require((maven / "bin/mvn").is_file() and sha(jar) == JAR_SHA, "Cold Maven download failed")
            for suffix in (".pom", "-sources.jar", "-javadoc.jar"):
                require((cache / (JCOMMANDER + suffix)).is_file(), "Missing " + suffix)
            identity, = (runtime / "index/rocks").glob("v*/IDENTITY")
            original_index = identity.read_bytes()
            before = jar.stat().st_mtime_ns
            method = "Sample#use(com.beust.jcommander.JCommander)"
            require(call("refs", method)["locations"] == a["locations"], "External type not resolved")
        require(not (runtime / "home/.m2/repository").exists(), "Per-project cache was created")
        require(not (runtime / "source/src/main/resources").exists(), "Copied resources")
        require(not java.samefile(runtime / "source/src/main/java/example/Sample.java"), "Linked source")
        require("error" in call("refresh", "../pom.xml", rc=1), "Accepted traversal")
        java.write_text(original.replace("hello();", ""))
        deadline = time.monotonic() + 15
        while query()["locations"]:
            require(time.monotonic() < deadline, "Source change not detected")
            time.sleep(.1)
        java.write_text(original)
        call("refresh", "src/main/java/example/Sample.java")
        require(not call("stop")["running"], "Stop failed")
        if online:
            # Adding an unrelated artifact must not invalidate a working index.
            unrelated = cache / "unrelated/other/1/other-1.jar"
            unrelated.parent.mkdir(parents=True)
            shutil.copyfile(jar, unrelated)
        require(query()["locations"] == a["locations"], "Restore failed")
        require("imported: null" in (runtime / "daemon.log").read_text(), "Unexpected reimport")
        if online:
            require(sha(jar) == JAR_SHA and jar.stat().st_mtime_ns == before, "Did not reuse dependency")
            require(identity.read_bytes() == original_index, "Unchanged database was replaced")
            require(call("refs", method)["locations"] == a["locations"], "Broken restored classpath")
            call("stop")
            jar.unlink()
            require(call("refs", method)["locations"] == a["locations"] and sha(jar) == JAR_SHA,
                    "Removed dependency not fetched again")
            log = (runtime / "daemon.log").read_text()
            require("tool=maven, status=SUCCESS" in log and "libraryEntries=1 missingRoots=0" in log
                    and identity.read_bytes() != original_index, "Stale library root after re-download")
            call("stop")
            require(str(jar) in (runtime / "indexed.sha256").read_text().splitlines(), "Wrong library root")
            # The same Maven settings must work across projects and fresh ijctl state.
            other = folder / "second"
            shutil.copytree(project, other)
            config = dict(env, IJCTL_FETCH_IMPORTER="0")
            cached = (jar.stat().st_ino, jar.stat().st_mtime_ns)
            for state_dir in (state, folder / "fresh-state"):
                config.update(IJCTL_HOME=str(state_dir))
                try:
                    result = call("refs", method, cwd=other, config=config)
                    require(result["locations"] == a["locations"], "Cannot query cached dependency")
                finally:
                    call("stop", cwd=other, config=config)
                second, = [p for p in (state_dir / "projects").iterdir() if p != runtime]
                require(str(jar) in (second / "indexed.sha256").read_text().splitlines(),
                        "Did not bind the original JAR")
                require(list(folder.rglob(jar.name)) == [jar], "Copied or re-downloaded the cached JAR")
                require((jar.stat().st_ino, jar.stat().st_mtime_ns) == cached, "Modified the cached JAR")
            print("PASS: Maven bootstrap, dependencies, cache repair, cross-project and native cache reuse")
        require(list(install.iterdir()) == [binary], "Install directory modified")
        if online:
            call("start")
            call("start", cwd=other, config=dict(env, IJCTL_TRANSPORT="tcp"))
        expected = 2 if online else 1
        preview = call("uninstall", "--dry-run", cwd=folder)
        require(preview["projects"] == expected and not preview["uninstalled"], "Wrong uninstall plan")
        require(call("status")["running"], "Preview stopped the daemon")
        if online:
            require(call("status", cwd=other)["transport"] == "tcp", "Second daemon not running")
        result = call("uninstall", "--yes", cwd=folder)
        require(result["uninstalled"] and result["stopped"] == expected, result)
        require(not binary.exists() and not state.exists(), "Managed files were not removed")
        require(java.read_text() == original and bundle.is_dir(), "Removed a project or engine")
        if online:
            require(result["privateMaven"] and sha(jar) == JAR_SHA and (folder / "fresh-state").is_dir(),
                    "Uninstall crossed the selected state boundary")
        else:
            require(not result["privateMaven"] and (maven / "bin/mvn").is_file(), "Removed external Maven")
        print(f"PASS: standalone uninstall stopped {expected} active daemon(s) and preserved shared files")
    finally:
        if binary.exists():
            call("stop")
            if online and (folder / "second").exists():
                call("stop", cwd=folder / "second")
    require(not (runtime / "endpoint.json").exists(), "Stale endpoint")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--online", action="store_true", help="also fetch Maven itself and JCommander")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        check(Path(tmp), args.online)
    print("PASS: standalone, project detection, concurrent cold start, source sync, restore, stop")
