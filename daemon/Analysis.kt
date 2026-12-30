import com.intellij.openapi.application.readAction
import com.intellij.openapi.project.Project
import com.intellij.openapi.vfs.VirtualFileManager
import com.intellij.psi.JavaPsiFacade
import com.intellij.psi.PsiManager
import com.intellij.psi.PsiMethod
import com.intellij.psi.search.GlobalSearchScope
import com.intellij.psi.search.PsiShortNamesCache
import com.intellij.psi.util.TypeConversionUtil
import com.jetbrains.analyzer.api.FileUrl
import com.jetbrains.ls.api.core.LSAnalysisContext
import com.jetbrains.ls.api.core.LSServer
import com.jetbrains.ls.api.core.project
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withTimeout
import org.jetbrains.kotlin.psi.KtNamedFunction
import org.jetbrains.kotlin.resolve.jvm.JvmPrimitiveType
import java.nio.file.Files
import java.nio.file.Path

// Expand only unambiguous class/method names. Resolve using the current PSI snapshot,
// not a second index built from file names. All PSI objects stay in the read action.
private data class Candidate(val method: PsiMethod, val signature: String, val parameters: List<String>)

private fun matchesType(method: PsiMethod, actual: String, expected: String): Boolean {
    if (expected == actual || expected == actual.substringAfterLast('.')) return true
    if (method.navigationElement !is KtNamedFunction) return false
    // Accept Kotlin primitive names without changing Java's Long vs long distinction.
    return JvmPrimitiveType.values().any {
        it.javaKeywordName == actual && it.primitiveType.typeName.asString() == expected
    }
}

private fun resolveSignature(project: Project, symbol: String): Candidate {
    val owner = symbol.substringBefore('#')
    val member = symbol.substringAfter('#', "")
    val name = member.substringBefore('(')
    require(owner.isNotBlank() && name.isNotBlank() && '#' !in member) {
        "Expected Class#method or Class#method(Type)"
    }
    val params = if ('(' in member) {
        require(member.endsWith(')')) { "Missing closing parenthesis" }
        val text = member.substringAfter('(').dropLast(1).trim()
        if (text.isEmpty()) emptyList() else text.split(',').map { it.trim() }
    } else null
    val scope = GlobalSearchScope.projectScope(project)
    val candidatesByName = if ('.' in owner) {
        JavaPsiFacade.getInstance(project).findClasses(owner, scope).toList()
    } else {
        PsiShortNamesCache.getInstance(project).getClassesByName(owner, scope)
            .filter { it.qualifiedName != null }
    }
    // The Java facade can expose the same Kotlin declaration via multiple finders.
    // Keep homonyms in other source files (even in the same package) ambiguous.
    val classes = candidatesByName.distinctBy { it.navigationElement }
    require(classes.isNotEmpty()) { "Class not found: $owner" }
    require(classes.size == 1) {
        "Ambiguous class: ${classes.mapNotNull { it.qualifiedName }.sorted().take(12)}"
    }
    val cls = classes.single()
    val candidates = cls.findMethodsByName(name, false).map { method ->
        val types = method.parameterList.parameters.map { TypeConversionUtil.erasure(it.type).canonicalText }
        Candidate(method, "${cls.qualifiedName}#$name(${types.joinToString(",")})", types)
    }
    val matches = candidates.filter { (method, _, types) ->
        params == null || (params.size == types.size && types.indices.all { i ->
            matchesType(method, types[i], params[i])
        })
    }
    require(matches.size == 1) {
        val reason = if (matches.isEmpty()) "No exact signature" else "Ambiguous signature"
        "$reason: $symbol; available: ${candidates.map { it.signature }.sorted().take(16)}"
    }
    return matches.single()
}

data class Answer(val symbol: String? = null, val raw: Int = 0, val locations: List<String> = emptyList())

class Analysis(private val server: LSServer, private val root: Path, val model: SourceModel) {
    private val changes = SourceChanges(managedProject, root, model.sources)

    // UpToDate can still describe the previous generation immediately after
    // reportFileChanges. Don't return stale callers while the new PSI is pending.
    private suspend fun indexed(expected: Map<Path, String>): Boolean = server.withAnalysisContext {
        val project = contextOf<LSAnalysisContext>().project
        readAction {
            val fs = VirtualFileManager.getInstance().getFileSystem("file")
            val psi = PsiManager.getInstance(project)
            expected.all { (path, text) ->
                val file = fs.findFileByPath(path.toString()) ?: return@all false
                psi.findFile(file)?.text == text
            }
        }
    }

    private suspend fun synchronize() {
        val updated = changes.pending
        val expected = updated.associateWith {
            val text = Files.readString(it).removePrefix("\uFEFF")
            text.replace("\r\n", "\n").replace('\r', '\n')
        }
        if (updated.isNotEmpty()) {
            server.reportFileChanges(updated.map { FileUrl.fromUrl(it.toUri().toString()) })
        }
        withTimeout(30_000) {
            while (true) {
                server.indexingProgress.first { it is LSServer.IndexingProgress.UpToDate }
                if (expected.isEmpty() || indexed(expected)) break
                delay(15)
            }
        }
        changes.acknowledge()
    }

    suspend fun run(op: String, arg: String): Answer {
        when (op) {
            "status", "stop" -> return Answer()
            "refresh" -> {
                require(arg in model.sources) { "Expected a known Java or Kotlin file relative to the project" }
                changes.copy(arg)
            }
            "refs" -> {
                require(arg.isNotBlank()) { "Missing method signature" }
                changes.poll()
            }
            else -> throw IllegalArgumentException("Unsupported operation")
        }
        synchronize()
        if (op == "refresh") return Answer()
        return server.withAnalysisContext {
            val project = contextOf<LSAnalysisContext>().project
            readAction {
                val target = resolveSignature(project, arg)
                val hits = references(project, root, target.method)
                Answer(target.signature, hits.raw, hits.locations)
            }
        }
    }
}
