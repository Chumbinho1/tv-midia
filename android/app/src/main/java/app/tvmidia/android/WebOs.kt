package app.tvmidia.android

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.security.SecureRandom
import java.security.cert.X509Certificate
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager

class TvException(msg: String) : IOException(msg)

/** Controle de TVs LG webOS (protocolo SSAP por WebSocket). */
class WebOs(val ip: String, var clientKey: String?) {

    private val trustAll = object : X509TrustManager {
        override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) {}
        override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {}
        override fun getAcceptedIssuers(): Array<X509Certificate> = arrayOf()
    }

    private val client: OkHttpClient = run {
        val ssl = SSLContext.getInstance("TLS")
        ssl.init(null, arrayOf(trustAll), SecureRandom())
        OkHttpClient.Builder()
            .connectTimeout(5, TimeUnit.SECONDS)
            .readTimeout(0, TimeUnit.SECONDS)
            .pingInterval(20, TimeUnit.SECONDS)
            .sslSocketFactory(ssl.socketFactory, trustAll) // a TV usa certificado autoassinado
            .hostnameVerifier { _, _ -> true }
            .build()
    }

    private var ws: WebSocket? = null
    private var pointer: WebSocket? = null
    private val pending = ConcurrentHashMap<String, CompletableDeferred<JSONObject>>()
    private var registered: CompletableDeferred<String>? = null
    private val ids = AtomicInteger(0)
    @Volatile var connected = false
        private set
    var onPrompt: (() -> Unit)? = null
    var onDisconnect: (() -> Unit)? = null

    private fun open(url: String): CompletableDeferred<Boolean> {
        val opened = CompletableDeferred<Boolean>()
        ws = client.newWebSocket(Request.Builder().url(url).build(), object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                opened.complete(true)
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                val msg = runCatching { JSONObject(text) }.getOrNull() ?: return
                val type = msg.optString("type")
                val id = msg.optString("id")
                val payload = msg.optJSONObject("payload") ?: JSONObject()
                when {
                    type == "registered" -> {
                        clientKey = payload.optString("client-key")
                        connected = true
                        registered?.complete(clientKey ?: "")
                    }
                    id == "register_0" && type == "response" && payload.optString("pairingType") == "PROMPT" ->
                        onPrompt?.invoke()
                    id == "register_0" && type == "error" ->
                        registered?.completeExceptionally(TvException("A TV recusou o pareamento"))
                    type == "error" ->
                        pending.remove(id)?.completeExceptionally(TvException(msg.optString("error", "erro")))
                    else -> pending.remove(id)?.complete(payload)
                }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                opened.complete(false)
                if (webSocket === ws) fail(t.message ?: "conexão caiu")
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                if (webSocket === ws) fail("a TV fechou a conexão")
            }
        })
        return opened
    }

    private fun fail(reason: String) {
        val wasConnected = connected
        connected = false
        registered?.completeExceptionally(TvException(reason))
        pending.values.forEach { it.completeExceptionally(TvException(reason)) }
        pending.clear()
        pointer = null
        if (wasConnected) onDisconnect?.invoke()
    }

    /** Conecta e registra. Na primeira vez a TV mostra um pedido para aceitar. Retorna a client-key. */
    suspend fun connect(timeoutMs: Long = 60_000): String {
        close()
        var ok = false
        for (url in listOf("ws://$ip:3000/", "wss://$ip:3001/")) {
            ok = withTimeoutOrNull(7_000) { open(url).await() } ?: false
            if (ok) break
        }
        if (!ok) throw TvException("Não consegui conectar na TV. Ela está ligada e no mesmo Wi‑Fi?")
        val reg = CompletableDeferred<String>()
        registered = reg
        val payload = JSONObject(REGISTER_PAYLOAD)
        clientKey?.let { payload.put("client-key", it) }
        val msg = JSONObject().put("type", "register").put("id", "register_0").put("payload", payload)
        ws?.send(msg.toString())
        return try {
            withTimeout(timeoutMs) { reg.await() }
        } catch (e: kotlinx.coroutines.TimeoutCancellationException) {
            close()
            throw TvException("O pedido na TV não foi aceito a tempo")
        }
    }

    fun close() {
        connected = false
        runCatching { pointer?.close(1000, null) }
        runCatching { ws?.close(1000, null) }
        pointer = null
        ws = null
    }

    suspend fun request(uri: String, payload: JSONObject? = null): JSONObject {
        val socket = ws
        if (socket == null || !connected) throw TvException("TV desconectada")
        val id = "req_${ids.incrementAndGet()}"
        val d = CompletableDeferred<JSONObject>()
        pending[id] = d
        val msg = JSONObject().put("type", "request").put("id", id).put("uri", uri)
        if (payload != null) msg.put("payload", payload)
        if (!socket.send(msg.toString())) {
            pending.remove(id)
            throw TvException("TV desconectada")
        }
        return withTimeout(8_000) { d.await() }
    }

    suspend fun button(name: String) {
        var p = pointer
        if (p == null) {
            val path = request("ssap://com.webos.service.networkinput/getPointerInputSocket").getString("socketPath")
            p = client.newWebSocket(Request.Builder().url(path).build(), object : WebSocketListener() {
                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    if (pointer === webSocket) pointer = null
                }
            })
            pointer = p
        }
        if (!p.send("type:button\nname:$name\n\n")) {
            pointer = null
            throw TvException("Não consegui enviar o botão")
        }
    }

    suspend fun volumeUp() = request("ssap://audio/volumeUp")
    suspend fun volumeDown() = request("ssap://audio/volumeDown")
    suspend fun setMute(mute: Boolean) = request("ssap://audio/setMute", JSONObject().put("mute", mute))

    /** (volume, mudo) */
    suspend fun getVolume(): Pair<Int, Boolean> {
        val p = request("ssap://audio/getVolume")
        val vs = p.optJSONObject("volumeStatus") ?: p
        return vs.optInt("volume", -1) to (vs.optBoolean("muteStatus", false) || p.optBoolean("muted", false))
    }

    suspend fun channelUp() = request("ssap://tv/channelUp")
    suspend fun channelDown() = request("ssap://tv/channelDown")
    suspend fun powerOff() = request("ssap://system/turnOff")
    suspend fun toast(text: String) =
        request("ssap://system.notifications/createToast", JSONObject().put("message", text))
    suspend fun media(action: String) = request("ssap://media.controls/$action")
    suspend fun launch(appId: String) = request("ssap://system.launcher/launch", JSONObject().put("id", appId))
    suspend fun setInput(id: String) = request("ssap://tv/switchInput", JSONObject().put("inputId", id))
    suspend fun sendText(text: String) {
        request("ssap://com.webos.service.ime/insertText", JSONObject().put("text", text).put("replace", 0))
        request("ssap://com.webos.service.ime/sendEnterKey")
    }

    suspend fun apps(): List<Pair<String, String>> {
        val arr = request("ssap://com.webos.applicationManager/listLaunchPoints").optJSONArray("launchPoints")
            ?: JSONArray()
        return (0 until arr.length()).map { arr.getJSONObject(it) }
            .map { it.optString("id") to it.optString("title", it.optString("id")) }
            .sortedBy { it.second.lowercase() }
    }

    suspend fun inputs(): List<Pair<String, String>> {
        val arr = request("ssap://tv/getExternalInputList").optJSONArray("devices") ?: JSONArray()
        return (0 until arr.length()).map { arr.getJSONObject(it) }
            .map { it.optString("id") to it.optString("label", it.optString("id")) }
    }

    /** Tenta descobrir o endereço físico (MAC) da TV para poder ligá-la depois. */
    suspend fun macAddress(): String? = runCatching {
        val p = request("ssap://com.webos.service.connectionmanager/getinfo")
        listOf("wifiInfo", "wiredInfo").firstNotNullOfOrNull { key ->
            p.optJSONObject(key)?.optString("macAddress")?.takeIf { it.count { c -> c == ':' } == 5 }
        }
    }.getOrNull()

    suspend fun modelName(): String? = runCatching {
        request("ssap://system/getSystemInfo").optString("modelName").takeIf { it.isNotBlank() }
    }.getOrNull()

    companion object {
        /** Liga a TV (precisa de “Ligar via Wi‑Fi” ativado na TV). */
        fun wakeOnLan(mac: String, ip: String) {
            val raw = mac.split(":", "-").map { it.toInt(16).toByte() }.toByteArray()
            val packet = ByteArray(6) { 0xFF.toByte() } + (1..16).flatMap { raw.toList() }.toByteArray()
            DatagramSocket().use { s ->
                s.broadcast = true
                val targets = listOf("255.255.255.255", ip.substringBeforeLast(".") + ".255")
                repeat(3) {
                    for (t in targets) for (port in listOf(9, 7)) {
                        runCatching { s.send(DatagramPacket(packet, packet.size, InetAddress.getByName(t), port)) }
                    }
                }
            }
        }

        // Manifesto público de pareamento das TVs LG (o mesmo usado por projetos abertos como
        // aiowebostv / Home Assistant). Sem ele a TV não libera todas as permissões.
        private val REGISTER_PAYLOAD = """
{"forcePairing":false,"pairingType":"PROMPT","manifest":{"appVersion":"1.1","manifestVersion":1,
"permissions":["LAUNCH","LAUNCH_WEBAPP","APP_TO_APP","CLOSE","TEST_OPEN","TEST_PROTECTED","CONTROL_AUDIO",
"CONTROL_DISPLAY","CONTROL_INPUT_JOYSTICK","CONTROL_INPUT_MEDIA_RECORDING","CONTROL_INPUT_MEDIA_PLAYBACK",
"CONTROL_INPUT_TV","CONTROL_POWER","CONTROL_TV_SCREEN","READ_APP_STATUS","READ_CURRENT_CHANNEL",
"READ_INPUT_DEVICE_LIST","READ_NETWORK_STATE","READ_RUNNING_APPS","READ_TV_CHANNEL_LIST",
"WRITE_NOTIFICATION_TOAST","READ_POWER_STATE","READ_COUNTRY_INFO","CONTROL_INPUT_TEXT",
"CONTROL_MOUSE_AND_KEYBOARD","READ_INSTALLED_APPS","READ_SETTINGS"],
"signatures":[{"signature":"eyJhbGdvcml0aG0iOiJSU0EtU0hBMjU2Iiwia2V5SWQiOiJ0ZXN0LXNpZ25pbmctY2VydCIsInNpZ25hdHVyZVZlcnNpb24iOjF9.hrVRgjCwXVvE2OOSpDZ58hR+59aFNwYDyjQgKk3auukd7pcegmE2CzPCa0bJ0ZsRAcKkCTJrWo5iDzNhMBWRyaMOv5zWSrthlf7G128qvIlpMT0YNY+n/FaOHE73uLrS/g7swl3/qH/BGFG2Hu4RlL48eb3lLKqTt2xKHdCs6Cd4RMfJPYnzgvI4BNrFUKsjkcu+WD4OO2A27Pq1n50cMchmcaXadJhGrOqH5YmHdOCj5NSHzJYrsW0HPlpuAx/ECMeIZYDh6RMqaFM2DXzdKX9NmmyqzJ3o/0lkk/N97gfVRLW5hA29yeAwaCViZNCP8iC9aO0q9fQojoa7NQnAtw==","signatureVersion":1}],
"signed":{"appId":"com.lge.test","created":"20140509","localizedAppNames":{"":"LG Remote App",
"ko-KR":"리모컨 앱","zxx-XX":"ЛГ Rэмotэ AПП"},"localizedVendorNames":{"":"LG Electronics"},
"permissions":["TEST_SECURE","CONTROL_INPUT_TEXT","CONTROL_MOUSE_AND_KEYBOARD","READ_INSTALLED_APPS",
"READ_LGE_SDX","READ_NOTIFICATIONS","SEARCH","WRITE_SETTINGS","WRITE_NOTIFICATION_ALERT","CONTROL_POWER",
"READ_CURRENT_CHANNEL","READ_RUNNING_APPS","READ_UPDATE_INFO","UPDATE_FROM_REMOTE_APP",
"READ_LGE_TV_INPUT_EVENTS","READ_TV_CURRENT_TIME"],"serial":"2f930e2d2cfe083771f68e4fe7bb07",
"vendorId":"com.lge"}}}
"""
    }
}
