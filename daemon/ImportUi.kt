import com.intellij.ls.server.fus.*
import com.intellij.ls.server.importing.ImportClient
import com.jetbrains.ls.snapshot.api.impl.core.InitializeOptions
import com.jetbrains.lsp.implementation.*
import com.jetbrains.lsp.protocol.*
import kotlinx.coroutines.*

// In-process callbacks required by the import driver. No protocol connection or auto-consent.
private object LocalUi : LspClient, ServerInitiatedProgresses {
    override suspend fun <Params, Result, Error> request(
        requestType: RequestType<Params, Result, Error>, params: Params
    ): Result = error("Import needs an interactive decision: ${requestType.method}")

    override fun <Params> notifyAsync(notificationType: NotificationType<Params>, params: Params) {
        if (notificationType.method.contains("log", ignoreCase = true)) {
            println("import-log: " + params.toString().take(350))
        }
    }

    override suspend fun <Params> notify(notificationType: NotificationType<Params>, params: Params) =
        notifyAsync(notificationType, params)

    override fun <T> asyncWithProgress(
        scope: CoroutineScope, title: String, cancellable: Boolean,
        body: suspend CoroutineScope.(ProgressReporter) -> T
    ): Deferred<T> = scope.async {
        println("task: $title")
        body(object : ProgressReporter {
            override fun report(progress: WorkDoneProgress) = Unit
        })
    }
}

fun localClient(opts: InitializeOptions): ImportClient =
    ImportClient(LocalUi, LocalUi, FusLogger(object : RawFusLogger {
        override fun log(event: com.jetbrains.fus.reporting.model.lion4.LogEvent) = Unit
    }), opts)
