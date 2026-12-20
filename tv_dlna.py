"""“Tocar na TV”: envia um vídeo do PC para uma TV/aparelho DLNA (MediaRenderer).

- discover(): encontra TVs na rede (SSDP)
- MediaServer: servidor HTTP próprio que entrega só os arquivos escolhidos
- Renderer: controla a reprodução na TV (AVTransport / RenderingControl)
"""
import html
import os
import re
import socket
import threading
import time
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STREAM_PORT = 8201

MIME = {
    ".mkv": "video/x-matroska", ".mp4": "video/mp4", ".m4v": "video/mp4", ".avi": "video/avi",
    ".mov": "video/quicktime", ".webm": "video/webm", ".ts": "video/mp2t", ".wmv": "video/x-ms-wmv",
    ".mpg": "video/mpeg", ".mpeg": "video/mpeg", ".srt": "text/srt",
}
DLNA_FEATURES = "DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000"


class DLNAError(Exception):
    pass


# ------------------------------------------------------------------- descoberta
def discover(timeout=3):
    """Lista de (nome, location) dos MediaRenderers encontrados."""
    st = "urn:schemas-upnp-org:device:MediaRenderer:1"
    msg = (f"M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
           f"MX: 2\r\nST: {st}\r\n\r\n").encode()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(0.5)
    for _ in range(2):
        s.sendto(msg, ("239.255.255.250", 1900))
    locations = set()
    end = time.time() + timeout
    while time.time() < end:
        try:
            data, _ = s.recvfrom(4096)
        except socket.timeout:
            continue
        for line in data.decode(errors="ignore").split("\r\n"):
            if line.lower().startswith("location:"):
                locations.add(line.split(":", 1)[1].strip())
    s.close()
    found = []
    for loc in sorted(locations):
        try:
            r = Renderer(loc)
            found.append((r.name, loc))
        except Exception:  # noqa: BLE001
            pass
    return found


def local_ip_for(host):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((host, 9))
        return s.getsockname()[0]
    finally:
        s.close()


# --------------------------------------------------------------- servidor HTTP
class _Handler(BaseHTTPRequestHandler):
    server_version = "TVMidia/1.0 UPnP/1.0 DLNADOC/1.50"

    def log_message(self, *_):
        pass

    def setup(self):
        super().setup()
        # buffer de envio grande: aguenta melhor as oscilações do Wi‑Fi
        try:
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8 * 1024 * 1024)
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass

    def do_HEAD(self):
        self._serve(head=True)

    def do_GET(self):
        self._serve(head=False)

    def _serve(self, head):
        parts = self.path.split("/")
        path = self.server.files.get(parts[2]) if len(parts) > 2 and parts[1] == "v" else None
        if not path or not os.path.isfile(path):
            self.send_error(404)
            return
        size = os.path.getsize(path)
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        partial = False
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    if m.group(2):
                        end = min(int(m.group(2)), size - 1)
                elif m.group(2):
                    start = max(0, size - int(m.group(2)))
                partial = True
            if start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        ext = os.path.splitext(path)[1].lower()
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("transferMode.dlna.org", "Interactive" if ext == ".srt" else "Streaming")
        self.send_header("contentFeatures.dlna.org", DLNA_FEATURES)
        self.send_header("Connection", "close")
        self.end_headers()
        if head:
            return
        remaining = end - start + 1
        try:
            with open(path, "rb", buffering=4 * 1024 * 1024) as f:
                f.seek(start)
                while remaining > 0:
                    chunk = f.read(min(2 * 1024 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass


class MediaServer:
    """Entrega apenas os arquivos registrados, por um link aleatório."""

    def __init__(self, port=STREAM_PORT):
        self.httpd = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.files = {}
        self.port = port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url_for(self, path, host_ip):
        token = uuid.uuid4().hex
        self.httpd.files[token] = path
        name = urllib.parse.quote(os.path.basename(path))
        return f"http://{host_ip}:{self.port}/v/{token}/{name}"


# ----------------------------------------------------------------- controle DLNA
AVT = "urn:schemas-upnp-org:service:AVTransport:1"
RC = "urn:schemas-upnp-org:service:RenderingControl:1"


def _find(el, tag):
    for e in el.iter():
        if e.tag.split("}")[-1] == tag:
            return e
    return None


def hms(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def parse_hms(text):
    try:
        parts = [float(p) for p in (text or "").split(".")[0].split(":")]
        while len(parts) < 3:
            parts.insert(0, 0)
        return int(parts[0] * 3600 + parts[1] * 60 + parts[2])
    except ValueError:
        return 0


class Renderer:
    def __init__(self, location):
        self.location = location
        with urllib.request.urlopen(location, timeout=4) as r:
            root = ET.fromstring(r.read())
        base_el = _find(root, "URLBase")
        base = base_el.text.strip() if base_el is not None and base_el.text else location
        self.name = (_find(root, "friendlyName").text or "TV").strip()
        self.host = urllib.parse.urlparse(location).hostname
        self.control = {}
        for svc in root.iter():
            if svc.tag.split("}")[-1] != "service":
                continue
            st = _find(svc, "serviceType")
            cu = _find(svc, "controlURL")
            if st is not None and cu is not None:
                self.control[st.text.strip()] = urllib.parse.urljoin(base, cu.text.strip())
        if AVT not in self.control:
            raise DLNAError("Esse aparelho não aceita reprodução remota")

    def _soap(self, service, action, args=None):
        args = {"InstanceID": "0", **(args or {})}
        body_args = "".join(f"<{k}>{html.escape(str(v), quote=False)}</{k}>" for k, v in args.items())
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{service}">{body_args}</u:{action}>'
            "</s:Body></s:Envelope>"
        ).encode()
        req = urllib.request.Request(self.control[service], data=body, headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPACTION": f'"{service}#{action}"',
        })
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                root = ET.fromstring(r.read())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="ignore")
            m = re.search(r"<errorDescription>([^<]*)", detail)
            raise DLNAError(f"{action}: {m.group(1) if m else e.code}") from None
        except OSError as e:
            raise DLNAError(f"A TV não respondeu ({e})") from None
        resp = _find(root, f"{action}Response")
        return {c.tag.split("}")[-1]: (c.text or "") for c in resp} if resp is not None else {}

    # -- reprodução
    def play_url(self, url, title, mime, size=None, subtitle_url=None):
        res_attrs = f'protocolInfo="http-get:*:{mime}:{DLNA_FEATURES}"'
        if size:
            res_attrs += f' size="{size}"'
        sub = ""
        if subtitle_url:
            sub = (f'<sec:CaptionInfoEx sec:type="srt">{html.escape(subtitle_url)}</sec:CaptionInfoEx>'
                   f'<res protocolInfo="http-get:*:text/srt:*">{html.escape(subtitle_url)}</res>')
        didl = (
            '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
            'xmlns:dlna="urn:schemas-dlna-org:metadata-1-0/" '
            'xmlns:sec="http://www.sec.co.kr/">'
            '<item id="tvmidia-1" parentID="0" restricted="1">'
            f"<dc:title>{html.escape(title)}</dc:title>"
            "<upnp:class>object.item.videoItem</upnp:class>"
            f"<res {res_attrs}>{html.escape(url)}</res>{sub}"
            "</item></DIDL-Lite>"
        )
        try:
            self._soap(AVT, "Stop")
        except DLNAError:
            pass
        self._soap(AVT, "SetAVTransportURI", {"CurrentURI": url, "CurrentURIMetaData": didl})
        self._soap(AVT, "Play", {"Speed": "1"})

    def play(self):
        self._soap(AVT, "Play", {"Speed": "1"})

    def pause(self):
        self._soap(AVT, "Pause")

    def stop(self):
        self._soap(AVT, "Stop")

    def seek(self, seconds):
        self._soap(AVT, "Seek", {"Unit": "REL_TIME", "Target": hms(seconds)})

    def state(self):
        """(estado, posição_s, duração_s). estado: PLAYING, PAUSED_PLAYBACK, STOPPED, …"""
        st = self._soap(AVT, "GetTransportInfo").get("CurrentTransportState", "")
        pos = self._soap(AVT, "GetPositionInfo")
        return st, parse_hms(pos.get("RelTime")), parse_hms(pos.get("TrackDuration"))

    def get_volume(self):
        """Volume pela DLNA (algumas TVs, como as LG, não permitem: retorna None)."""
        if RC not in self.control:
            return None
        try:
            v = self._soap(RC, "GetVolume", {"Channel": "Master"}).get("CurrentVolume")
        except DLNAError:
            return None
        return int(v) if v and v.isdigit() else None

    def set_volume(self, v):
        if RC in self.control:
            self._soap(RC, "SetVolume", {"Channel": "Master", "DesiredVolume": str(int(v))})
