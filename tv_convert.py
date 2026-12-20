"""“Versão leve”: converte vídeos para 720p com bitrate baixo (≈2–3 Mbit/s).

Bom para Wi‑Fi fraco: a TV precisa de bem menos rede e para de travar.
Mantém todas as faixas de áudio, legendas e fontes. As cópias ficam em
~/.local/share/tv-midia/Versões leves (o app também compartilha essa pasta com a TV).
"""
import hashlib
import json
import os
import shutil
import subprocess
import threading

CACHE_DIR = os.path.expanduser("~/.local/share/tv-midia/Versões leves")
AUDIO_COPY = {"aac", "ac3", "eac3", "mp3"}
SUB_COPY = {"ass", "ssa", "subrip", "srt", "hdmv_pgs_subtitle", "dvd_subtitle"}


def _index_file():
    return os.path.join(CACHE_DIR, ".indice.json")


def _load_index():
    try:
        with open(_index_file()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_index(idx):
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(_index_file(), "w") as f:
        json.dump(idx, f, indent=1, ensure_ascii=False)


def _key(src):
    st = os.stat(src)
    return hashlib.sha1(f"{os.path.abspath(src)}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()


def is_light(path):
    return os.path.abspath(path).startswith(CACHE_DIR + os.sep)


def light_path(src):
    """Nome legível na TV: “<nome original> (leve).mkv”."""
    stem = os.path.splitext(os.path.basename(src))[0]
    name = f"{stem} (leve).mkv"
    owner = _load_index().get(name)
    if owner and owner != _key(src):
        name = f"{stem} (leve {_key(src)[:6]}).mkv"
    return os.path.join(CACHE_DIR, name)


def light_version(src):
    """Caminho da versão leve, se já existir e for deste arquivo."""
    try:
        key = _key(src)
    except OSError:
        return None
    for name, k in _load_index().items():
        if k == key and os.path.exists(os.path.join(CACHE_DIR, name)):
            return os.path.join(CACHE_DIR, name)
    return None


def cache_size():
    total = 0
    if os.path.isdir(CACHE_DIR):
        for f in os.listdir(CACHE_DIR):
            if f.startswith("."):
                continue
            try:
                total += os.path.getsize(os.path.join(CACHE_DIR, f))
            except OSError:
                pass
    return total


def clear_cache():
    shutil.rmtree(CACHE_DIR, ignore_errors=True)


def probe(src):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=index,codec_type,codec_name,height,avg_frame_rate",
         "-of", "json", src], capture_output=True, text=True, timeout=60).stdout
    return json.loads(out or "{}")


class Converter:
    """Fila de conversões, uma por vez, em segundo plano."""

    def __init__(self, on_progress=None, on_done=None):
        self.on_progress = on_progress or (lambda src, frac: None)
        self.on_done = on_done or (lambda src, ok, msg: None)
        self.queue = []
        self.current = None
        self.proc = None
        self._lock = threading.Lock()

    def busy(self, src):
        return src == self.current or src in self.queue

    def add(self, src):
        with self._lock:
            if self.busy(src) or light_version(src):
                return False
            self.queue.append(src)
            start = self.current is None
        if start:
            threading.Thread(target=self._worker, daemon=True).start()
        return True

    def cancel_all(self):
        with self._lock:
            self.queue.clear()
            if self.proc:
                self.proc.terminate()

    def _worker(self):
        while True:
            with self._lock:
                if not self.queue:
                    self.current = None
                    return
                self.current = self.queue.pop(0)
            src = self.current
            try:
                ok, msg = self._convert(src)
            except Exception as e:  # noqa: BLE001
                ok, msg = False, str(e)
            self.on_done(src, ok, msg)

    def _convert(self, src):
        info = probe(src)
        duration = float(info.get("format", {}).get("duration") or 0)
        maps, codecs = [], []
        v_done = False
        fps = 0.0
        for s in info.get("streams", []):
            t, c, i = s.get("codec_type"), s.get("codec_name"), s["index"]
            if t == "video" and not v_done and c not in ("mjpeg", "png"):
                maps += ["-map", f"0:{i}"]
                v_done = True
                try:
                    num, den = (s.get("avg_frame_rate") or "0/1").split("/")
                    fps = float(num) / float(den) if float(den) else 0.0
                except ValueError:
                    fps = 0.0
            elif t == "audio":
                maps += ["-map", f"0:{i}"]
            elif t == "subtitle" and c in SUB_COPY:
                maps += ["-map", f"0:{i}"]
            elif t == "attachment":
                maps += ["-map", f"0:{i}"]
        audio_codecs = {s.get("codec_name") for s in info.get("streams", []) if s.get("codec_type") == "audio"}
        acodec = ["-c:a", "copy"] if audio_codecs <= AUDIO_COPY else ["-c:a", "aac", "-b:a", "160k", "-ac", "2"]

        os.makedirs(CACHE_DIR, exist_ok=True)
        dst = light_path(src)
        tmp = dst + ".part"
        cmd = [
            "nice", "-n", "10", "ffmpeg", "-hide_banner", "-nostdin", "-y", "-i", src, *maps,
            "-vf", "scale=-2:'min(720,ih)'", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-maxrate", "3M", "-bufsize", "6M", "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1",
            *acodec, "-c:s", "copy", "-c:t", "copy",
            "-f", "matroska", "-progress", "pipe:1", "-nostats", "-loglevel", "error", tmp,
        ]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        total_frames = fps * duration
        for line in self.proc.stdout:
            # com legendas o ffmpeg não informa o tempo; usa o nº de quadros
            if line.startswith("frame=") and total_frames:
                try:
                    self.on_progress(src, min(int(line.split("=", 1)[1]) / total_frames, 1.0))
                except ValueError:
                    pass
        err = self.proc.stderr.read()
        code = self.proc.wait()
        self.proc = None
        if code != 0:
            try:
                os.remove(tmp)
            except OSError:
                pass
            return False, (err.strip().splitlines() or ["cancelado"])[-1]
        os.replace(tmp, dst)
        idx = _load_index()
        idx[os.path.basename(dst)] = _key(src)
        _save_index(idx)
        return True, dst
