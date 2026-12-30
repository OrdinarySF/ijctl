import com.intellij.ls.server.workspace.workspaceManager
import com.intellij.openapi.application.ApplicationNamesInfo
import com.intellij.openapi.application.readAction
import com.jetbrains.analyzer.api.*
import com.jetbrains.ls.api.core.LSAnalysisContext
import com.jetbrains.ls.api.core.LSServer
import com.jetbrains.ls.api.core.project
import com.jetbrains.ls.api.features.*
import com.jetbrains.ls.snapshot.api.impl.core.*
import com.jetbrains.lsp.protocol.URI
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.first
import java.nio.file.Files
import java.nio.file.Path
import java.util.ServiceLoader

private fun importOptions(root: Path): InitializeOptions {
    val sdk = Path.of(System.getenv("JAVA_HOME"))
    val pom = URI(root.resolve("pom.xml").toUri().toString())
    // Forward the sandbox temp options, leaving Maven's repository and artifact defaults alone.
    val maven = ConfiguredProject(type = "maven", path = pom, javaHome = sdk,
        env = mapOf("JAVA_TOOL_OPTIONS" to System.getenv("JAVA_TOOL_OPTIONS")), skipGenerateSources = true)
    return InitializeOptions(defaultSdk = sdk, projects = listOf(maven),
        skipMavenGenerateSources = true, phasedImport = false)
}

private fun workspaceConfig(config: LSConfiguration, root: Path, opts: InitializeOptions, resume: Boolean): LSWorkspaceConfig {
    val plugins = defaultPluginSet(config.plugins)
    val drivers = config.entries<BuildToolDriverEntry>().map { it.driver }.associateBy { it.type }
    return LSWorkspaceConfig(
        indexPath = Path.of("index").toRealPath(), workspaceFolders = listOf(root),
        collectRocksDbStatistics = false, libraryRootsModeForTests = LibraryRootsMode.ExcludeSources,
        analysisPluginSet = plugins, importPluginSet = plugins, writePluginSet = plugins,
        debuggerPluginSet = plugins, indexingPluginSet = plugins,
        workspaceComponents = config.entries<WorkspaceComponentEntry>().map { it.component() },
        buildToolDrivers = drivers, importFolders = listOf(URI(root.toUri().toString())),
        importOptions = opts, importOnOpen = !resume
    )
}

// Do not publish an endpoint until the imported (or restored) model and all source roots agree.
private suspend fun checkModel(server: LSServer, root: Path): SourceModel {
    withTimeout(240_000) {
        server.indexingProgress.first { it is LSServer.IndexingProgress.UpToDate }
    }
    println("index: UpToDate")
    val expectedModules = Files.readAllLines(Path.of("modules.txt"))
    val expectedFiles = Files.readAllLines(Path.of("sources.txt")).toSet()
    return server.withAnalysisContext {
        val project = contextOf<LSAnalysisContext>().project
        readAction { validateIndex(project, root, expectedModules, expectedFiles) }
    }
}

// Keep Analyzer, Workspace, import client and Session alive for the entire listener lifetime.
fun withReadyWorkspace(resume: Boolean, body: suspend (Analysis) -> Unit) {
    val start = System.nanoTime()
    fun mark(stage: String) = println("elapsed\t$stage\t${(System.nanoTime() - start) / 1_000_000}")
    println("pid=${ProcessHandle.current().pid()} resume=$resume")
    val home = Path.of(System.getProperty("idea.home.path"))
    System.load(home.resolve("lib/filewatcher/macOS-AArch64/libfilewatcher_jni.dylib").toString())
    ApplicationNamesInfo.initAndGetRawData()
    val snapshot = Path.of("source")
    val root = snapshot.toRealPath()
    check(root == snapshot.toAbsolutePath()) { "Linked snapshot" }

    runBlocking {
        withAnalyzer(isUnitTestMode = false) { analyzer ->
            val extensions = setOf("LSCommonServerExtension", "JavaBaseLanguageServerExtension",
                "WorkspaceImportLanguageServerExtension")
            val config = LSConfiguration(ServiceLoader.load(LanguageServerExtension::class.java)
                .filter { it.javaClass.simpleName in extensions }.map { it.configuration })
            val opts = importOptions(root)
            val cfg = workspaceConfig(config, root, opts, resume)
            val session = LSSessionConfig(
                clientName = "ijctl-local", clientSupportsLazyIntentions = false,
                clientSupportsSnippetWorkspaceEdit = false, clientSupportsShowDocument = false,
                clientSupportsRunMainCodeLens = false,
                sessionComponents = config.entries<SessionComponentEntry>().map { it.component() }
            )
            withContext(config) {
                workspaceManager(analyzer).use { manager ->
                    manager.workspace(cfg) { println("init: $it") }.use { ws ->
                        mark("workspace")
                        val client = ws.attachImportClient(localClient(opts))
                        try {
                            ws.session(session).use { server ->
                                // A cold online import can spend several minutes fetching dependencies.
                                withTimeout(600_000L) { ws.awaitInitialImport() }
                                val state = ws.importState.value
                                println("imported: $state")
                                if (resume) {
                                    check(state == null) { "Unexpected reimport on resume" }
                                } else {
                                    val folder = checkNotNull(state).folders.single()
                                    check(state.phase.name == "FINISHED" && folder.tool == "maven" &&
                                        folder.status.name == "SUCCESS") { "Maven import failed: $state" }
                                }
                                mark("awaitInitialImport")
                                val model = checkModel(server, root)
                                mark("upToDate")
                                try {
                                    body(Analysis(server, root, model))
                                } finally {
                                    server.flushIndex()
                                    mark("flushed")
                                }
                            }
                        } finally {
                            client.close()
                        }
                    }
                }
            }
        }
    }
    mark("closed")
}
