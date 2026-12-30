import java.nio.file.FileVisitResult
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.Path
import java.nio.file.SimpleFileVisitor
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import java.nio.file.StandardCopyOption.REPLACE_EXISTING
import java.nio.file.StandardOpenOption.CREATE_NEW
import java.nio.file.attribute.BasicFileAttributes
import java.security.MessageDigest
import java.util.HexFormat
import javax.xml.XMLConstants
import javax.xml.parsers.DocumentBuilderFactory
import org.w3c.dom.Element

val managedProject: Path = Path.of(checkNotNull(System.getenv("IJCTL_SOURCE_ROOT")) { "Missing project root" })

private fun checkedFile(path: Path): Path {
    require(Files.isRegularFile(path, NOFOLLOW_LINKS) && path.toRealPath() == path.toAbsolutePath()) {
        "Missing or linked input: $path"
    }
    return path
}

private fun replace(source: Path, target: Path) {
    checkedFile(source)
    Files.createDirectories(target.parent)
    check(target.parent.toRealPath() == target.parent.toAbsolutePath()) { "Linked destination" }
    val temp = Files.createTempFile(target.parent, ".ijctl-", ".tmp")
    try {
        val time = Files.getLastModifiedTime(source)
        Files.newInputStream(source, NOFOLLOW_LINKS).use { Files.copy(it, temp, REPLACE_EXISTING) }
        Files.setLastModifiedTime(temp, time)
        Files.move(temp, target, ATOMIC_MOVE, REPLACE_EXISTING)
    } finally {
        Files.deleteIfExists(temp)
    }
}

val buildFile: String = checkNotNull(System.getenv("IJCTL_BUILD_FILE"))
val buildTool: String = checkNotNull(System.getenv("IJCTL_BUILD_TOOL"))

// Copy the inputs an importer needs, not wrapper executables, caches or arbitrary project files.
private class Inputs(private val root: Path) {
    val modules = sortedSetOf<String>()
    val paths = sortedSetOf<String>()
    val sources = sortedSetOf<String>()

    private fun add(path: Path, source: Boolean = false) {
        val name = root.relativize(checkedFile(path)).toString()
        require(!name.contains('\n') && !name.contains('\r') && paths.add(name)) { "Duplicate or invalid input: $name" }
        if (source) sources.add(name)
    }

    private fun addRoot(src: Path) {
        if (!Files.exists(src, NOFOLLOW_LINKS)) return
        require(src.toRealPath() == src && Files.isDirectory(src)) { "Linked or invalid source root" }
        Files.walk(src).use { files -> files.forEach {
            require(!Files.isSymbolicLink(it)) { "Linked source: $it" }
            val name = it.fileName.toString()
            if (name.endsWith(".java") || name.endsWith(".kt")) add(it, source = true)
        } }
    }

    private fun addSources(directory: Path) {
        for (part in listOf("main", "test")) for (language in listOf("java", "kotlin")) {
            addRoot(directory.resolve("src/$part/$language"))
        }
    }

    private val parser by lazy {
        DocumentBuilderFactory.newInstance().apply {
            isNamespaceAware = true
            isXIncludeAware = false
            setFeature("http://apache.org/xml/features/disallow-doctype-decl", true)
            setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, "")
            setAttribute(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "")
        }.newDocumentBuilder()
    }

    private fun Element.children(tag: String): List<Element> = (0 until childNodes.length)
        .mapNotNull { childNodes.item(it) as? Element }.filter { it.localName == tag }

    private fun xml(path: Path): Element {
        add(path)
        return Files.newInputStream(path, NOFOLLOW_LINKS).use { parser.parse(it).documentElement }
    }

    // Follow only declared in-project modules and source folders. Don't copy
    // workspace.xml, data sources, run configurations or the whole .idea tree.
    fun jps() {
        val project = xml(root.resolve(buildFile))
        val sdk = root.resolve(".idea/misc.xml")
        if (Files.exists(sdk, NOFOLLOW_LINKS)) xml(sdk)
        val modulesList = project.children("component").single { it.getAttribute("name") == "ProjectModuleManager" }
            .children("modules").single()
        for (entry in modulesList.children("module")) {
            val path = entry.getAttribute("filepath")
            val url = entry.getAttribute("fileurl")
            val prefix = "\$PROJECT_DIR\$/"
            require(path.startsWith(prefix) && path.endsWith(".iml") &&
                (url.isEmpty() || url == "file://$path")) { "Expected a project-relative .iml file" }
            val relative = Path.of(path.removePrefix(prefix))
            require(!relative.isAbsolute && relative.none { it.toString() == ".." }) { "External IntelliJ module" }
            val iml = root.resolve(relative).normalize()
            require(iml.startsWith(root) && modules.add(iml.fileName.toString().removeSuffix(".iml"))) {
                "External or duplicate IntelliJ module"
            }
            val module = xml(iml)
            val manager = module.children("component").single { it.getAttribute("name") == "NewModuleRootManager" }
            for (folder in manager.children("content").flatMap { it.children("sourceFolder") }) {
                val type = folder.getAttribute("type")
                if (type == "java-resource" || type == "java-test-resource") continue
                val uri = folder.getAttribute("url")
                val start = "file://\$MODULE_DIR\$/"
                require(uri.startsWith(start)) { "Expected a module-relative source folder" }
                val folderPath = Path.of(uri.removePrefix(start))
                require(!folderPath.isAbsolute) { "Absolute IntelliJ source folder" }
                val src = iml.parent.resolve(folderPath).normalize()
                require(src.startsWith(root) && root.relativize(src).any { it.toString() == "src" || it.toString() == "test" }) {
                    "JPS sources must be under a project src/ or test/ directory"
                }
                addRoot(src)
            }
        }
    }

    fun maven(directory: Path = root) {
        require(directory.startsWith(root) && directory.toRealPath() == directory) { "Linked or external module" }
        val model = xml(directory.resolve("pom.xml"))
        val name = model.children("artifactId").single().textContent.trim()
        require(name.matches(Regex("[a-zA-Z0-9_.-]+")) && modules.add(name)) { "Expected unique literal Maven artifactIds" }
        addSources(directory)
        for (child in model.children("modules").flatMap { it.children("module") }) {
            val relative = Path.of(child.textContent.trim())
            require(!relative.isAbsolute && relative.none { it.toString() == ".." }) { "External Maven module" }
            maven(directory.resolve(relative).normalize())
        }
    }

    // Do not parse settings or evaluate scripts here. Descriptors and conventional
    // sources are candidates; only the imported IntelliJ model defines modules.
    fun gradle() {
        val ignore = setOf("build", "out", "target", "node_modules", "src")
        Files.walkFileTree(root, object : SimpleFileVisitor<Path>() {
            override fun preVisitDirectory(dir: Path, attrs: BasicFileAttributes): FileVisitResult {
                val name = dir.fileName.toString()
                if (dir != root && (name.startsWith('.') || name in ignore)) return FileVisitResult.SKIP_SUBTREE
                if (Files.exists(dir.resolve("src"), NOFOLLOW_LINKS)) addSources(dir)
                return FileVisitResult.CONTINUE
            }

            override fun visitFile(file: Path, attrs: BasicFileAttributes): FileVisitResult {
                val name = file.fileName.toString()
                require(!attrs.isSymbolicLink || !Files.isDirectory(file)) { "Linked Gradle directory: $file" }
                if (name.endsWith(".gradle") || name.endsWith(".gradle.kts") || name == "gradle.lockfile" ||
                    file.endsWith("gradle/wrapper/gradle-wrapper.properties") ||
                    file.endsWith("gradle/verification-metadata.xml") ||
                    file.endsWith("gradle/libs.versions.toml")) add(file)
                return FileVisitResult.CONTINUE
            }
        })
        require(buildFile in paths) { "Missing Gradle entry point" }
    }
}

private fun hex(bytes: ByteArray) = HexFormat.of().formatHex(bytes)
private fun digest() = MessageDigest.getInstance("SHA-256")

// Record only the libraries actually bound to this workspace. Walking a shared Maven
// repository would make an unrelated project's downloads invalidate the whole index.
private fun libraryFingerprint(paths: List<String>): String? {
    val fingerprint = digest()
    for (name in paths) {
        val file = Path.of(name)
        if (!Files.isRegularFile(file, NOFOLLOW_LINKS)) return null
        val attr = Files.readAttributes(file, BasicFileAttributes::class.java, NOFOLLOW_LINKS)
        fingerprint.update("$name\u0000${attr.size()}\u0000${attr.lastModifiedTime()}\u0000".toByteArray())
    }
    return hex(fingerprint.digest())
}

// Loaded once in the analysis JVM, after the snapshot process has finished.
object Snapshot {
    val modules = Files.readAllLines(Path.of("modules.txt"))
    val sources = Files.readAllLines(Path.of("sources.txt")).toSet()
    val kotlin = sources.any { it.endsWith(".kt") }
}

// The launcher holds the project's command.lock until the workspace has been flushed.
class ManagedIndex {
    private val stamp = Path.of("indexed.sha256")
    private val snapshot = Files.readString(Path.of("snapshot.sha256"))
    private val layout = "$buildTool:kotlin=${Snapshot.kotlin}"
    private var libraries = emptyList<String>()
    private var fingerprint = ""

    fun prepare(): Boolean {
        val previous = if (Files.isRegularFile(stamp, NOFOLLOW_LINKS)) Files.readAllLines(stamp) else emptyList()
        Files.deleteIfExists(stamp) // Never resume after a failed import or unclean shutdown.
        // The engine chooses a schema based on the enabled plugins. Never try
        // to restore a Java-only database as a Java/Kotlin workspace or vice versa.
        val rocks = Path.of("index/rocks")
        if (!Files.exists(rocks, NOFOLLOW_LINKS)) return false
        check(rocks.toRealPath() == rocks.toAbsolutePath()) { "Linked index" }
        val version = Regex("v[0-9]+")
        val databases = Files.list(rocks).use { dirs ->
            dirs.filter { it.fileName.toString().matches(version) }.toList()
        }
        if (databases.isEmpty()) return false
        for (db in databases) {
            check(db.toRealPath() == db.toAbsolutePath()) { "Linked index" }
            if (!Files.isRegularFile(db.resolve("IDENTITY"), NOFOLLOW_LINKS)) return false
        }
        libraries = previous.drop(3)
        val cached = libraryFingerprint(libraries)
        if (cached == null || previous.getOrNull(1) != cached || previous.getOrNull(2) != layout || databases.size != 1) {
            // A stale model can retain invalid class roots even after re-download.
            for (db in databases) {
                Files.walk(db).use { it.sorted(Comparator.reverseOrder()).forEach(Files::delete) }
            }
            return false
        }
        fingerprint = cached
        return previous.first() == snapshot
    }

    fun imported(model: SourceModel) {
        libraries = model.jars
        fingerprint = checkNotNull(libraryFingerprint(libraries)) { "Dependency changed during import" }
    }

    fun markClean() {
        Files.write(stamp, listOf(snapshot, fingerprint, layout) + libraries, CREATE_NEW)
    }
}

// A short-lived JDK process prepares private inputs before starting the importer.
fun main(args: Array<String>) {
    val root = managedProject
    val inputs = Inputs(root).apply {
        when (buildTool) {
            "maven" -> maven()
            "gradle" -> gradle()
            "jps" -> jps()
            else -> error("Unsupported build tool: $buildTool")
        }
    }
    require(inputs.sources.isNotEmpty()) { "No Java or Kotlin sources under supported source roots" }
    val copy = Path.of("source").toAbsolutePath()
    Files.createDirectories(copy)
    require(copy.toRealPath() == copy && !copy.startsWith(root) && !root.startsWith(copy)) { "Snapshot overlaps project" }
    val fingerprint = digest()
    fingerprint.update(args.single().toByteArray())
    Files.walk(copy).use { paths -> paths.forEach { path ->
        require(!Files.isSymbolicLink(path)) { "Linked snapshot" }
        if (Files.isRegularFile(path) && copy.relativize(path).toString() !in inputs.paths) Files.delete(path)
    } }
    for (name in inputs.paths) {
        val src = root.resolve(name)
        val dst = copy.resolve(name)
        if (!Files.exists(dst) || Files.mismatch(src, dst) != -1L) replace(src, dst)
        fingerprint.update(name.toByteArray())
        fingerprint.update(0.toByte())
        fingerprint.update(digest().digest(Files.readAllBytes(dst)))
    }
    Files.write(Path.of("modules.txt"), inputs.modules)
    Files.write(Path.of("sources.txt"), inputs.sources)
    Files.writeString(Path.of("snapshot.sha256"), hex(fingerprint.digest()))
    println("Prepared $buildTool snapshot, ${inputs.sources.size} sources")
}

// The analysis process can read source files, but cannot write to the checkout.
class SourceChanges(private val original: Path, private val snapshot: Path, files: Set<String>) {
    private val times = files.associateWith { Files.getLastModifiedTime(snapshot.resolve(it)) }.toMutableMap()

    // A later copy or notification may fail; acknowledge only after PSI has caught up.
    private val updates = mutableSetOf<Path>()
    val pending: Set<Path> get() = updates

    fun acknowledge() = updates.clear()

    fun copy(name: String) {
        val target = snapshot.resolve(name)
        replace(original.resolve(name), target)
        updates.add(target)
        times[name] = Files.getLastModifiedTime(target)
    }

    fun poll() {
        for ((name, time) in times) {
            val src = original.resolve(name)
            require(Files.isRegularFile(src, NOFOLLOW_LINKS)) { "Source set changed; run ijctl stop and retry" }
            if (Files.getLastModifiedTime(src, NOFOLLOW_LINKS) != time) copy(name)
        }
    }
}
