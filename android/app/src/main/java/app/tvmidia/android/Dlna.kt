package app.tvmidia.android

import android.util.Xml
import org.xmlpull.v1.XmlPullParser
import java.io.IOException
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.SocketTimeoutException
import java.net.URL

/** Uma TV (MediaRenderer DLNA) encontrada na rede. */
data class TvDevice(
    val name: String,
    val location: String,
    val host: String,
    val avTransport: String,
    val renderingControl: String?,
)

data class PlayerState(val state: String, val position: Int, val duration: Int)

object Dlna {
    const val AVT = "urn:schemas-upnp-org:service:AVTransport:1"
    const val RC = "urn:schemas-upnp-org:service:RenderingControl:1"
    const val FEATURES = "DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000"

    /** Procura TVs por SSDP. Bloqueante: chame fora da thread principal. */
    fun discover(timeoutMs: Long = 3500): List<TvDevice> {
        val msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n" +
            "MX: 2\r\nST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n\r\n").toByteArray()
        val locations = linkedSetOf<String>()
        DatagramSocket().use { s ->
            s.soTimeout = 500
            val group = InetAddress.getByName("239.255.255.250")
            repeat(3) { s.send(DatagramPacket(msg, msg.size, group, 1900)) }
            val buf = ByteArray(4096)
            val end = System.currentTimeMillis() + timeoutMs
            while (System.currentTimeMillis() < end) {
                val p = DatagramPacket(buf, buf.size)
                try {
                    s.receive(p)
                } catch (e: SocketTimeoutException) {
                    continue
                }
                String(p.data, 0, p.length).split("\r\n").forEach { line ->
                    if (line.lowercase().startsWith("location:")) {
                        locations.add(line.substringAfter(":").trim())
                    }
                }
            }
        }
        return locations.mapNotNull { runCatching { describe(it) }.getOrNull() }
            .distinctBy { it.avTransport }
    }

    /** Lê a descrição do aparelho e encontra os endereços de controle. */
    fun describe(location: String): TvDevice? {
        val conn = URL(location).openConnection() as HttpURLConnection
        conn.connectTimeout = 3000
        conn.readTimeout = 4000
        conn.inputStream.use { input ->
            val parser = Xml.newPullParser()
            parser.setInput(input, null)
            var name: String? = null
            var base: String? = null
            var curType: String? = null
            var curControl: String? = null
            val controls = mutableMapOf<String, String>()
            var tag = ""
            var event = parser.eventType
            while (event != XmlPullParser.END_DOCUMENT) {
                when (event) {
                    XmlPullParser.START_TAG -> {
                        tag = parser.name
                        if (tag == "service") {
                            curType = null
                            curControl = null
                        }
                    }
                    XmlPullParser.TEXT -> {
                        val t = parser.text.trim()
                        if (t.isNotEmpty()) {
                            when (tag) {
                                "friendlyName" -> if (name == null) name = t
                                "URLBase" -> base = t
                                "serviceType" -> curType = t
                                "controlURL" -> curControl = t
                            }
                        }
                    }
                    XmlPullParser.END_TAG -> {
                        val type = curType
                        val control = curControl
                        if (parser.name == "service" && type != null && control != null) {
                            controls[type] = control
                        }
                        tag = ""
                    }
                }
                event = parser.next()
            }
            val baseUrl = URL(base ?: location)
            val avt = controls[AVT] ?: return null
            return TvDevice(
                name = name ?: "TV",
                location = location,
                host = URL(location).host,
                avTransport = URL(baseUrl, avt).toString(),
                renderingControl = controls[RC]?.let { URL(baseUrl, it).toString() },
            )
        }
    }

    fun esc(s: String): String = s.replace("&", "&amp;").replace("<", "&lt;")
        .replace(">", "&gt;").replace("\"", "&quot;")

    fun hms(seconds: Int): String {
        val s = seconds.coerceAtLeast(0)
        return "%d:%02d:%02d".format(s / 3600, s / 60 % 60, s % 60)
    }

    fun parseHms(text: String?): Int {
        if (text.isNullOrBlank()) return 0
        val parts = text.substringBefore(".").split(":").mapNotNull { it.toIntOrNull() }
        return when (parts.size) {
            3 -> parts[0] * 3600 + parts[1] * 60 + parts[2]
            2 -> parts[0] * 60 + parts[1]
            1 -> parts[0]
            else -> 0
        }
    }
}

/** Controla a reprodução numa TV DLNA. Métodos bloqueantes. */
class Renderer(val device: TvDevice) {

    private fun soap(url: String, service: String, action: String, args: Map<String, String> = emptyMap()): String {
        val all = LinkedHashMap<String, String>()
        all["InstanceID"] = "0"
        all.putAll(args)
        val inner = all.entries.joinToString("") { (k, v) -> "<$k>${Dlna.esc(v)}</$k>" }
        val body = "<?xml version=\"1.0\" encoding=\"utf-8\"?>" +
            "<s:Envelope xmlns:s=\"http://schemas.xmlsoap.org/soap/envelope/\" " +
            "s:encodingStyle=\"http://schemas.xmlsoap.org/soap/encoding/\"><s:Body>" +
            "<u:$action xmlns:u=\"$service\">$inner</u:$action></s:Body></s:Envelope>"
        val conn = URL(url).openConnection() as HttpURLConnection
        conn.requestMethod = "POST"
        conn.doOutput = true
        conn.connectTimeout = 4000
        conn.readTimeout = 8000
        conn.setRequestProperty("Content-Type", "text/xml; charset=\"utf-8\"")
        conn.setRequestProperty("SOAPACTION", "\"$service#$action\"")
        conn.outputStream.use { it.write(body.toByteArray()) }
        val code = conn.responseCode
        val stream = if (code < 400) conn.inputStream else conn.errorStream
        val text = stream?.bufferedReader()?.use { it.readText() } ?: ""
        if (code >= 400) {
            val desc = Regex("<errorDescription>([^<]*)").find(text)?.groupValues?.get(1)
            throw IOException("$action: ${desc ?: "erro $code"}")
        }
        return text
    }

    private fun tag(xml: String, name: String): String =
        Regex("<(?:\\w+:)?$name>([^<]*)</").find(xml)?.groupValues?.get(1) ?: ""

    fun playUrl(url: String, title: String, mime: String, size: Long?) {
        val sizeAttr = if (size != null && size > 0) " size=\"$size\"" else ""
        val didl = "<DIDL-Lite xmlns=\"urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/\" " +
            "xmlns:dc=\"http://purl.org/dc/elements/1.1/\" " +
            "xmlns:upnp=\"urn:schemas-upnp-org:metadata-1-0/upnp/\" " +
            "xmlns:dlna=\"urn:schemas-dlna-org:metadata-1-0/\">" +
            "<item id=\"tvmidia-1\" parentID=\"0\" restricted=\"1\">" +
            "<dc:title>${Dlna.esc(title)}</dc:title>" +
            "<upnp:class>object.item.videoItem</upnp:class>" +
            "<res protocolInfo=\"http-get:*:$mime:${Dlna.FEATURES}\"$sizeAttr>${Dlna.esc(url)}</res>" +
            "</item></DIDL-Lite>"
        runCatching { stop() }
        soap(device.avTransport, Dlna.AVT, "SetAVTransportURI",
            mapOf("CurrentURI" to url, "CurrentURIMetaData" to didl))
        play()
    }

    fun play() { soap(device.avTransport, Dlna.AVT, "Play", mapOf("Speed" to "1")) }
    fun pause() { soap(device.avTransport, Dlna.AVT, "Pause") }
    fun stop() { soap(device.avTransport, Dlna.AVT, "Stop") }
    fun seek(seconds: Int) {
        soap(device.avTransport, Dlna.AVT, "Seek", mapOf("Unit" to "REL_TIME", "Target" to Dlna.hms(seconds)))
    }

    fun state(): PlayerState {
        val st = tag(soap(device.avTransport, Dlna.AVT, "GetTransportInfo"), "CurrentTransportState")
        val pos = soap(device.avTransport, Dlna.AVT, "GetPositionInfo")
        return PlayerState(st, Dlna.parseHms(tag(pos, "RelTime")), Dlna.parseHms(tag(pos, "TrackDuration")))
    }
}
