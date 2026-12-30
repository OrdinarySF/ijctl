import kotlinx.coroutines.*
import kotlinx.serialization.json.*
import java.io.DataInputStream
import java.io.DataOutputStream
import java.io.IOException
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.StandardProtocolFamily
import java.net.UnixDomainSocketAddress
import java.nio.channels.Channels
import java.nio.channels.ClosedByInterruptException
import java.nio.channels.ServerSocketChannel
import java.nio.channels.SocketChannel
import java.nio.file.Files
import java.nio.file.Path
import java.nio.file.StandardCopyOption.*
import java.nio.file.attribute.PosixFilePermissions
import java.security.MessageDigest
import java.util.UUID
import kotlin.system.exitProcess

private const val TEXT = 1
private const val MAX_REPLY = 8 * 1024 * 1024
private data class Request(val op: String, val arg: String)

private fun receive(socket: SocketChannel, secret: ByteArray): Request {
    val input = DataInputStream(Channels.newInputStream(socket))
    val token = ByteArray(secret.size)
    input.readFully(token)
    require(MessageDigest.isEqual(token, secret) && input.readUnsignedByte() == TEXT)
    val length = input.readInt()
    require(length in 1..16384)
    val body = ByteArray(length)
    input.readFully(body)
    val req = Json.parseToJsonElement(body.decodeToString(throwOnInvalidSequence = true)).jsonObject
    fun field(key: String) = req.getValue(key).jsonPrimitive.also { require(it.isString) }.content
    val request = Request(field("op"), field("arg"))
    require(request.op.length <= 16 && request.arg.length <= 2048)
    return request
}

private fun send(socket: SocketChannel, bytes: ByteArray) {
    val out = DataOutputStream(Channels.newOutputStream(socket).buffered())
    out.writeByte(TEXT)
    out.writeInt(bytes.size)
    out.write(bytes)
    out.flush()
}

private class Session(private val analysis: Analysis, private val transport: String) {
    val pid = ProcessHandle.current().pid()
    val id = UUID.randomUUID().toString()
    private val token = UUID.randomUUID().toString()
    private val secret = token.encodeToByteArray()

    fun publish(endpoint: Path, port: Int) {
        val info = buildJsonObject {
            put("version", 1)
            put("pid", pid)
            put("port", port)
            put("token", token)
        }
        val permissions = PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rw-------"))
        val temp = Files.createTempFile(endpoint.parent, ".endpoint", ".tmp", permissions)
        try {
            Files.writeString(temp, info.toString())
            Files.move(temp, endpoint, ATOMIC_MOVE, REPLACE_EXISTING)
        } finally {
            Files.deleteIfExists(temp)
        }
        println("ready: pid=$pid workspace=$id transport=$transport")
    }

    private suspend fun reply(req: Request): ByteArray {
        val start = System.nanoTime()
        var error: String? = null
        val result = try {
            analysis.run(req.op, req.arg)
        } catch (e: Exception) {
            currentCoroutineContext().ensureActive()
            error = if (e is IllegalArgumentException) e.message ?: "Invalid query"
            else {
                e.printStackTrace()
                "Analysis failed; see daemon.log"
            }
            Answer()
        }
        val elapsed = (System.nanoTime() - start) / 1000
        fun encode(answer: Answer) = buildJsonObject {
            put("pid", pid)
            put("workspace", id)
            put("transport", transport)
            put("project", managedProject.fileName.toString())
            put("snapshot", true)
            put("modules", analysis.model.modules)
            put("sources", analysis.model.sources.size)
            put("tests", analysis.model.tests)
            put("operation", req.op)
            put("argument", req.arg)
            put("symbol", answer.symbol)
            put("raw", answer.raw)
            put("elapsedUs", elapsed)
            put("error", error)
            putJsonArray("locations") { answer.locations.forEach { add(it) } }
        }.toString().encodeToByteArray()
        val bytes = encode(result)
        if (bytes.size <= MAX_REPLY) return bytes
        error = "Reply exceeds 8 MiB"
        return encode(Answer())
    }

    // One request per connection. A disconnected or malformed client cannot stop the workspace.
    suspend fun handle(socket: SocketChannel): Boolean {
        val req = try {
            withTimeoutOrNull(3000) { runInterruptible(Dispatchers.IO) { receive(socket, secret) } }
        } catch (_: Exception) {
            currentCoroutineContext().ensureActive()
            null
        } ?: return false
        val bytes = reply(req)
        try {
            withTimeoutOrNull(5000) { runInterruptible(Dispatchers.IO) { send(socket, bytes) } }
        } catch (_: IOException) {
            currentCoroutineContext().ensureActive()
        }
        return req.op == "stop"
    }
}

private suspend fun ServerSocketChannel.nextClient(idleSeconds: Long): SocketChannel? {
    return try {
        withTimeoutOrNull(idleSeconds * 1000) { runInterruptible(Dispatchers.IO) { accept() } }
    } catch (_: ClosedByInterruptException) {
        // JDK NIO may close accept() with IOException instead of coroutine cancellation.
        // On idle timeout, return normally so withReadyWorkspace can flush the index.
        currentCoroutineContext().ensureActive()
        null
    }
}

private suspend fun serve(analysis: Analysis, transport: String, idleSeconds: Long) {
    val endpoint = Path.of("endpoint.json").toAbsolutePath()
    val session = Session(analysis, transport)
    val uds = transport == "uds"
    val family = if (uds) StandardProtocolFamily.UNIX else StandardProtocolFamily.INET
    // Keep the Unix socket address below Darwin's byte limit even on a long install path.
    val path = Path.of("ijctl.sock")
    ServerSocketChannel.open(family).use { listener ->
        if (uds) listener.bind(UnixDomainSocketAddress.of(path))
        else listener.bind(InetSocketAddress(InetAddress.getByName("127.0.0.1"), 0))
        try {
            session.publish(endpoint, if (uds) 0 else (listener.localAddress as InetSocketAddress).port)
            while (true) {
                val socket = listener.nextClient(idleSeconds) ?: break
                if (socket.use { session.handle(it) }) break
            }
        } finally {
            Files.deleteIfExists(endpoint)
            if (uds) Files.deleteIfExists(path)
        }
    }
}

fun main(args: Array<String>) {
    try {
        val transport = args[0].also { require(it == "uds" || it == "tcp") }
        val idle = args[1].toLong().also { require(it in 1..86400) }
        val index = ManagedIndex()
        val resume = index.prepare()
        withReadyWorkspace(resume) { analysis ->
            if (!resume) index.imported(analysis.model)
            serve(analysis, transport, idle)
        }
        index.markClean()
    } catch (e: Throwable) {
        e.printStackTrace()
        exitProcess(1)
    }
    exitProcess(0)
}
