package app.tvmidia.android

import android.content.Context
import android.net.Uri
import java.io.BufferedInputStream
import java.io.FileInputStream
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.URLEncoder
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import kotlin.concurrent.thread

/**
 * Servidor HTTP mínimo que entrega à TV só os vídeos escolhidos (com suporte a Range,
 * para a TV poder avançar e voltar).
 */
class StreamServer(context: Context) {
    private val resolver = context.applicationContext.contentResolver
    private val files = ConcurrentHashMap<String, Pair<Uri, String>>()
    private val pool = Executors.newCachedThreadPool()
    private var server: ServerSocket? = null

    @Synchronized
    fun start() {
        if (server != null) return
        val s = ServerSocket()
        s.reuseAddress = true
        try {
            s.bind(InetSocketAddress(PORT))
        } catch (e: IOException) {
            s.bind(InetSocketAddress(0))
        }
        server = s
        thread(name = "stream-accept", isDaemon = true) {
            while (!s.isClosed) {
                val sock = try { s.accept() } catch (e: IOException) { break }
                pool.execute { runCatching { handle(sock) } }
            }
        }
    }

    @Synchronized
    fun stop() {
        runCatching { server?.close() }
        server = null
    }

    fun urlFor(uri: Uri, mime: String, name: String, tvHost: String): String {
        start()
        val token = UUID.randomUUID().toString().replace("-", "")
        files[token] = uri to mime
        val ip = localIpFor(tvHost)
        val safe = URLEncoder.encode(name, "UTF-8").replace("+", "%20")
        return "http://$ip:${server!!.localPort}/v/$token/$safe"
    }

    private fun readLine(input: InputStream): String? {
        val sb = StringBuilder()
        while (true) {
            val c = input.read()
            if (c == -1) return if (sb.isEmpty()) null else sb.toString()
            if (c == '\n'.code) return sb.toString().trimEnd('\r')
            sb.append(c.toChar())
            if (sb.length > 8192) throw IOException("cabeçalho grande demais")
        }
    }

    private fun handle(sock: Socket) {
        sock.use { s ->
            s.tcpNoDelay = true
            s.sendBufferSize = 4 shl 20
            s.soTimeout = 60_000
            val input = BufferedInputStream(s.getInputStream())
            val out = s.getOutputStream()
            val request = readLine(input) ?: return
            val headers = HashMap<String, String>()
            while (true) {
                val line = readLine(input) ?: break
                if (line.isEmpty()) break
                val i = line.indexOf(':')
                if (i > 0) headers[line.substring(0, i).trim().lowercase()] = line.substring(i + 1).trim()
            }
            val parts = request.split(" ")
            val method = parts.getOrNull(0) ?: return
            val path = parts.getOrNull(1) ?: return
            val token = path.split("/").getOrNull(2)
            val entry = token?.let { files[it] }
            if (entry == null) {
                writeHead(out, "404 Not Found", mapOf("Content-Length" to "0", "Connection" to "close"))
                return
            }
            val (uri, mime) = entry
            val pfd = resolver.openFileDescriptor(uri, "r") ?: return
            pfd.use { fd ->
                val size = fd.statSize
                var start = 0L
                var end = size - 1
                var partial = false
                headers["range"]?.let { range ->
                    val m = Regex("bytes=(\\d*)-(\\d*)").find(range)
                    if (m != null && size > 0) {
                        val a = m.groupValues[1]
                        val b = m.groupValues[2]
                        if (a.isNotEmpty()) {
                            start = a.toLong()
                            if (b.isNotEmpty()) end = minOf(b.toLong(), size - 1)
                        } else if (b.isNotEmpty()) {
                            start = maxOf(0L, size - b.toLong())
                        }
                        partial = true
                    }
                }
                if (size > 0 && start >= size) {
                    writeHead(out, "416 Range Not Satisfiable",
                        mapOf("Content-Range" to "bytes */$size", "Content-Length" to "0", "Connection" to "close"))
                    return
                }
                val h = linkedMapOf(
                    "Content-Type" to mime,
                    "Accept-Ranges" to "bytes",
                    "transferMode.dlna.org" to "Streaming",
                    "contentFeatures.dlna.org" to Dlna.FEATURES,
                    "Connection" to "close",
                )
                if (size >= 0) h["Content-Length"] = (end - start + 1).toString()
                if (partial) h["Content-Range"] = "bytes $start-$end/$size"
                writeHead(out, if (partial) "206 Partial Content" else "200 OK", h)
                if (method == "HEAD") return
                FileInputStream(fd.fileDescriptor).use { fis ->
                    val ch = fis.channel
                    ch.position(start)
                    val buf = ByteArray(1 shl 20)
                    var remaining = if (size >= 0) end - start + 1 else Long.MAX_VALUE
                    while (remaining > 0) {
                        val n = fis.read(buf, 0, minOf(buf.size.toLong(), remaining).toInt())
                        if (n <= 0) break
                        out.write(buf, 0, n)
                        remaining -= n
                    }
                    out.flush()
                }
            }
        }
    }

    private fun writeHead(out: OutputStream, status: String, headers: Map<String, String>) {
        val sb = StringBuilder("HTTP/1.1 $status\r\nServer: MidiaNaTV/1.0 UPnP/1.0 DLNADOC/1.50\r\n")
        headers.forEach { (k, v) -> sb.append(k).append(": ").append(v).append("\r\n") }
        sb.append("\r\n")
        out.write(sb.toString().toByteArray())
    }

    companion object {
        const val PORT = 8201

        /** IP do celular na mesma rede da TV. */
        fun localIpFor(host: String): String = DatagramSocket().use { s ->
            s.connect(InetAddress.getByName(host), 9)
            s.localAddress.hostAddress ?: "0.0.0.0"
        }
    }
}
