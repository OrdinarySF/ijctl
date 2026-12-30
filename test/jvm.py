"""Real IntelliJ Server imports and direct-call checks. Only run against trusted test projects."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from tools.client import STANDALONE_RELEASE
from tools.local import WORK, configured, require
from test.standalone import configure_test_maven


KOTLIN = "2.1.21"
WRAPPER = """distributionUrl=https\\://services.gradle.org/distributions/gradle-8.14.3-bin.zip
distributionSha256Sum=bd71102213493060956ec229d946beee57158dbd89d0e62b91bca0fa2c5f3531
networkTimeout=120000
"""
POM = f"""<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion><groupId>local</groupId><artifactId>sample</artifactId><version>1</version>
  <dependencies><dependency><groupId>org.jetbrains.kotlin</groupId><artifactId>kotlin-stdlib</artifactId>
    <version>{KOTLIN}</version></dependency></dependencies>
  <build><plugins><plugin><groupId>org.jetbrains.kotlin</groupId><artifactId>kotlin-maven-plugin</artifactId>
    <version>{KOTLIN}</version><executions>
    <execution><id>compile</id><phase>process-sources</phase><goals><goal>compile</goal></goals>
      <configuration><sourceDirs><sourceDir>src/main/kotlin</sourceDir><sourceDir>src/main/java</sourceDir></sourceDirs></configuration></execution>
    <execution><id>test-compile</id><phase>process-test-sources</phase><goals><goal>test-compile</goal></goals>
      <configuration><sourceDirs><sourceDir>src/test/kotlin</sourceDir><sourceDir>src/test/java</sourceDir></sourceDirs></configuration></execution>
    </executions></plugin></plugins></build>
</project>"""


def put(root, name, content):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


def sample(root, kind):
    gradle = kind.startswith("gradle")
    multi = kind == "gradle-java"
    if kind == "jps":
        put(root, ".idea/modules.xml", """<project version="4">
  <component name="ProjectModuleManager"><modules>
    <module fileurl="file://$PROJECT_DIR$/sample.iml" filepath="$PROJECT_DIR$/sample.iml" />
  </modules></component>
</project>""")
        put(root, ".idea/misc.xml", """<project version="4">
  <component name="ProjectRootManager" version="2" languageLevel="JDK_17" project-jdk-name="17" project-jdk-type="JavaSDK"/>
</project>""")
        put(root, ".idea/workspace.xml", "private IDE state — do not copy")
        put(root, "sample.iml", """<module type="JAVA_MODULE" version="4">
  <component name="NewModuleRootManager" inherit-compiler-output="true">
    <content url="file://$MODULE_DIR$">
      <sourceFolder url="file://$MODULE_DIR$/src" isTestSource="false" />
      <sourceFolder url="file://$MODULE_DIR$/test" isTestSource="true" />
    </content>
    <orderEntry type="inheritedJdk"/><orderEntry type="sourceFolder" forTests="false"/>
  </component>
</module>""")
        put(root, "src/demo/Api.java", "package demo; public class Api { public static void ping() {} }\n")
        name = "src/demo/Caller.java"
        put(root, name, "package demo; class Caller { void run() { Api.ping(); new KTarget().ping(); } }\n")
        put(root, "src/demo/KTarget.kt", "package demo\nclass KTarget { fun ping() {} }\n"
            "fun invoke() { Api.ping(); KTarget().ping() }\n")
        put(root, "test/demo/Test.java", "package demo; class Test { void test() { Api.ping(); } }\n")
        locations = [name + ":1", "src/demo/KTarget.kt:3"]
        return name, {"Api#ping()": locations, "KTarget#ping()": locations}
    if gradle:
        put(root, "gradle/wrapper/gradle-wrapper.properties", WRAPPER)
        put(root, "gradlew", "do not run")
        put(root, "gradle/wrapper/gradle-wrapper.jar", "do not copy")
        put(root, "gradle.properties", "unrelated=do-not-copy")
        put(root, "build/src/main/java/demo/Generated.java", "ignore build outputs")
        if multi:
            put(root, "settings.gradle", "rootProject.name='sample'\ninclude 'api', 'client'\n")
            put(root, "api/build.gradle", "plugins { id 'java-library' }\n")
            put(root, "client/build.gradle", "plugins { id 'java' }\ndependencies { implementation project(':api') }\n")
        else:
            put(root, "settings.gradle.kts", 'pluginManagement { repositories { mavenCentral() } }\nrootProject.name = "sample"\n')
            put(root, "build.gradle.kts", f'plugins {{ kotlin("jvm") version "{KOTLIN}" }}\nrepositories {{ mavenCentral() }}\n')
    else:
        put(root, "pom.xml", POM)
    if multi:
        put(root, "api/src/main/java/demo/Api.java", "package demo; public class Api { public static void ping() {} }\n")
        name = "client/src/main/java/demo/Caller.java"
        put(root, name, "package demo; class Caller { void run() { Api.ping(); } }\n")
        put(root, "client/src/test/java/demo/Test.java", "package demo; class Test { void test() { Api.ping(); } }\n")
        return name, {"Api#ping()": [name + ":1"]}

    kotlin = "src/main/kotlin/demo/Calls.kt"
    java = "src/main/java/demo/Api.java"
    mixed = kind != "maven-kotlin"
    put(root, kotlin, """package demo
class Target {
    fun ping() {}
    fun ping(i: Int) {}
}
fun invokeIt() { Target().ping(); Target().ping() }
fun other() { Target().ping(42) }
val ref: (Target) -> Unit = Target::ping
""" + ("fun fromKt() { Api.pong() }\n" if mixed else ""))
    put(root, "src/test/kotlin/demo/Test.kt", "package demo\nfun inTest() { Target().ping() }\n")
    queries = {"Target#ping()": [kotlin + ":6"] * 2, "demo.Target#ping(int)": [kotlin + ":7"]}
    if mixed:
        put(root, java, """package demo;
public class Api {
    public static void pong() {}
    public void call() { new Target().ping(); pong(); CallsKt.invokeIt(); }
}
""")
        queries["Target#ping()"].append(java + ":4")
        queries["Api#pong()"] = [java + ":4", kotlin + ":9"]
        queries["CallsKt#invokeIt()"] = [java + ":4"]
    return kotlin, queries


def check(folder, binary, kind):
    project = folder / kind
    home = folder / "home"
    home.mkdir(exist_ok=True)
    state = folder / (kind + "-state")
    name, queries = sample(project, kind)
    src = project / name
    original = src.read_text()
    env = dict(HOME=str(home), PATH="/usr/bin:/bin", IJCTL_SERVER_HOME=str(configured("IJCTL_SERVER_HOME")),
               IJCTL_HOME=str(state), IJCTL_FETCH_ENGINE="0", IJCTL_LOGIN="off", IJCTL_FETCH_IMPORTER="0",
               IJCTL_IDLE_SECONDS="60", JAVA_HOME=str(configured("IJCTL_JDK_17")))
    if kind.startswith("maven"):
        require(not os.path.lexists(Path.home() / ".m2/settings.xml"), "Use a user without personal Maven settings")
        maven = folder / "maven"
        if not maven.exists():
            shutil.copytree(configured("MAVEN_HOME"), maven)
            configure_test_maven(maven, home / ".m2/repository")
        env["MAVEN_HOME"] = str(maven)
    else:
        env["MAVEN_HOME"] = "not-a-maven-project"

    def call(*args, rc=0, explicit=False):
        p = subprocess.run([binary, "--json", *args], cwd=folder if explicit else src.parent,
                           env=dict(env, IJCTL_PROJECT=str(project)) if explicit else env,
                           text=True, capture_output=True, timeout=920)
        require(p.returncode == rc, (kind, args, p.stdout, p.stderr))
        return json.loads(p.stdout)

    def refs(symbol, expected):
        result = call("refs", symbol)
        require(result["locations"] == sorted(expected) and result["tests"] == 1, result)
        return result

    symbol, locations = next(iter(queries.items()))
    try:
        if kind == "jps":
            modules = project / ".idea/modules.xml"
            xml = modules.read_text()
            modules.write_text(xml.replace("/sample.iml", "/../outside.iml"))
            try:
                require("snapshot failed" in call("start", rc=3)["error"], "Accepted outside module")
            finally:
                modules.write_text(xml)
        if kind.startswith("gradle"):
            # An included build script must not escape the checkout.
            outside = put(folder, "outside", "not part of this project")
            link = project / "linked.gradle.kts"
            link.symlink_to(outside)
            try:
                require("snapshot failed" in call("start", rc=3)["error"], "Linked Gradle script accepted")
            finally:
                link.unlink()
        for key, expected in queries.items():
            result = refs(key, expected)
            if key == symbol:
                # The test call and Kotlin callable reference appear only in raw.
                require(result["raw"] == len(expected) + (2 if name.endswith(".kt") else 1), result)
        work, = (state / "projects").iterdir()
        require(call("status", explicit=True)["running"], "Wrong root")
        if kind == "jps":
            require(not (work / "source/.idea/workspace.xml").exists(), "Copied unrelated IDE state")
            require(not (work / "gradle").exists() and not (state / "runtime/tools.lock").exists(), kind)
        if kind.startswith("gradle"):
            require(not (project / ".gradle").exists() and not (state / "runtime/tools.lock").exists(), kind)
            for rel in ("gradlew", "gradle/wrapper/gradle-wrapper.jar", "gradle.properties",
                        "build/src/main/java/demo/Generated.java"):
                require(not (work / "source" / rel).exists(), rel)
        if name.endswith(".kt"):
            require("Ambiguous signature" in call("refs", "Target#ping", rc=1)["error"], kind)
            # Kotlin primitive spelling selects the same method and returns the canonical JVM signature.
            require(refs("Target#ping(Int)", queries["demo.Target#ping(int)"])["symbol"] == "demo.Target#ping(int)", kind)
            require("error" in call("refresh", "../Calls.kt", rc=1), kind)
            src.write_text(original.replace("Target().ping(); ", ""))
        else:
            src.write_text(original.replace("Api.ping();", ""))
        refs(symbol, locations[1:])
        src.write_text(original)
        call("refresh", name)
        refs(symbol, locations)
        call("stop")
        refs(symbol, locations)
        require("imported: null" in (work / "daemon.log").read_text(), "Did not restore index")
        if kind.startswith("gradle"):
            require((work / "gradle/wrapper/dists").is_dir(), "Gradle ignored private cache")
            require(not (home / ".gradle").exists(), "Gradle modified user home")
        if kind == "gradle-mixed":
            # Remove the last Java source and re-import the same project as Kotlin-only.
            call("stop")
            api = project / "src/main/java/demo/Api.java"
            java_source = api.read_text()
            try:
                api.unlink()
                src.write_text(original.split("fun fromKt")[0])
                require(refs(symbol, [name + ":6"] * 2)["sources"] == 2, "Stale Java file")
                require("Class not found" in call("refs", "Api#pong()", rc=1)["error"], kind)
            finally:
                call("stop")
                api.write_text(java_source)
        print("PASS:", kind, "import, refs, test exclusion, sync, refresh, restore", flush=True)
    finally:
        src.write_text(original)
        call("stop")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        for kind in ("jps", "gradle-java", "maven-kotlin", "maven-mixed", "gradle-mixed"):
            check(Path(tmp), STANDALONE_RELEASE, kind)
