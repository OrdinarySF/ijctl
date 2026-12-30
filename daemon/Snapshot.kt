import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.Path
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

// No Maven wrapper, profiles, build scripts, resources, user settings or checkout-wide walk.
private class Reactor(private val root: Path) {
    val modules = sortedSetOf<String>()
    val paths = sortedSetOf<String>()
    private val parser = DocumentBuilderFactory.newInstance().apply {
        isNamespaceAware = true
        isXIncludeAware = false
        setFeature("http://apache.org/xml/features/disallow-doctype-decl", true)
        setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, "")
        setAttribute(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "")
    }.newDocumentBuilder()

    private fun Element.children(tag: String): List<Element> = (0 until childNodes.length)
        .mapNotNull { childNodes.item(it) as? Element }.filter { it.localName == tag }

    private fun add(path: Path) {
        val name = root.relativize(checkedFile(path)).toString()
        require(!name.contains('\n') && !name.contains('\r') && paths.add(name)) { "Duplicate or invalid input: $name" }
    }

    fun visit(directory: Path = root) {
        require(directory.startsWith(root) && directory.toRealPath() == directory) { "Linked or external module" }
        val pom = directory.resolve("pom.xml")
        add(pom)
        val model = Files.newInputStream(pom, NOFOLLOW_LINKS).use { parser.parse(it).documentElement }
        val name = model.children("artifactId").single().textContent.trim()
        require(name.matches(Regex("[a-zA-Z0-9_.-]+")) && modules.add(name)) { "Expected unique literal Maven artifactIds" }
        for (part in listOf("main", "test")) {
            val src = directory.resolve("src/$part/java")
            if (!Files.exists(src, NOFOLLOW_LINKS)) continue
            require(src.toRealPath() == src) { "Linked source root" }
            Files.walk(src).use { files -> files.forEach {
                require(!Files.isSymbolicLink(it)) { "Linked source: $it" }
                if (it.fileName.toString().endsWith(".java")) add(it)
            } }
        }
        for (child in model.children("modules").flatMap { it.children("module") }) {
            val relative = Path.of(child.textContent.trim())
            require(!relative.isAbsolute && relative.none { it.toString() == ".." }) { "External Maven module" }
            visit(directory.resolve(relative).normalize())
        }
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

// The launcher holds the project's command.lock until the workspace has been flushed.
class ManagedIndex {
    private val stamp = Path.of("indexed.sha256")
    private val snapshot = Files.readString(Path.of("snapshot.sha256"))
    private var libraries = emptyList<String>()
    private var fingerprint = ""

    fun prepare(): Boolean {
        val previous = if (Files.isRegularFile(stamp, NOFOLLOW_LINKS)) Files.readAllLines(stamp) else emptyList()
        Files.deleteIfExists(stamp) // Never resume after a failed import or unclean shutdown.
        val db = Path.of("index/rocks/v196")
        if (!Files.isRegularFile(db.resolve("IDENTITY"), NOFOLLOW_LINKS)) return false
        check(db.toRealPath() == db.toAbsolutePath()) { "Linked index" }
        libraries = previous.drop(2)
        val cached = libraryFingerprint(libraries)
        if (cached == null || previous.getOrNull(1) != cached) {
            // A restored model can retain an invalid class root even after Maven
            // re-downloads the missing JAR. Discard only the generated database.
            Files.walk(db).use { it.sorted(Comparator.reverseOrder()).forEach(Files::delete) }
            return false
        }
        fingerprint = cached
        return previous.first() == snapshot
    }

    fun imported(model: SourceModel) {
        libraries = model.jars
        fingerprint = checkNotNull(libraryFingerprint(libraries)) { "Maven library changed during import" }
    }

    fun markClean() {
        Files.write(stamp, listOf(snapshot, fingerprint) + libraries, CREATE_NEW)
    }
}

// A short-lived JDK process prepares the private inputs before Maven is allowed to start.
fun main(args: Array<String>) {
    val root = managedProject
    val reactor = Reactor(root).apply { visit() }
    val java = reactor.paths.filter { it.endsWith(".java") }
    require(java.isNotEmpty()) { "No Java sources under src/main/java or src/test/java" }
    val copy = Path.of("source").toAbsolutePath()
    Files.createDirectories(copy)
    require(copy.toRealPath() == copy && !copy.startsWith(root) && !root.startsWith(copy)) { "Snapshot overlaps project" }
    val fingerprint = digest()
    fingerprint.update(args.single().toByteArray())
    Files.walk(copy).use { paths -> paths.forEach { path ->
        require(!Files.isSymbolicLink(path)) { "Linked snapshot" }
        if (Files.isRegularFile(path) && copy.relativize(path).toString() !in reactor.paths) Files.delete(path)
    } }
    for (name in reactor.paths) {
        val src = root.resolve(name)
        val dst = copy.resolve(name)
        if (!Files.exists(dst) || Files.mismatch(src, dst) != -1L) replace(src, dst)
        fingerprint.update(name.toByteArray())
        fingerprint.update(0.toByte())
        fingerprint.update(digest().digest(Files.readAllBytes(dst)))
    }
    Files.write(Path.of("modules.txt"), reactor.modules)
    Files.write(Path.of("sources.txt"), java)
    Files.writeString(Path.of("snapshot.sha256"), hex(fingerprint.digest()))
    println("Prepared ${reactor.modules.size} modules, ${java.size} Java sources")
}

// The analysis process can read known Java files, but cannot write to the checkout.
class SourceChanges(private val original: Path, private val snapshot: Path, files: Set<String>) {
    private val times = files.associateWith { Files.getLastModifiedTime(snapshot.resolve(it)) }.toMutableMap()

    fun copy(name: String): Path {
        val target = snapshot.resolve(name)
        replace(original.resolve(name), target)
        times[name] = Files.getLastModifiedTime(target)
        return target
    }

    fun poll(): List<Path> = times.keys.mapNotNull { name ->
        val src = original.resolve(name)
        require(Files.isRegularFile(src, NOFOLLOW_LINKS)) { "Source set changed; run ijctl stop and retry" }
        if (Files.getLastModifiedTime(src, NOFOLLOW_LINKS) == times[name]) null else copy(name)
    }
}
