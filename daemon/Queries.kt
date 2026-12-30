import com.intellij.ide.highlighter.JavaFileType
import com.intellij.openapi.module.ModuleManager
import com.intellij.openapi.project.Project
import com.intellij.openapi.roots.*
import com.intellij.psi.JavaPsiFacade
import com.intellij.psi.PsiDocumentManager
import com.intellij.psi.PsiMethod
import com.intellij.psi.PsiMethodCallExpression
import com.intellij.psi.search.FileTypeIndex
import com.intellij.psi.search.GlobalSearchScope
import com.intellij.psi.search.searches.MethodReferencesSearch
import com.intellij.psi.stubs.StubIndex
import com.intellij.util.indexing.FileBasedIndex
import org.jetbrains.kotlin.idea.KotlinFileType
import org.jetbrains.kotlin.psi.KtCallExpression
import java.nio.file.Path

// Only plain data from the actual index may escape the read action, never PSI objects.
data class SourceModel(val modules: Int, val sources: Set<String>, val tests: Int, val jars: List<String>)

fun validateIndex(project: Project, root: Path): SourceModel {
    val modules = ModuleManager.getInstance(project).modules
    check(modules.isNotEmpty()) { "No modules imported" }
    if (buildTool != "gradle") {
        check(modules.map { it.name }.sorted() == Snapshot.modules) { "$buildTool module mismatch" }
    }
    println("modules=${modules.size}")
    val facade = JavaPsiFacade.getInstance(project)
    val scope = GlobalSearchScope.projectScope(project)
    println("services=" + listOf(facade, FileBasedIndex.getInstance(), StubIndex.getInstance()).map { it.javaClass.name })
    println("search=" + MethodReferencesSearch.EP_NAME.extensionList.map { it.javaClass.name })
    val files = FileTypeIndex.getFiles(JavaFileType.INSTANCE, scope).toMutableList()
    if (Snapshot.kotlin) {
        files.addAll(FileTypeIndex.getFiles(KotlinFileType.INSTANCE, scope).filter { it.extension == "kt" })
    }
    val idx = ProjectFileIndex.getInstance(project)
    val expected = Snapshot.sources
    val byPath = files.associateBy { root.relativize(Path.of(it.path)).toString() }
    val actual = byPath.keys
    check(actual == expected) {
        "FileTypeIndex missing=${(expected - actual).take(3)} extra=${(actual - expected).take(3)}"
    }
    val testRoot = Regex("(^|/)src/test/(java|kotlin)/")
    check(byPath.all { (path, file) ->
        // In JPS the module descriptor, not the directory name, sets the test flag.
        idx.isInSourceContent(file) &&
            (buildTool == "jps" || idx.isInTestSourceContent(file) == testRoot.containsMatchIn(path))
    }) { "Source root classification mismatch" }
    val tests = files.count { idx.isInTestSourceContent(it) }
    println("roots=files ${files.size} tests $tests")

    val entries = modules.flatMap {
        ModuleRootManager.getInstance(it).orderEntries.toList()
    }
    val edges = entries.filterIsInstance<ModuleOrderEntry>()
    val libraries = entries.filterIsInstance<LibraryOrderEntry>()
    val roots = libraries.map { it.library?.getFiles(OrderRootType.CLASSES).orEmpty() }
    val missing = roots.count { it.isEmpty() }
    println("moduleEdges=${edges.size} unbound=${edges.count { it.module == null }}")
    println("libraryEntries=${libraries.size} missingRoots=$missing")
    check(edges.all { it.module != null } && missing == 0) { "Incomplete $buildTool dependency roots" }
    checkNotNull(facade.findClass("java.lang.Long", GlobalSearchScope.allScope(project))) {
        "Missing class: java.lang.Long"
    }
    val jars = roots.flatMap { files -> files.map { it.path.substringBefore("!/") } }
        .filter { it.endsWith(".jar") }.distinct().sorted()
    return SourceModel(modules.size, expected, tests, jars)
}

data class References(val raw: Int, val locations: List<String>)

fun references(project: Project, root: Path, target: PsiMethod): References {
    val idx = ProjectFileIndex.getInstance(project)
    val scope = GlobalSearchScope.projectScope(project)
    val refs = MethodReferencesSearch.search(target, scope, true).findAll()
    val hits = mutableListOf<String>()
    for (ref in refs) {
        val element = ref.element
        val file = element.containingFile
        if (!idx.isInSourceContent(file.virtualFile) || idx.isInTestSourceContent(file.virtualFile)) continue
        when (val call = element.parent) {
            is PsiMethodCallExpression -> if (!target.isEquivalentTo(call.resolveMethod())) continue
            is KtCallExpression -> if (call.calleeExpression != element ||
                !target.navigationElement.isEquivalentTo(ref.resolve()?.navigationElement)) continue
            else -> continue
        }
        val doc = checkNotNull(PsiDocumentManager.getInstance(project).getDocument(file))
        val line = doc.getLineNumber(element.textOffset) + 1
        val path = root.relativize(Path.of(file.virtualFile.path))
        hits.add("$path:$line")
    }
    return References(refs.size, hits.sorted())
}
