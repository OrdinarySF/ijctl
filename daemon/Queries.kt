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
import java.nio.file.Path

// Only plain data from the actual index may escape the read action, never PSI objects.
data class SourceModel(val modules: Int, val sources: Set<String>, val tests: Int, val jars: List<String>)

fun validateIndex(project: Project, root: Path, expectedModules: List<String>, expected: Set<String>): SourceModel {
    val modules = ModuleManager.getInstance(project).modules
    check(modules.map { it.name }.sorted() == expectedModules) { "Maven reactor mismatch" }
    println("modules=${modules.size}")
    val facade = JavaPsiFacade.getInstance(project)
    val scope = GlobalSearchScope.projectScope(project)
    println("services=" + listOf(facade, FileBasedIndex.getInstance(), StubIndex.getInstance()).map { it.javaClass.name })
    println("search=" + MethodReferencesSearch.EP_NAME.extensionList.map { it.javaClass.name })
    val files = FileTypeIndex.getFiles(JavaFileType.INSTANCE, scope)
    val idx = ProjectFileIndex.getInstance(project)
    val actual = files.map { root.relativize(Path.of(it.path)).toString() }.toSet()
    check(actual == expected) {
        "FileTypeIndex missing=${(expected - actual).take(3)} extra=${(actual - expected).take(3)}"
    }
    check(files.all {
        idx.isInSourceContent(it) && idx.isInTestSourceContent(it) == it.path.contains("/src/test/java/")
    }) { "Source root classification mismatch" }
    val tests = files.count { idx.isInTestSourceContent(it) }
    println("roots=files ${files.size} tests $tests")

    val entries = modules.flatMap {
        ModuleRootManager.getInstance(it).orderEntries.toList()
    }
    val edges = entries.filterIsInstance<ModuleOrderEntry>()
    val libraries = entries.filterIsInstance<LibraryOrderEntry>()
    val roots = libraries.map { it.getFiles(OrderRootType.CLASSES) }
    val missing = roots.count { it.isEmpty() }
    println("moduleEdges=${edges.size} unbound=${edges.count { it.module == null }}")
    println("libraryEntries=${libraries.size} missingRoots=$missing")
    check(edges.all { it.module != null } && missing == 0) { "Incomplete Maven dependency roots" }
    checkNotNull(facade.findClass("java.lang.Long", GlobalSearchScope.allScope(project))) {
        "Missing class: java.lang.Long"
    }
    val jars = roots.flatMap { files -> files.map { it.path.substringBefore("!/") } }
        .filter { it.endsWith(".jar") }.distinct().sorted()
    return SourceModel(modules.size, actual, tests, jars)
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
        val call = element.parent as? PsiMethodCallExpression ?: continue
        if (!target.isEquivalentTo(call.resolveMethod())) continue
        val doc = checkNotNull(PsiDocumentManager.getInstance(project).getDocument(file))
        val line = doc.getLineNumber(element.textOffset) + 1
        val path = root.relativize(Path.of(file.virtualFile.path))
        hits.add("$path:$line")
    }
    return References(refs.size, hits.sorted())
}
