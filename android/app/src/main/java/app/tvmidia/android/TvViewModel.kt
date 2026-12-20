package app.tvmidia.android

import android.app.Application
import android.content.ContentUris
import android.content.Context
import android.net.Uri
import android.net.wifi.WifiManager
import android.provider.MediaStore
import android.provider.OpenableColumns
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

data class Video(val uri: Uri, val name: String, val size: Long, val durationMs: Long, val mime: String, val folder: String)

class TvViewModel(app: Application) : AndroidViewModel(app) {
    private val ctx: Context get() = getApplication()
    private val prefs = app.getSharedPreferences("tv", Context.MODE_PRIVATE)
    private val server = StreamServer(app)

    // ---- estado visível
    var tvName by mutableStateOf(prefs.getString("name", null))
        private set
    var tvIp by mutableStateOf(prefs.getString("ip", null))
        private set
    var searching by mutableStateOf(false)
        private set
    val found = mutableStateListOf<TvDevice>()
    val videos = mutableStateListOf<Video>()
    var message by mutableStateOf<String?>(null)

    var nowPlaying by mutableStateOf<String?>(null)
        private set
    var playerState by mutableStateOf("")
        private set
    var position by mutableStateOf(0)
    var duration by mutableStateOf(0)
        private set
    var seeking = false

    var remoteConnected by mutableStateOf(false)
        private set
    var pairing by mutableStateOf(false)
        private set
    var volume by mutableStateOf<Pair<Int, Boolean>?>(null)
        private set
    val apps = mutableStateListOf<Pair<String, String>>()
    val inputs = mutableStateListOf<Pair<String, String>>()
    val paired: Boolean get() = prefs.getString("key", null) != null

    private var renderer: Renderer? = null
    private var webos: WebOs? = null
    private var pollJob: Job? = null

    init {
        if (paired) connectRemote(silent = true)
    }

    fun say(msg: String) { message = msg }

    // ================================================================ TVs
    fun search() {
        if (searching) return
        searching = true
        viewModelScope.launch {
            val wm = ctx.applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
            val lock = wm.createMulticastLock("MidiaNaTV:ssdp").apply { setReferenceCounted(false); acquire() }
            val list = try {
                withContext(Dispatchers.IO) { Dlna.discover() }
            } catch (e: Exception) {
                say("Erro ao procurar: ${e.message}")
                emptyList()
            } finally {
                lock.release()
            }
            found.clear()
            found.addAll(list)
            searching = false
            if (list.isEmpty()) say("Nenhuma TV encontrada. Ela está ligada e no mesmo Wi‑Fi?")
        }
    }

    fun choose(dev: TvDevice) {
        val changed = dev.host != tvIp
        val edit = prefs.edit().putString("name", dev.name).putString("ip", dev.host)
            .putString("location", dev.location)
        if (changed) edit.remove("key").remove("mac")
        edit.apply()
        tvName = dev.name
        tvIp = dev.host
        renderer = Renderer(dev)
        found.clear()
        if (changed) {
            webos?.close()
            webos = null
            remoteConnected = false
        }
        say("TV escolhida: ${dev.name}")
    }

    private suspend fun ensureRenderer(): Renderer {
        renderer?.let { return it }
        val r = withContext(Dispatchers.IO) {
            prefs.getString("location", null)?.let { loc -> runCatching { Dlna.describe(loc) }.getOrNull() }
                ?: Dlna.discover().let { list -> list.firstOrNull { it.host == tvIp } ?: list.firstOrNull() }
        } ?: throw TvException("Nenhuma TV encontrada. Toque em “Procurar TV”.")
        if (tvIp == null) choose(r)
        return Renderer(r).also { renderer = it }
    }

    // ================================================================ vídeos do celular
    fun loadVideos() {
        viewModelScope.launch {
            val list = withContext(Dispatchers.IO) {
                val out = mutableListOf<Video>()
                val proj = arrayOf(
                    MediaStore.Video.Media._ID, MediaStore.Video.Media.DISPLAY_NAME, MediaStore.Video.Media.SIZE,
                    MediaStore.Video.Media.DURATION, MediaStore.Video.Media.MIME_TYPE,
                    MediaStore.Video.Media.BUCKET_DISPLAY_NAME,
                )
                runCatching {
                    ctx.contentResolver.query(
                        MediaStore.Video.Media.EXTERNAL_CONTENT_URI, proj, null, null,
                        "${MediaStore.Video.Media.DATE_ADDED} DESC",
                    )?.use { c ->
                        while (c.moveToNext()) {
                            val id = c.getLong(0)
                            out += Video(
                                uri = ContentUris.withAppendedId(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, id),
                                name = c.getString(1) ?: "vídeo",
                                size = c.getLong(2),
                                durationMs = c.getLong(3),
                                mime = c.getString(4) ?: "video/mp4",
                                folder = c.getString(5) ?: "",
                            )
                        }
                    }
                }
                out
            }
            videos.clear()
            videos.addAll(list)
        }
    }

    /** Vídeo escolhido pelo seletor de arquivos ou compartilhado por outro app. */
    fun playUri(uri: Uri) {
        viewModelScope.launch {
            val v = withContext(Dispatchers.IO) {
                var name = "vídeo"
                var size = -1L
                runCatching {
                    ctx.contentResolver.query(uri, null, null, null, null)?.use { c ->
                        if (c.moveToFirst()) {
                            c.getColumnIndex(OpenableColumns.DISPLAY_NAME).takeIf { it >= 0 }?.let { name = c.getString(it) ?: name }
                            c.getColumnIndex(OpenableColumns.SIZE).takeIf { it >= 0 }?.let { size = c.getLong(it) }
                        }
                    }
                }
                val mime = ctx.contentResolver.getType(uri)?.takeIf { it.startsWith("video/") } ?: mimeFor(name)
                Video(uri, name, size, 0, mime, "")
            }
            play(v)
        }
    }

    private fun mimeFor(name: String): String = when (name.substringAfterLast('.', "").lowercase()) {
        "mkv" -> "video/x-matroska"
        "avi" -> "video/avi"
        "mov" -> "video/quicktime"
        "webm" -> "video/webm"
        "ts" -> "video/mp2t"
        "wmv" -> "video/x-ms-wmv"
        "mpg", "mpeg" -> "video/mpeg"
        else -> "video/mp4"
    }

    // ================================================================ tocar na TV
    fun play(v: Video) {
        viewModelScope.launch {
            val title = v.name.substringBeforeLast('.')
            say("Enviando “$title” para a TV…")
            try {
                val r = ensureRenderer()
                // MKV: algumas TVs só aceitam o tipo exato que anunciam
                val mime = if (v.mime == "video/x-mkv" || v.name.endsWith(".mkv", true)) "video/x-matroska" else v.mime
                StreamService.start(ctx, title)
                withContext(Dispatchers.IO) {
                    val url = server.urlFor(v.uri, mime, v.name, r.device.host)
                    r.playUrl(url, title, mime, v.size.takeIf { it > 0 })
                }
                nowPlaying = title
                playerState = "TRANSITIONING"
                position = 0
                duration = (v.durationMs / 1000).toInt()
                startPolling()
            } catch (e: Exception) {
                StreamService.stop(ctx)
                renderer = null
                say("Não deu para tocar: ${e.message}")
            }
        }
    }

    private fun startPolling() {
        pollJob?.cancel()
        pollJob = viewModelScope.launch {
            var seenPlaying = false
            var failures = 0
            while (isActive && nowPlaying != null) {
                val r = renderer ?: break
                val st = withContext(Dispatchers.IO) { runCatching { r.state() }.getOrNull() }
                if (st == null) {
                    if (++failures > 10) { closePlayer(); break }
                } else {
                    failures = 0
                    if (st.state == "PLAYING") seenPlaying = true
                    if (seenPlaying && (st.state == "STOPPED" || st.state == "NO_MEDIA_PRESENT")) {
                        closePlayer()
                        break
                    }
                    playerState = st.state
                    if (st.duration > 0) duration = st.duration
                    if (!seeking) position = st.position
                }
                delay(1000)
            }
        }
    }

    private fun closePlayer() {
        nowPlaying = null
        StreamService.stop(ctx)
    }

    private fun onRenderer(block: (Renderer) -> Unit) {
        val r = renderer ?: return
        viewModelScope.launch(Dispatchers.IO) {
            runCatching { block(r) }.onFailure { withContext(Dispatchers.Main) { say("TV: ${it.message}") } }
        }
    }

    fun togglePause() {
        val pausing = playerState != "PAUSED_PLAYBACK"
        playerState = if (pausing) "PAUSED_PLAYBACK" else "PLAYING"
        onRenderer { if (pausing) it.pause() else it.play() }
    }

    fun skip(delta: Int) {
        val target = (position + delta).coerceIn(0, if (duration > 0) duration else Int.MAX_VALUE)
        position = target
        onRenderer { it.seek(target) }
    }

    fun seekTo(seconds: Int) {
        position = seconds
        seeking = false
        onRenderer { it.seek(seconds) }
    }

    fun stopPlayback() {
        closePlayer()
        onRenderer { it.stop() }
    }

    // ================================================================ controle remoto (LG webOS)
    fun connectRemote(silent: Boolean = false) {
        val ip = tvIp ?: run { if (!silent) say("Escolha a TV primeiro"); return }
        if (pairing) return
        pairing = !paired
        viewModelScope.launch {
            val tv = WebOs(ip, prefs.getString("key", null))
            tv.onPrompt = { viewModelScope.launch { say("Aceite o pedido que apareceu na tela da TV") } }
            tv.onDisconnect = { viewModelScope.launch { remoteConnected = false } }
            try {
                val key = tv.connect()
                webos?.close()
                webos = tv
                remoteConnected = true
                val edit = prefs.edit().putString("key", key)
                if (prefs.getString("mac", null) == null) tv.macAddress()?.let { edit.putString("mac", it) }
                if (tvName == null || tvName == ip) tv.modelName()?.let { tvName = "LG $it"; edit.putString("name", tvName) }
                edit.apply()
                if (!silent) say("Controle conectado!")
                loadLists()
            } catch (e: Exception) {
                remoteConnected = false
                if (!silent) say(e.message ?: "Erro ao conectar")
            } finally {
                pairing = false
            }
        }
    }

    fun forgetRemote() {
        webos?.close()
        webos = null
        remoteConnected = false
        prefs.edit().remove("key").apply()
    }

    private fun loadLists() {
        val tv = webos ?: return
        viewModelScope.launch {
            runCatching { tv.apps() }.getOrNull()?.let { apps.clear(); apps.addAll(it) }
            runCatching { tv.inputs() }.getOrNull()?.let { inputs.clear(); inputs.addAll(it) }
            runCatching { tv.getVolume() }.getOrNull()?.let { volume = it }
        }
    }

    /** Executa um comando na TV, reconectando uma vez se a conexão tiver caído. */
    fun tv(refreshVolume: Boolean = false, ok: String? = null, block: suspend (WebOs) -> Unit) {
        viewModelScope.launch {
            try {
                var tv = webos
                if (tv == null || !tv.connected) {
                    val ip = tvIp ?: throw TvException("Escolha a TV primeiro")
                    tv = WebOs(ip, prefs.getString("key", null) ?: throw TvException("Conecte o controle primeiro"))
                    tv.onDisconnect = { viewModelScope.launch { remoteConnected = false } }
                    tv.connect(15_000)
                    webos = tv
                    remoteConnected = true
                }
                block(tv)
                if (refreshVolume) volume = tv.getVolume()
                ok?.let { say(it) }
            } catch (e: Exception) {
                say(e.message ?: "Erro")
            }
        }
    }

    fun button(name: String) = tv { it.button(name) }

    fun powerOn() {
        val mac = prefs.getString("mac", null)
        val ip = tvIp
        if (mac == null || ip == null) {
            say("Não sei o endereço da TV para ligá-la. Conecte o controle com ela ligada uma vez.")
            return
        }
        viewModelScope.launch(Dispatchers.IO) { runCatching { WebOs.wakeOnLan(mac, ip) } }
        say("Sinal enviado. Se não ligar, ative “Ligar via Wi‑Fi” nas configurações da TV.")
        viewModelScope.launch {
            delay(8000)
            connectRemote(silent = true)
        }
    }

    override fun onCleared() {
        webos?.close()
        super.onCleared()
    }
}
