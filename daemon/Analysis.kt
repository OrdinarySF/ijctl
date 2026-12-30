import com.intellij.openapi.application.readAction
import com.intellij.openapi.project.Project
import com.intellij.psi.JavaPsiFacade
import com.intellij.psi.PsiMethod
import com.intellij.psi.search.GlobalSearchScope
import com.intellij.psi.search.PsiShortNamesCache
import com.intellij.psi.util.TypeConversionUtil
import com.jetbrains.analyzer.api.FileUrl
import com.jetbrains.ls.api.core.LSAnalysisContext
import com.jetbrains.ls.api.core.LSServer
import com.jetbrains.ls.api.core.project
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withTimeout
import java.nio.file.Files
import java.nio.file.Path

// Expand only unambiguous class/method names. Resolve using the current PSI snapshot,
// not a second index built from file names. All PSI objects stay in the read action.
private data class Candidate(val method: PsiMethod, val signature: String, val parameters: List<String>)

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
    val classes = if ('.' in owner) {
        JavaPsiFacade.getInstance(project).findClasses(owner, scope).toList()
    } else {
        PsiShortNamesCache.getInstance(project).getClassesByName(owner, scope)
            .filter { it.qualifiedName != null }
    }
    require(classes.isNotEmpty()) { "Class not found: $owner" }
    require(classes.size == 1) {
        "Ambiguous class: ${classes.mapNotNull { it.qualifiedName }.sorted().take(12)}"
    }
    val cls = classes.single()
    val candidates = cls.findMethodsByName(name, false).map { method ->
        val types = method.parameterList.parameters.map { TypeConversionUtil.erasure(it.type).canonicalText }
        Candidate(method, "${cls.qualifiedName}#$name(${types.joinToString(",")})", types)
    }
    val matches = candidates.filter { (_, _, types) ->
        params == null || (params.size == types.size && types.indices.all { i ->
            val expected = params[i]
            expected == types[i] || ('.' !in expected && expected == types[i].substringAfterLast('.'))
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

    suspend fun run(op: String, arg: String): Answer {
        when (op) {
            "status", "stop" -> return Answer()
            "refresh" -> {
                require(arg in model.sources) { "Expected a known Java file relative to the project" }
                changes.copy(arg)
                val path = root.resolve(arg)
                require(path.startsWith(root) && path.toRealPath() == path && Files.isRegularFile(path)) {
                    "Not a snapshot source"
                }
                server.reportFileChanges(listOf(FileUrl.fromUrl(path.toUri().toString())))
            }
            "refs" -> {
                require(arg.isNotBlank()) { "Missing method signature" }
                val updated = changes.poll()
                if (updated.isNotEmpty()) server.reportFileChanges(updated.map { FileUrl.fromUrl(it.toUri().toString()) })
            }
            else -> throw IllegalArgumentException("Unsupported operation")
        }
        withTimeout(30000) {
            server.indexingProgress.first { it is LSServer.IndexingProgress.UpToDate }
        }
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
