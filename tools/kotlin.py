"""Compile the project daemon with the Kotlin CLI. The build driver holds build.lock."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from . import daemon
from .local import ROOT, WORK, configured, require

KOTLIN = "2.4.10"


def compiler():
    home = os.environ.get("KOTLIN_HOME")
    path = shutil.which(str(Path(home) / "bin/kotlinc") if home else "kotlinc")
    require(path, f"Set KOTLIN_HOME or add kotlinc {KOTLIN} to PATH")
    driver = Path(path).resolve()
    version = driver.parent.parent / "build.txt"
    require(version.is_file() and version.read_text().strip().split("-")[0] == KOTLIN,
            f"Expected the kotlinc {KOTLIN} distribution (check KOTLIN_HOME or PATH)")
    return driver


def classpath(engine):
    lib = engine / "lib"
    info = json.loads((engine / "product-info.json").read_bytes())["launch"][0]
    jars = [lib / name for name in info["bootClassPathJarNames"] if (lib / name).is_file()]
    jars.extend(sorted(set(lib.glob("*.jar")) - set(jars)))
    for plugin in sorted((engine / "plugins").iterdir()):
        jars.extend(sorted((plugin / "lib").rglob("*.jar")))
    return jars


def compile_daemon(*, list_inputs=False):
    engine = configured("IJCTL_SERVER_HOME")
    require((engine / "build.txt").read_text().strip() == daemon.ENGINE, f"Expected {daemon.ENGINE}")
    jdk = configured("IJCTL_JDK_25", engine / "jbr/Contents/Home")
    require(os.access(jdk / "bin/java", os.X_OK) and (jdk / "release").is_file()
            and re.search(r'^JAVA_VERSION="25[."+\-]', (jdk / "release").read_text(), re.M),
            "Expected JDK 25 or the server's bundled JBR 25")
    driver = compiler()
    jars = classpath(engine)
    source_id = daemon.source_id()
    sources = sorted((ROOT / "daemon").glob("*.kt"))

    if list_inputs:
        kotlin = driver.parent.parent
        print(__file__, daemon.__file__, ROOT / "tools/__init__.py", ROOT / "tools/local.py",
              driver, kotlin / "build.txt",
              *sorted((kotlin / "lib").glob("*.jar")), jdk / "release", jdk / "bin/java",
              jdk / "lib/modules", engine / "build.txt", engine / "product-info.json",
              *sources, *jars, sep="\n")
        return

    sandbox = ('(version 1)(allow default)(deny network*)(deny file-write*)'
               f'(allow file-write* (subpath {json.dumps(str(WORK), ensure_ascii=False)})(literal "/dev/null"))')
    env = dict(HOME=str(WORK), TMPDIR=str(WORK / "tmp"), PATH="/usr/bin:/bin", JAVA_HOME=str(jdk),
               JAVA_OPTS="-Xmx1024m -XX:-UsePerfData -Duser.home=. -Djava.io.tmpdir=tmp")
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        classes = Path(tmp) / "classes"
        subprocess.run(["/usr/bin/sandbox-exec", "-p", sandbox, driver,
                        "-no-stdlib", "-no-reflect", "-jvm-target", "25",
                        "-cp", os.pathsep.join(map(str, jars)), "-d", classes, *sources],
                       check=True, cwd=WORK, env=env)
        require(daemon.source_id() == source_id, "Daemon sources changed during compilation; retry the build")
        daemon.bundle(classes)


def prepare(*, cached=False):
    if cached:
        # Only local development can opt into the experimental just cache.
        subprocess.run(["just", "--justfile", "tools/kotlin.just", "--working-directory", "."],
                       cwd=ROOT, check=True)
        return
    try:
        daemon.verify(daemon.JAR.read_bytes())
    except (FileNotFoundError, ValueError):
        compile_daemon()
    else:
        print("Reused verified daemon", daemon.JAR)


if __name__ == "__main__":
    compile_daemon(list_inputs=sys.argv[1:] == ["--inputs"])
