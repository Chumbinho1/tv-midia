#!/usr/bin/env python3
"""Mídia na TV — painel para controlar o servidor DLNA (Rygel) que envia vídeos para a TV."""
import configparser
import os
import subprocess
import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

APP_ID = "app.tvmidia.Painel"
SERVICE = "rygel-tv.service"
CONF = os.path.expanduser("~/.config/rygel.conf")
STATE_DIR = os.path.expanduser("~/.local/share/tv-midia")
FIREWALL_FLAG = os.path.join(STATE_DIR, "firewall-liberado")
PORT = 8200
VIDEO_EXT = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".webm", ".ts", ".wmv", ".mpg", ".mpeg"}
MAX_VIDEOS_PER_FOLDER = 300


def run(*cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except Exception as e:  # noqa: BLE001
        return 1, "", str(e)


def xdg_dir(name):
    _, out, _ = run("xdg-user-dir", name)
    return out or os.path.expanduser("~")


PLACEHOLDERS = {
    "@VIDEOS@": "VIDEOS",
    "@DOWNLOAD@": "DOWNLOAD",
    "@MUSIC@": "MUSIC",
    "@PICTURES@": "PICTURES",
}


def resolve_uri(u):
    u = u.strip()
    if u in PLACEHOLDERS:
        return xdg_dir(PLACEHOLDERS[u])
    if u.startswith("file://"):
        return GLib.filename_from_uri(u)[0]
    return os.path.expanduser(u)


def network_info():
    """(interface, ip, subnet) da rota padrão."""
    _, out, _ = run("ip", "-4", "route", "get", "1.1.1.1")
    parts = out.split()
    iface = parts[parts.index("dev") + 1] if "dev" in parts else None
    ip = parts[parts.index("src") + 1] if "src" in parts else None
    subnet = None
    if iface:
        _, out, _ = run("ip", "-4", "-o", "addr", "show", iface)
        for tok in out.split():
            if "/" in tok and tok.split("/")[0] == ip:
                prefix = int(tok.split("/")[1])
                o = [int(x) for x in ip.split(".")]
                n = (o[0] << 24 | o[1] << 16 | o[2] << 8 | o[3]) & (0xFFFFFFFF << (32 - prefix))
                subnet = f"{n >> 24 & 255}.{n >> 16 & 255}.{n >> 8 & 255}.{n & 255}/{prefix}"
    return iface, ip, subnet


def human_size(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


DEFAULT_CONF = """[general]
interface=
port=8200
upnp-enabled=true
enable-transcoding=false
log-level=*:3

[MediaExport]
enabled=true
title=Videos do PC
uris=@VIDEOS@;@DOWNLOAD@
extract-metadata=true
monitor-changes=true

[Tracker3]
enabled=false

[Playbin]
enabled=false
"""


def ensure_setup():
    """Primeira execução: cria a configuração do Rygel e liga o serviço."""
    if not os.path.exists(CONF):
        os.makedirs(os.path.dirname(CONF), exist_ok=True)
        with open(CONF, "w") as f:
            f.write(DEFAULT_CONF)
        run("systemctl", "--user", "daemon-reload")
        run("systemctl", "--user", "enable", "--now", SERVICE)


class Config:
    def __init__(self):
        self.cp = configparser.ConfigParser(interpolation=None, strict=False)
        self.cp.optionxform = str
        self.load()

    def load(self):
        self.cp.read(CONF)
        for s in ("general", "MediaExport"):
            if not self.cp.has_section(s):
                self.cp.add_section(s)

    def save(self):
        with open(CONF, "w") as f:
            self.cp.write(f, space_around_delimiters=False)

    @property
    def folders(self):
        raw = self.cp.get("MediaExport", "uris", fallback="@VIDEOS@;@DOWNLOAD@")
        return [resolve_uri(u) for u in raw.split(";") if u.strip()]

    @folders.setter
    def folders(self, paths):
        self.cp.set("MediaExport", "uris", ";".join(paths))

    @property
    def name(self):
        return self.cp.get("MediaExport", "title", fallback="Videos do PC")

    @name.setter
    def name(self, v):
        self.cp.set("MediaExport", "title", v)

    @property
    def interface(self):
        return self.cp.get("general", "interface", fallback="")

    @interface.setter
    def interface(self, v):
        self.cp.set("general", "interface", v)


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Mídia na TV")
        self.set_default_size(560, 760)
        ensure_setup()
        self.cfg = Config()
        self._busy = False

        self.toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Atualizar lista de vídeos")
        refresh.connect("clicked", lambda *_: self.scan_videos())
        header.pack_end(refresh)
        view.add_top_bar(header)
        self.toasts.set_child(view)
        self.set_content(self.toasts)

        page = Adw.PreferencesPage()
        view.set_content(page)

        # --- Status ---------------------------------------------------------
        self.status_group = Adw.PreferencesGroup()
        page.add(self.status_group)

        self.status_icon = Gtk.Image(pixel_size=64)
        self.status_title = Gtk.Label(css_classes=["title-1"])
        self.status_sub = Gtk.Label(css_classes=["dim-label"], wrap=True, justify=Gtk.Justification.CENTER)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=18)
        for w in (self.status_icon, self.status_title, self.status_sub):
            box.append(w)
        self.status_group.add(box)

        ctl = Adw.PreferencesGroup(title="Servidor")
        page.add(ctl)

        self.on_row = Adw.SwitchRow(title="Transmitir para a TV", subtitle="Deixa os vídeos visíveis na TV agora")
        self.on_row.connect("notify::active", self.on_toggle)
        ctl.add(self.on_row)

        self.auto_row = Adw.SwitchRow(title="Ligar junto com o computador")
        self.auto_row.connect("notify::active", self.on_autostart)
        ctl.add(self.auto_row)

        self.name_row = Adw.EntryRow(title="Nome que aparece na TV", show_apply_button=True)
        self.name_row.set_text(self.cfg.name)
        self.name_row.connect("apply", self.on_name)
        ctl.add(self.name_row)

        self.fw_row = Adw.ActionRow(title="Firewall")
        self.fw_btn = Gtk.Button(label="Liberar acesso da TV", valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
        self.fw_btn.connect("clicked", self.on_firewall)
        self.fw_row.add_suffix(self.fw_btn)
        ctl.add(self.fw_row)

        # --- Aparelhos conectados -----------------------------------------
        self.dev_group = Adw.PreferencesGroup(
            title="Aparelhos assistindo agora",
            description="TVs e outros aparelhos que estão acessando os vídeos neste momento",
        )
        page.add(self.dev_group)
        self.dev_rows = []

        # --- Pastas ---------------------------------------------------------
        self.folder_group = Adw.PreferencesGroup(title="Pastas compartilhadas")
        add_btn = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Adicionar pasta",
                             css_classes=["flat"], valign=Gtk.Align.CENTER)
        add_btn.connect("clicked", self.on_add_folder)
        self.folder_group.set_header_suffix(add_btn)
        page.add(self.folder_group)
        self.folder_rows = []

        # --- Vídeos ---------------------------------------------------------
        self.video_group = Adw.PreferencesGroup(title="Vídeos disponíveis na TV")
        page.add(self.video_group)
        self.video_rows = []

        # --- Ajuda ----------------------------------------------------------
        help_group = Adw.PreferencesGroup(title="Como assistir na TV LG")
        for i, t in enumerate((
            "Deixe a TV e o computador na mesma rede Wi‑Fi",
            "Na TV, abra o app “Media Player” (ou aperte Input no controle)",
            "Escolha o servidor com o nome acima e navegue até o vídeo",
            "No player da TV, use Opções para trocar áudio e legenda",
        ), 1):
            help_group.add(Adw.ActionRow(title=f"{i}. {t}"))
        page.add(help_group)

        self.check_interface()
        self.render_folders()
        self.refresh_status()
        self.scan_videos()
        GLib.timeout_add_seconds(3, self.periodic)

    # ---------------------------------------------------------------- utils
    def toast(self, msg):
        self.toasts.add_toast(Adw.Toast(title=msg, timeout=3))

    def service_active(self):
        return run("systemctl", "--user", "is-active", SERVICE)[1] == "active"

    def service_enabled(self):
        return run("systemctl", "--user", "is-enabled", SERVICE)[1] == "enabled"

    def restart_if_running(self):
        if self.service_active():
            run("systemctl", "--user", "restart", SERVICE)

    def check_interface(self):
        iface, _, _ = network_info()
        if iface and iface != self.cfg.interface:
            self.cfg.interface = iface
            self.cfg.save()
            self.restart_if_running()

    # --------------------------------------------------------------- status
    def refresh_status(self):
        self._busy = True
        active = self.service_active()
        self.on_row.set_active(active)
        self.auto_row.set_active(self.service_enabled())
        self._busy = False

        _, ip, subnet = network_info()
        if active:
            self.status_icon.set_from_icon_name("video-display-symbolic")
            self.status_icon.set_css_classes(["success"])
            self.status_title.set_label("Transmitindo")
            self.status_sub.set_label(f"Procure “{self.cfg.name}” na sua TV\nEndereço: {ip}:{PORT}" if ip
                                      else "Sem conexão de rede")
        else:
            self.status_icon.set_from_icon_name("media-playback-stop-symbolic")
            self.status_icon.set_css_classes(["dim-label"])
            self.status_title.set_label("Desligado")
            self.status_sub.set_label("Ligue a transmissão para a TV enxergar os vídeos")

        if os.path.exists(FIREWALL_FLAG):
            self.fw_row.set_subtitle(f"Liberado para a rede {open(FIREWALL_FLAG).read().strip()}")
            self.fw_btn.set_label("Liberar de novo")
            self.fw_btn.set_css_classes([])
        else:
            self.fw_row.set_subtitle("A TV não consegue acessar até liberar (pede sua senha)")
        self.refresh_devices(active)

    def refresh_devices(self, active=None):
        if active is None:
            active = self.service_active()
        peers = set()
        if active:
            _, out, _ = run("ss", "-Htn", "state", "established", f"( sport = :{PORT} )")
            _, my_ip, _ = network_info()
            for line in out.splitlines():
                cols = line.split()
                if len(cols) >= 4:
                    peer = cols[-1].rsplit(":", 1)[0].strip("[]")
                    if peer not in ("127.0.0.1", "::1", my_ip):
                        peers.add(peer)
        for r in self.dev_rows:
            self.dev_group.remove(r)
        self.dev_rows = []
        if not peers:
            r = Adw.ActionRow(title="Nenhum aparelho no momento", css_classes=["dim-label"])
            self.dev_rows.append(r)
        for p in sorted(peers):
            self.dev_rows.append(Adw.ActionRow(title=p, subtitle="Conectado", icon_name="video-display-symbolic"))
        for r in self.dev_rows:
            self.dev_group.add(r)

    def periodic(self):
        self.refresh_status()
        return True

    # -------------------------------------------------------------- actions
    def on_toggle(self, row, _p):
        if self._busy:
            return
        verb = "start" if row.get_active() else "stop"
        code, _, err = run("systemctl", "--user", verb, SERVICE)
        if code:
            self.toast(f"Erro: {err}")
        else:
            self.toast("Transmissão ligada" if verb == "start" else "Transmissão desligada")
        self.refresh_status()

    def on_autostart(self, row, _p):
        if self._busy:
            return
        run("systemctl", "--user", "enable" if row.get_active() else "disable", SERVICE)
        self.toast("Vai ligar junto com o computador" if row.get_active() else "Não vai mais ligar sozinho")

    def on_name(self, row):
        name = row.get_text().strip()
        if not name:
            return
        self.cfg.name = name
        self.cfg.save()
        self.restart_if_running()
        self.toast("Nome atualizado — pode levar alguns segundos para mudar na TV")
        self.refresh_status()

    def on_firewall(self, _btn):
        _, _, subnet = network_info()
        if not subnet:
            self.toast("Sem rede — conecte ao Wi‑Fi primeiro")
            return
        script = (f"ufw allow from {subnet} to any port {PORT} proto tcp && "
                  f"ufw allow from {subnet} to any port 1900 proto udp")
        self.fw_btn.set_sensitive(False)

        def work():
            code, _, err = run("pkexec", "/bin/sh", "-c", script)

            def done():
                self.fw_btn.set_sensitive(True)
                if code == 0:
                    os.makedirs(STATE_DIR, exist_ok=True)
                    with open(FIREWALL_FLAG, "w") as f:
                        f.write(subnet)
                    self.toast("Firewall liberado para a TV")
                elif code in (126, 127):
                    self.toast("Cancelado")
                else:
                    self.toast(f"Não foi possível liberar: {err or code}")
                self.refresh_status()
            GLib.idle_add(done)
        threading.Thread(target=work, daemon=True).start()

    # --------------------------------------------------------------- folders
    def render_folders(self):
        for r in self.folder_rows:
            self.folder_group.remove(r)
        self.folder_rows = []
        for path in self.cfg.folders:
            row = Adw.ActionRow(title=os.path.basename(path.rstrip("/")) or path, subtitle=path,
                                icon_name="folder-videos-symbolic")
            open_btn = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Abrir pasta",
                                  css_classes=["flat"], valign=Gtk.Align.CENTER)
            open_btn.connect("clicked", lambda _b, p=path: Gio.AppInfo.launch_default_for_uri(
                GLib.filename_to_uri(p), None))
            rm = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Parar de compartilhar",
                            css_classes=["flat"], valign=Gtk.Align.CENTER)
            rm.connect("clicked", self.on_remove_folder, path)
            row.add_suffix(open_btn)
            row.add_suffix(rm)
            self.folder_group.add(row)
            self.folder_rows.append(row)
        if not self.folder_rows:
            r = Adw.ActionRow(title="Nenhuma pasta — clique em + para adicionar", css_classes=["dim-label"])
            self.folder_group.add(r)
            self.folder_rows.append(r)

    def on_add_folder(self, _btn):
        dlg = Gtk.FileDialog(title="Escolha uma pasta com vídeos")

        def picked(d, res):
            try:
                f = d.select_folder_finish(res)
            except GLib.Error:
                return
            path = f.get_path()
            folders = self.cfg.folders
            if path in folders:
                self.toast("Essa pasta já está compartilhada")
                return
            self.cfg.folders = folders + [path]
            self.cfg.save()
            self.restart_if_running()
            self.render_folders()
            self.scan_videos()
            self.toast(f"Pasta “{os.path.basename(path)}” compartilhada")
        dlg.select_folder(self, None, picked)

    def on_remove_folder(self, _btn, path):
        self.cfg.folders = [p for p in self.cfg.folders if p != path]
        self.cfg.save()
        self.restart_if_running()
        self.render_folders()
        self.scan_videos()
        self.toast(f"“{os.path.basename(path)}” não aparece mais na TV")

    # ---------------------------------------------------------------- videos
    def scan_videos(self):
        folders = self.cfg.folders
        self.video_group.set_description("Procurando vídeos…")

        def work():
            result = []
            for folder in folders:
                vids = []
                for root, dirs, files in os.walk(folder):
                    dirs[:] = [d for d in dirs if not d.startswith(".")]
                    for fn in files:
                        if os.path.splitext(fn)[1].lower() in VIDEO_EXT:
                            full = os.path.join(root, fn)
                            try:
                                size = os.path.getsize(full)
                            except OSError:
                                continue
                            vids.append((os.path.relpath(full, folder), size))
                    if len(vids) >= MAX_VIDEOS_PER_FOLDER:
                        break
                vids.sort()
                result.append((folder, vids))
            GLib.idle_add(self.render_videos, result)
        threading.Thread(target=work, daemon=True).start()

    def render_videos(self, result):
        for r in self.video_rows:
            self.video_group.remove(r)
        self.video_rows = []
        total = 0
        for folder, vids in result:
            total += len(vids)
            exp = Adw.ExpanderRow(title=os.path.basename(folder.rstrip("/")) or folder,
                                  subtitle=f"{len(vids)} vídeo(s)", icon_name="folder-videos-symbolic")
            exp.set_expanded(0 < len(vids) <= 12)
            for rel, size in vids:
                name = os.path.basename(rel)
                sub = os.path.dirname(rel)
                row = Adw.ActionRow(title=GLib.markup_escape_text(name),
                                    subtitle=GLib.markup_escape_text(f"{sub}  ·  {human_size(size)}" if sub
                                                                     else human_size(size)),
                                    icon_name="video-x-generic-symbolic")
                row.set_title_lines(2)
                exp.add_row(row)
            self.video_group.add(exp)
            self.video_rows.append(exp)
        self.video_group.set_description(
            f"{total} vídeo(s) encontrados. Novos arquivos nessas pastas aparecem na TV sozinhos."
            if total else "Nenhum vídeo encontrado nas pastas compartilhadas.")
        return False


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self):
        win = self.get_active_window() or Window(self)
        win.present()


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))
