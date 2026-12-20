"""Controle de TVs LG webOS pela rede (protocolo SSAP sobre WebSocket).

Sem dependências externas: inclui um cliente WebSocket mínimo.
Todas as funções são bloqueantes; chame-as fora da thread da interface.
"""
import base64
import json
import os
import socket
import ssl
import struct
import threading
import urllib.parse

CONFIG_DIR = os.path.expanduser("~/.config/tv-midia")
TV_FILE = os.path.join(CONFIG_DIR, "tv.json")


# --------------------------------------------------------------------------- WebSocket
class WebSocketError(Exception):
    pass


class WebSocket:
    def __init__(self, url, timeout=10):
        u = urllib.parse.urlparse(url)
        secure = u.scheme == "wss"
        port = u.port or (443 if secure else 80)
        sock = socket.create_connection((u.hostname, port), timeout=timeout)
        if secure:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE  # a TV usa certificado autoassinado
            sock = ctx.wrap_socket(sock, server_hostname=u.hostname)
        self.sock = sock
        key = base64.b64encode(os.urandom(16)).decode()
        path = u.path or "/"
        if u.query:
            path += "?" + u.query
        req = (f"GET {path} HTTP/1.1\r\nHost: {u.hostname}:{port}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        sock.sendall(req.encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = sock.recv(1024)
            if not chunk:
                raise WebSocketError("conexão fechada no handshake")
            resp += chunk
        if b" 101 " not in resp.split(b"\r\n", 1)[0]:
            raise WebSocketError("a TV recusou a conexão")
        self._buf = resp.split(b"\r\n\r\n", 1)[1]
        self._send_lock = threading.Lock()

    def _recv_exact(self, n):
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise WebSocketError("conexão fechada")
            self._buf += chunk
        data, self._buf = self._buf[:n], self._buf[n:]
        return data

    def _send_frame(self, opcode, payload):
        header = bytes([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        with self._send_lock:
            self.sock.sendall(header + mask + masked)

    def send(self, text):
        self._send_frame(0x1, text.encode())

    def recv(self):
        message = b""
        while True:
            b1, b2 = self._recv_exact(2)
            fin, opcode = b1 & 0x80, b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._recv_exact(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if b2 & 0x80 else None
            data = self._recv_exact(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if opcode == 0x8:
                raise WebSocketError("a TV fechou a conexão")
            if opcode == 0x9:
                self._send_frame(0xA, data)
                continue
            if opcode == 0xA:
                continue
            message += data
            if fin:
                return message.decode(errors="replace")

    def settimeout(self, t):
        self.sock.settimeout(t)

    def close(self):
        try:
            self._send_frame(0x8, b"")
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


# ------------------------------------------------------------------------ registro
# Manifesto público de pareamento das TVs LG (o mesmo usado por projetos abertos
# como aiowebostv / Home Assistant). Sem ele a TV não libera todas as permissões.
_SIGNATURE = (
    "eyJhbGdvcml0aG0iOiJSU0EtU0hBMjU2Iiwia2V5SWQiOiJ0ZXN0LXNpZ25pbm"
    "ctY2VydCIsInNpZ25hdHVyZVZlcnNpb24iOjF9.hrVRgjCwXVvE2OOSpDZ58hR"
    "+59aFNwYDyjQgKk3auukd7pcegmE2CzPCa0bJ0ZsRAcKkCTJrWo5iDzNhMBWRy"
    "aMOv5zWSrthlf7G128qvIlpMT0YNY+n/FaOHE73uLrS/g7swl3/qH/BGFG2Hu4"
    "RlL48eb3lLKqTt2xKHdCs6Cd4RMfJPYnzgvI4BNrFUKsjkcu+WD4OO2A27Pq1n"
    "50cMchmcaXadJhGrOqH5YmHdOCj5NSHzJYrsW0HPlpuAx/ECMeIZYDh6RMqaFM"
    "2DXzdKX9NmmyqzJ3o/0lkk/N97gfVRLW5hA29yeAwaCViZNCP8iC9aO0q9fQoj"
    "oa7NQnAtw=="
)

_MANIFEST = {
    "appVersion": "1.1",
    "manifestVersion": 1,
    "permissions": [
        "LAUNCH", "LAUNCH_WEBAPP", "APP_TO_APP", "CLOSE", "TEST_OPEN", "TEST_PROTECTED",
        "CONTROL_AUDIO", "CONTROL_DISPLAY", "CONTROL_INPUT_JOYSTICK",
        "CONTROL_INPUT_MEDIA_RECORDING", "CONTROL_INPUT_MEDIA_PLAYBACK", "CONTROL_INPUT_TV",
        "CONTROL_POWER", "CONTROL_TV_SCREEN", "READ_APP_STATUS", "READ_CURRENT_CHANNEL",
        "READ_INPUT_DEVICE_LIST", "READ_NETWORK_STATE", "READ_RUNNING_APPS",
        "READ_TV_CHANNEL_LIST", "WRITE_NOTIFICATION_TOAST", "READ_POWER_STATE",
        "READ_COUNTRY_INFO", "CONTROL_INPUT_TEXT", "CONTROL_MOUSE_AND_KEYBOARD",
        "READ_INSTALLED_APPS", "READ_SETTINGS",
    ],
    "signatures": [{"signature": _SIGNATURE, "signatureVersion": 1}],
    "signed": {
        "appId": "com.lge.test",
        "created": "20140509",
        "localizedAppNames": {"": "LG Remote App", "ko-KR": "리모컨 앱", "zxx-XX": "ЛГ Rэмotэ AПП"},
        "localizedVendorNames": {"": "LG Electronics"},
        "permissions": [
            "TEST_SECURE", "CONTROL_INPUT_TEXT", "CONTROL_MOUSE_AND_KEYBOARD",
            "READ_INSTALLED_APPS", "READ_LGE_SDX", "READ_NOTIFICATIONS", "SEARCH",
            "WRITE_SETTINGS", "WRITE_NOTIFICATION_ALERT", "CONTROL_POWER",
            "READ_CURRENT_CHANNEL", "READ_RUNNING_APPS", "READ_UPDATE_INFO",
            "UPDATE_FROM_REMOTE_APP", "READ_LGE_TV_INPUT_EVENTS", "READ_TV_CURRENT_TIME",
        ],
        "serial": "2f930e2d2cfe083771f68e4fe7bb07",
        "vendorId": "com.lge",
    },
}


# --------------------------------------------------------------------- armazenamento
def load_tv():
    try:
        with open(TV_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_tv(info):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = TV_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(info, f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, TV_FILE)


def forget_tv():
    try:
        os.remove(TV_FILE)
    except OSError:
        pass


def mac_for_ip(ip):
    try:
        with open("/proc/net/arp") as f:
            for line in f.read().splitlines()[1:]:
                cols = line.split()
                if cols and cols[0] == ip and cols[3] != "00:00:00:00:00:00":
                    return cols[3]
    except OSError:
        pass
    return None


def wake_on_lan(mac, ip=None):
    """Liga a TV (precisa de “Ligar via Wi‑Fi/LAN” ativado nas configurações da TV)."""
    raw = bytes.fromhex(mac.replace(":", "").replace("-", ""))
    packet = b"\xff" * 6 + raw * 16
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    targets = ["255.255.255.255"]
    if ip:
        targets.append(".".join(ip.split(".")[:3] + ["255"]))
    for _ in range(3):
        for t in targets:
            for port in (9, 7):
                try:
                    s.sendto(packet, (t, port))
                except OSError:
                    pass
    s.close()


# ------------------------------------------------------------------------ cliente
class TVError(Exception):
    pass


class WebOSTV:
    """Conexão com uma TV LG webOS."""

    def __init__(self, ip, client_key=None):
        self.ip = ip
        self.client_key = client_key
        self.ws = None
        self.pointer = None
        self._id = 0
        self._lock = threading.RLock()

    # -- conexão
    def connect(self, on_prompt=None, timeout=60):
        """Conecta e registra. Na primeira vez a TV mostra um pedido de permissão.

        Retorna a client-key (guarde para não precisar aceitar de novo)."""
        with self._lock:
            self.close()
            last = None
            for url in (f"ws://{self.ip}:3000/", f"wss://{self.ip}:3001/"):
                try:
                    self.ws = WebSocket(url, timeout=5)
                    break
                except (OSError, WebSocketError) as e:
                    last = e
            if not self.ws:
                raise TVError(f"Não consegui conectar na TV ({last}). Ela está ligada?")
            payload = {"forcePairing": False, "pairingType": "PROMPT", "manifest": _MANIFEST}
            if self.client_key:
                payload["client-key"] = self.client_key
            self.ws.send(json.dumps({"type": "register", "id": "register_0", "payload": payload}))
            self.ws.settimeout(timeout)
            while True:
                try:
                    msg = json.loads(self.ws.recv())
                except socket.timeout:
                    self.close()
                    raise TVError("O pedido na TV não foi aceito a tempo")
                if msg.get("type") == "registered":
                    self.client_key = msg["payload"]["client-key"]
                    self.ws.settimeout(8)
                    return self.client_key
                if msg.get("type") == "response" and msg.get("payload", {}).get("pairingType") == "PROMPT":
                    if on_prompt:
                        on_prompt()
                    continue
                if msg.get("type") == "error":
                    self.close()
                    raise TVError("A TV recusou o pareamento: " + str(msg.get("error")))

    @property
    def connected(self):
        return self.ws is not None

    def close(self):
        for w in (self.pointer, self.ws):
            if w:
                w.close()
        self.pointer = None
        self.ws = None

    # -- requisições
    def request(self, uri, payload=None):
        with self._lock:
            if not self.ws:
                raise TVError("TV desconectada")
            self._id += 1
            rid = f"req_{self._id}"
            msg = {"type": "request", "id": rid, "uri": uri}
            if payload is not None:
                msg["payload"] = payload
            try:
                self.ws.send(json.dumps(msg))
                while True:
                    resp = json.loads(self.ws.recv())
                    if resp.get("id") != rid:
                        continue
                    if resp.get("type") == "error":
                        raise TVError(resp.get("error", "erro"))
                    return resp.get("payload", {})
            except (OSError, WebSocketError) as e:
                self.close()
                raise TVError(f"Conexão com a TV caiu ({e})")

    # -- botões do controle remoto
    def button(self, name):
        with self._lock:
            for attempt in (1, 2):
                if not self.pointer:
                    path = self.request("ssap://com.webos.service.networkinput/getPointerInputSocket")["socketPath"]
                    self.pointer = WebSocket(path, timeout=5)
                try:
                    self.pointer.send(f"type:button\nname:{name}\n\n")
                    return
                except (OSError, WebSocketError):
                    self.pointer.close()
                    self.pointer = None
                    if attempt == 2:
                        raise TVError("Não consegui enviar o botão")

    # -- atalhos
    def volume_up(self):
        return self.request("ssap://audio/volumeUp")

    def volume_down(self):
        return self.request("ssap://audio/volumeDown")

    def get_volume(self):
        p = self.request("ssap://audio/getVolume")
        vs = p.get("volumeStatus", p)
        return vs.get("volume"), vs.get("muteStatus", p.get("muted", False))

    def set_volume(self, v):
        return self.request("ssap://audio/setVolume", {"volume": int(v)})

    def set_mute(self, mute):
        return self.request("ssap://audio/setMute", {"mute": bool(mute)})

    def channel_up(self):
        return self.request("ssap://tv/channelUp")

    def channel_down(self):
        return self.request("ssap://tv/channelDown")

    def power_off(self):
        return self.request("ssap://system/turnOff")

    def toast(self, text):
        return self.request("ssap://system.notifications/createToast", {"message": text})

    def apps(self):
        p = self.request("ssap://com.webos.applicationManager/listLaunchPoints")
        return [(a["id"], a.get("title", a["id"])) for a in p.get("launchPoints", [])]

    def launch(self, app_id):
        return self.request("ssap://system.launcher/launch", {"id": app_id})

    def inputs(self):
        p = self.request("ssap://tv/getExternalInputList")
        return [(d["id"], d.get("label", d["id"])) for d in p.get("devices", [])]

    def set_input(self, input_id):
        return self.request("ssap://tv/switchInput", {"inputId": input_id})

    def foreground_app(self):
        return self.request("ssap://com.webos.applicationManager/getForegroundAppInfo").get("appId")

    def system_info(self):
        return self.request("ssap://system/getSystemInfo")

    def send_text(self, text):
        return self.request("ssap://com.webos.service.ime/insertText", {"text": text, "replace": 0})

    def send_enter(self):
        return self.request("ssap://com.webos.service.ime/sendEnterKey")
