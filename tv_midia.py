#!/usr/bin/env python3
"""Mídia na TV — painel para controlar o servidor DLNA (Rygel) que envia vídeos para a TV."""
import configparser
import json
import os
import subprocess
import sys
import threading
import urllib.parse

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tv_convert  # noqa: E402
import tv_dlna  # noqa: E402
import tv_remote  # noqa: E402
from tv_dlna import STREAM_PORT  # noqa: E402

APP_ID = "app.tvmidia.Painel"
SERVICE = "rygel-tv.service"
GUARD = "tv-midia-guard.service"
CONF = os.path.expanduser("~/.config/rygel.conf")
STATE_DIR = os.path.expanduser("~/.local/share/tv-midia")
FIREWALL_FLAG = os.path.join(STATE_DIR, "firewall-liberado")
PORT = 8200
VIDEO_EXT = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".webm", ".ts", ".wmv", ".mpg", ".mpeg"}
MAX_VIDEOS_PER_FOLDER = 300
SETTINGS_FILE = os.path.expanduser("~/.config/tv-midia/settings.json")
WIFI_CONF = "/etc/NetworkManager/conf.d/tv-midia-wifi-powersave-off.conf"


def load_settings():
    try:
        with open(SETTINGS_FILE) as f:
            return {"use_light": True, **json.load(f)}
    except (OSError, ValueError):
        return {"use_light": True}


def save_settings(d):
    os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
    with open(SETTINGS_FILE, "w") as f:
        json.dump(d, f, indent=2)


def wifi_status(iface):
    """(economia_ligada, sinal_dBm, taxa_envio) do Wi‑Fi, ou None se não for Wi‑Fi."""
    code, out, _ = run("/usr/sbin/iw", "dev", iface, "get", "power_save")
    if code:
        return None
    ps = "on" in out.lower()
    _, link, _ = run("/usr/sbin/iw", "dev", iface, "link")
    sig = rate = None
    for line in link.splitlines():
        line = line.strip()
        try:
            if line.startswith("signal:"):
                sig = int(line.split()[1])
            elif line.startswith("tx bitrate:"):
                rate = float(line.split()[2])
        except (IndexError, ValueError):
            pass
    return ps, sig, rate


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
        self.set_default_size(580, 820)
        ensure_setup()
        self.cfg = Config()
        self._busy = False

        # estado da TV
        self.tv_info = tv_remote.load_tv() or {}
        self.tv = None                # tv_remote.WebOSTV
        self.renderer = None          # tv_dlna.Renderer
        self.stream_server = None     # tv_dlna.MediaServer
        self.now_playing = None       # título do vídeo enviado
        self._seen_playing = False
        self._polling = False
        self._seek_pending = None
        self._duration = 0
        self.settings = load_settings()
        if not self.settings.get("guard_initialized"):
            run("systemctl", "--user", "daemon-reload")
            if run("systemctl", "--user", "enable", "--now", GUARD)[0] == 0:
                self.settings["guard_initialized"] = True
                save_settings(self.settings)
        self.video_widgets = {}       # caminho -> (linha, botão converter, rótulo de progresso)
        self.converter = tv_convert.Converter(
            on_progress=lambda src, f: GLib.idle_add(self.on_convert_progress, src, f),
            on_done=lambda src, ok, msg: GLib.idle_add(self.on_convert_done, src, ok, msg))

        self.toasts = Adw.ToastOverlay()
        self.view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.stack = Adw.ViewStack()
        switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Atualizar")
        refresh.connect("clicked", lambda *_: (self.scan_videos(), self.refresh_status()))
        header.pack_end(refresh)
        self.view.add_top_bar(header)
        self.view.set_content(self.stack)
        self.view.add_bottom_bar(self.build_player_bar())
        self.view.set_reveal_bottom_bars(False)
        self.toasts.set_child(self.view)
        self.set_content(self.toasts)

        self.stack.add_titled_with_icon(self.build_server_page(), "servidor", "Vídeos", "folder-videos-symbolic")
        self.stack.add_titled_with_icon(self.build_remote_page(), "controle", "Controle", "input-gaming-symbolic")

        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)

        self.check_interface()
        self.render_folders()
        self.refresh_status()
        self.scan_videos()
        self.update_tv_ui()
        if self.tv_info.get("key"):
            self.tv_connect(silent=True)
        GLib.timeout_add_seconds(3, self.periodic)
        GLib.timeout_add(1000, self.poll_player)

    # ================================================================ páginas
    def build_server_page(self):
        page = Adw.PreferencesPage()

        status = Adw.PreferencesGroup()
        self.status_icon = Gtk.Image(pixel_size=64)
        self.status_title = Gtk.Label(css_classes=["title-1"])
        self.status_sub = Gtk.Label(css_classes=["dim-label"], wrap=True, justify=Gtk.Justification.CENTER)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=18)
        for w in (self.status_icon, self.status_title, self.status_sub):
            box.append(w)
        status.add(box)
        page.add(status)

        ctl = Adw.PreferencesGroup(title="Servidor")
        page.add(ctl)
        self.on_row = Adw.SwitchRow(title="Compartilhar vídeos com a TV",
                                    subtitle="Deixa as pastas visíveis no Media Player da TV")
        self.on_row.connect("notify::active", self.on_toggle)
        ctl.add(self.on_row)
        self.auto_row = Adw.SwitchRow(title="Ligar junto com o computador")
        self.auto_row.connect("notify::active", self.on_autostart)
        ctl.add(self.auto_row)
        self.lid_row = Adw.SwitchRow(
            title="Continuar com a tampa fechada",
            subtitle="O notebook não suspende enquanto a TV assiste ou um vídeo converte")
        self.lid_row.connect("notify::active", self.on_lid_toggle)
        ctl.add(self.lid_row)
        self.name_row = Adw.EntryRow(title="Nome que aparece na TV", show_apply_button=True)
        self.name_row.set_text(self.cfg.name)
        self.name_row.connect("apply", self.on_name)
        ctl.add(self.name_row)
        self.fw_row = Adw.ActionRow(title="Firewall")
        self.fw_btn = Gtk.Button(label="Liberar acesso da TV", valign=Gtk.Align.CENTER,
                                 css_classes=["suggested-action"])
        self.fw_btn.connect("clicked", self.on_firewall)
        self.fw_row.add_suffix(self.fw_btn)
        ctl.add(self.fw_row)

        opt = Adw.PreferencesGroup(
            title="Transmissão sem travar",
            description="Para Wi‑Fi fraco: otimize o Wi‑Fi e use a versão leve dos vídeos (botão ⇣ ao lado de cada um)")
        page.add(opt)
        self.wifi_row = Adw.ActionRow(title="Wi‑Fi do computador", icon_name="network-wireless-symbolic")
        self.wifi_btn = Gtk.Button(label="Otimizar", valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
        self.wifi_btn.connect("clicked", self.on_wifi_optimize)
        self.wifi_row.add_suffix(self.wifi_btn)
        opt.add(self.wifi_row)
        self.light_row = Adw.SwitchRow(
            title="Usar versão leve no ▶",
            subtitle="Quando existir, toca a cópia em 720p (≈ 4× menos rede) em vez do original")
        self.light_row.set_active(self.settings.get("use_light", True))
        self.light_row.connect("notify::active", self.on_light_toggle)
        opt.add(self.light_row)
        self.cache_row = Adw.ActionRow(title="Versões leves salvas", icon_name="drive-harddisk-symbolic")
        stop_btn = Gtk.Button(icon_name="process-stop-symbolic", tooltip_text="Cancelar conversões",
                              valign=Gtk.Align.CENTER, css_classes=["flat"])
        stop_btn.connect("clicked", lambda *_: (self.converter.cancel_all(), self.toast("Conversões canceladas")))
        clear_btn = Gtk.Button(label="Apagar", valign=Gtk.Align.CENTER)
        clear_btn.connect("clicked", self.on_clear_light)
        self.cache_row.add_suffix(stop_btn)
        self.cache_row.add_suffix(clear_btn)
        opt.add(self.cache_row)

        self.dev_group = Adw.PreferencesGroup(title="Aparelhos assistindo agora")
        page.add(self.dev_group)
        self.dev_rows = []

        self.folder_group = Adw.PreferencesGroup(title="Pastas compartilhadas")
        add_btn = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Adicionar pasta",
                             css_classes=["flat"], valign=Gtk.Align.CENTER)
        add_btn.connect("clicked", self.on_add_folder)
        self.folder_group.set_header_suffix(add_btn)
        page.add(self.folder_group)
        self.folder_rows = []

        self.video_group = Adw.PreferencesGroup(title="Vídeos")
        page.add(self.video_group)
        self.video_rows = []

        help_group = Adw.PreferencesGroup(title="Duas formas de assistir")
        for t, s in (
            ("Pelo controle da TV", "Na TV, abra o app “Media Player” e escolha o servidor com o nome acima"),
            ("Pelo computador", "Clique em ▶ ao lado de um vídeo: ele começa a tocar na TV na hora"),
        ):
            help_group.add(Adw.ActionRow(title=t, subtitle=s))
        page.add(help_group)
        return page

    def build_remote_page(self):
        page = Adw.PreferencesPage()

        # --- TV escolhida ------------------------------------------------
        self.tv_group = Adw.PreferencesGroup(title="TV")
        page.add(self.tv_group)
        self.tv_row = Adw.ActionRow(icon_name="video-display-symbolic")
        self.tv_connect_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        self.tv_connect_btn.connect("clicked", self.on_tv_connect_clicked)
        self.tv_row.add_suffix(self.tv_connect_btn)
        self.tv_group.add(self.tv_row)

        self.power_row = Adw.ActionRow(title="Energia")
        on_btn = Gtk.Button(label="Ligar", valign=Gtk.Align.CENTER, tooltip_text=(
            "Precisa de “Ligar via Wi‑Fi” ativado na TV (Configurações › Geral › Dispositivos)"))
        on_btn.connect("clicked", self.on_power_on)
        off_btn = Gtk.Button(label="Desligar", valign=Gtk.Align.CENTER, css_classes=["destructive-action"])
        off_btn.connect("clicked", lambda *_: self.tv_cmd(lambda tv: tv.power_off(), "TV desligada"))
        self.power_row.add_suffix(on_btn)
        self.power_row.add_suffix(off_btn)
        self.tv_group.add(self.power_row)

        self.search_group = Adw.PreferencesGroup(
            title="TVs encontradas na rede",
            description="Clique em Conectar e aceite o pedido que aparece na tela da TV (só na primeira vez)")
        page.add(self.search_group)
        self.search_rows = []
        self.manual_row = Adw.EntryRow(title="Ou digite o IP da TV", show_apply_button=True)
        self.manual_row.connect("apply", lambda r: self.pair_with(r.get_text().strip(), None, None))
        self.search_group.add(self.manual_row)

        # --- controle -------------------------------------------------------
        self.remote_widgets = []

        pad_group = Adw.PreferencesGroup(title="Controle remoto",
                                         description="Dica: as setas, Enter e Backspace do teclado também funcionam aqui")
        page.add(pad_group)
        grid = Gtk.Grid(row_spacing=10, column_spacing=10, halign=Gtk.Align.CENTER, margin_top=6, margin_bottom=6)

        def rb(icon=None, label=None, name=None, tip=None, big=False, func=None):
            b = Gtk.Button(tooltip_text=tip)
            if icon:
                b.set_icon_name(icon)
            if label:
                b.set_label(label)
            b.add_css_class("circular")
            if big:
                b.add_css_class("suggested-action")
            b.set_size_request(64 if big else 52, 64 if big else 52)
            b.connect("clicked", lambda *_: func() if func else self.tv_button(name))
            self.remote_widgets.append(b)
            return b

        grid.attach(rb("edit-undo-symbolic", name="BACK", tip="Voltar"), 0, 0, 1, 1)
        grid.attach(rb("go-up-symbolic", name="UP", tip="Cima"), 1, 0, 1, 1)
        grid.attach(rb("go-home-symbolic", name="HOME", tip="Início"), 2, 0, 1, 1)
        grid.attach(rb("pan-start-symbolic", name="LEFT", tip="Esquerda"), 0, 1, 1, 1)
        grid.attach(rb(label="OK", name="ENTER", tip="OK", big=True), 1, 1, 1, 1)
        grid.attach(rb("pan-end-symbolic", name="RIGHT", tip="Direita"), 2, 1, 1, 1)
        grid.attach(rb("emblem-system-symbolic", name="MENU", tip="Configurações da TV"), 0, 2, 1, 1)
        grid.attach(rb("go-down-symbolic", name="DOWN", tip="Baixo"), 1, 2, 1, 1)
        grid.attach(rb("dialog-information-symbolic", name="INFO", tip="Informações"), 2, 2, 1, 1)
        pad_group.add(grid)

        media = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER, margin_top=6)
        for icon, uri, tip in (
            ("media-seek-backward-symbolic", "ssap://media.controls/rewind", "Voltar"),
            ("media-playback-start-symbolic", "ssap://media.controls/play", "Play"),
            ("media-playback-pause-symbolic", "ssap://media.controls/pause", "Pausar"),
            ("media-playback-stop-symbolic", "ssap://media.controls/stop", "Parar"),
            ("media-seek-forward-symbolic", "ssap://media.controls/fastForward", "Avançar"),
        ):
            media.append(rb(icon, tip=tip, func=lambda u=uri: self.tv_cmd(lambda tv: tv.request(u))))
        pad_group.add(media)

        # volume e canais
        vol_group = Adw.PreferencesGroup(title="Som e canais")
        page.add(vol_group)
        self.vol_row = Adw.ActionRow(title="Volume", subtitle="—")
        for icon, tip, fn in (
            ("audio-volume-muted-symbolic", "Mudo", lambda tv: tv.set_mute(not tv.get_volume()[1])),
            ("list-remove-symbolic", "Diminuir", lambda tv: tv.volume_down()),
            ("list-add-symbolic", "Aumentar", lambda tv: tv.volume_up()),
        ):
            b = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER, css_classes=["circular"])
            b.connect("clicked", lambda _b, f=fn: self.tv_cmd(f, refresh_volume=True))
            self.vol_row.add_suffix(b)
            self.remote_widgets.append(b)
        vol_group.add(self.vol_row)
        ch_row = Adw.ActionRow(title="Canal")
        for icon, tip, fn in (
            ("go-down-symbolic", "Canal anterior", lambda tv: tv.channel_down()),
            ("go-up-symbolic", "Próximo canal", lambda tv: tv.channel_up()),
        ):
            b = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER, css_classes=["circular"])
            b.connect("clicked", lambda _b, f=fn: self.tv_cmd(f))
            ch_row.add_suffix(b)
            self.remote_widgets.append(b)
        vol_group.add(ch_row)

        # apps, entradas, texto
        more = Adw.PreferencesGroup(title="Apps e entradas")
        page.add(more)
        self.apps_model = Gtk.StringList()
        self.app_ids = []
        self.apps_row = Adw.ComboRow(title="Abrir app", model=self.apps_model)
        b = Gtk.Button(label="Abrir", valign=Gtk.Align.CENTER)
        b.connect("clicked", self.on_launch_app)
        self.apps_row.add_suffix(b)
        more.add(self.apps_row)
        self.inputs_model = Gtk.StringList()
        self.input_ids = []
        self.inputs_row = Adw.ComboRow(title="Entrada (HDMI…)", model=self.inputs_model)
        b2 = Gtk.Button(label="Trocar", valign=Gtk.Align.CENTER)
        b2.connect("clicked", self.on_set_input)
        self.inputs_row.add_suffix(b2)
        more.add(self.inputs_row)
        self.text_row = Adw.EntryRow(title="Digitar na TV (busca, senha do Wi‑Fi…)", show_apply_button=True)
        self.text_row.connect("apply", self.on_send_text)
        more.add(self.text_row)
        self.toast_row = Adw.EntryRow(title="Mostrar mensagem na tela da TV", show_apply_button=True)
        self.toast_row.connect("apply", self.on_send_toast)
        more.add(self.toast_row)
        self.remote_widgets += [self.apps_row, self.inputs_row, self.text_row, self.toast_row, self.power_row]

        self.remote_groups = [pad_group, vol_group, more]
        return page

    def build_player_bar(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_start=12, margin_end=12,
                      margin_top=8, margin_bottom=8)
        top = Gtk.Box(spacing=8)
        self.np_icon = Gtk.Image(icon_name="video-display-symbolic")
        self.np_title = Gtk.Label(xalign=0, hexpand=True, ellipsize=3)
        self.np_title.add_css_class("heading")
        self.np_state = Gtk.Label(css_classes=["dim-label", "caption"])
        self.np_play = Gtk.Button(icon_name="media-playback-pause-symbolic", css_classes=["circular"],
                                  tooltip_text="Pausar / continuar")
        self.np_play.connect("clicked", self.on_np_toggle)
        back = Gtk.Button(icon_name="media-seek-backward-symbolic", css_classes=["circular", "flat"],
                          tooltip_text="Voltar 10 s")
        back.connect("clicked", lambda *_: self.np_skip(-10))
        fwd = Gtk.Button(icon_name="media-seek-forward-symbolic", css_classes=["circular", "flat"],
                         tooltip_text="Avançar 30 s")
        fwd.connect("clicked", lambda *_: self.np_skip(30))
        stop = Gtk.Button(icon_name="media-playback-stop-symbolic", css_classes=["circular", "flat"],
                          tooltip_text="Parar")
        stop.connect("clicked", self.on_np_stop)
        for w in (self.np_icon, self.np_title, self.np_state, back, self.np_play, fwd, stop):
            top.append(w)
        bottom = Gtk.Box(spacing=8)
        self.np_pos = Gtk.Label(label="0:00:00", css_classes=["caption", "numeric"])
        self.np_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 1)
        self.np_scale.set_hexpand(True)
        self.np_scale.set_draw_value(False)
        self.np_scale.connect("change-value", self.on_np_seek)
        self.np_dur = Gtk.Label(label="0:00:00", css_classes=["caption", "numeric"])
        for w in (self.np_pos, self.np_scale, self.np_dur):
            bottom.append(w)
        bar.append(top)
        bar.append(bottom)
        return bar

    # ================================================================ util
    def toast(self, msg):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(msg), timeout=3))

    def bg(self, fn, done=None, error=None):
        """Roda fn() numa thread; done(resultado) / error(exc) voltam na thread da interface."""
        def work():
            try:
                res = fn()
            except Exception as e:  # noqa: BLE001
                GLib.idle_add(lambda: (error or (lambda ex: self.toast(str(ex))))(e) and False)
                return
            if done:
                GLib.idle_add(lambda: done(res) and False)
        threading.Thread(target=work, daemon=True).start()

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

    def firewall_ok(self):
        try:
            return "8201" in open(FIREWALL_FLAG).read()
        except OSError:
            return False

    # ================================================================ status
    def refresh_status(self):
        self._busy = True
        active = self.service_active()
        self.on_row.set_active(active)
        self.auto_row.set_active(self.service_enabled())
        guard_on = run("systemctl", "--user", "is-active", GUARD)[1] == "active"
        self.lid_row.set_active(guard_on)
        self._busy = False
        if guard_on:
            holding = "Mídia na TV" in run("systemd-inhibit", "--list", "--no-pager")[1]
            self.lid_row.set_subtitle(
                "Agora: segurando a suspensão (pode fechar a tampa)" if holding else
                "Nada transmitindo agora: a tampa funciona normal até a TV começar a assistir")
        else:
            self.lid_row.set_subtitle("Desligado: fechar a tampa suspende e corta a transmissão")

        _, ip, _ = network_info()
        if active:
            self.status_icon.set_from_icon_name("video-display-symbolic")
            self.status_icon.set_css_classes(["success"])
            self.status_title.set_label("Compartilhando")
            self.status_sub.set_label(f"Procure “{self.cfg.name}” no Media Player da TV\nou clique em ▶ num vídeo"
                                      if ip else "Sem conexão de rede")
        else:
            self.status_icon.set_from_icon_name("media-playback-stop-symbolic")
            self.status_icon.set_css_classes(["dim-label"])
            self.status_title.set_label("Desligado")
            self.status_sub.set_label("A TV não vê as pastas, mas o botão ▶ continua funcionando")

        if self.firewall_ok():
            subnet = open(FIREWALL_FLAG).read().split()[0]
            self.fw_row.set_subtitle(f"Liberado para a rede {subnet}")
            self.fw_btn.set_label("Liberar de novo")
            self.fw_btn.set_css_classes([])
        elif os.path.exists(FIREWALL_FLAG):
            self.fw_row.set_subtitle("Falta liberar o botão ▶ “Tocar na TV” (pede sua senha)")
            self.fw_btn.set_label("Atualizar liberação")
            self.fw_btn.set_css_classes(["suggested-action"])
        else:
            self.fw_row.set_subtitle("A TV não consegue acessar até liberar (pede sua senha)")
        self.refresh_optimize()
        self.refresh_devices()

    def refresh_optimize(self):
        iface, _, _ = network_info()
        st = wifi_status(iface) if iface else None
        if st is None:
            self.wifi_row.set_subtitle("Conectado por cabo — ótimo!")
            self.wifi_btn.set_visible(False)
        else:
            ps, sig, rate = st
            quality = ("" if sig is None else
                       f"sinal {'bom' if sig >= -55 else 'regular' if sig >= -67 else 'fraco'} ({sig} dBm)")
            extra = f", {rate:.0f} Mbit/s" if rate else ""
            if ps:
                self.wifi_row.set_subtitle(f"Economia de energia LIGADA: causa travamentos · {quality}{extra}")
                self.wifi_btn.set_visible(True)
            else:
                self.wifi_row.set_subtitle(f"Otimizado · {quality}{extra}")
                self.wifi_btn.set_visible(False)
        size = tv_convert.cache_size()
        self.cache_row.set_subtitle(human_size(size) if size else "Nenhuma ainda — use o botão ⇣ ao lado de um vídeo")

    def refresh_devices(self):
        peers = set()
        _, my_ip, _ = network_info()
        _, out, _ = run("ss", "-Htn", "state", "established", f"( sport = :{PORT} or sport = :{STREAM_PORT} )")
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
            self.dev_rows.append(Adw.ActionRow(title="Nenhum aparelho no momento", css_classes=["dim-label"]))
        for p in sorted(peers):
            name = self.tv_info.get("name") if p == self.tv_info.get("ip") else None
            self.dev_rows.append(Adw.ActionRow(title=name or p, subtitle=f"{p} · assistindo",
                                               icon_name="video-display-symbolic"))
        for r in self.dev_rows:
            self.dev_group.add(r)

    def periodic(self):
        self.refresh_status()
        return True

    # ================================================================ servidor
    def on_toggle(self, row, _p):
        if self._busy:
            return
        verb = "start" if row.get_active() else "stop"
        code, _, err = run("systemctl", "--user", verb, SERVICE)
        self.toast(f"Erro: {err}" if code else ("Compartilhamento ligado" if verb == "start"
                                                else "Compartilhamento desligado"))
        self.refresh_status()

    def on_autostart(self, row, _p):
        if self._busy:
            return
        run("systemctl", "--user", "enable" if row.get_active() else "disable", SERVICE)
        self.toast("Vai ligar junto com o computador" if row.get_active() else "Não vai mais ligar sozinho")

    def on_lid_toggle(self, row, _p):
        if self._busy:
            return
        on = row.get_active()
        code, _, err = run("systemctl", "--user", "enable" if on else "disable", "--now", GUARD)
        if code:
            self.toast(f"Erro: {err}")
        else:
            self.toast("Pode fechar a tampa enquanto a TV assiste" if on
                       else "Fechar a tampa volta a suspender sempre")
        self.refresh_status()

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
                  f"ufw allow from {subnet} to any port {STREAM_PORT} proto tcp && "
                  f"ufw allow from {subnet} to any port 1900 proto udp")
        self.fw_btn.set_sensitive(False)

        def work():
            return run("pkexec", "/bin/sh", "-c", script)

        def done(res):
            code, _, err = res
            self.fw_btn.set_sensitive(True)
            if code == 0:
                os.makedirs(STATE_DIR, exist_ok=True)
                with open(FIREWALL_FLAG, "w") as f:
                    f.write(f"{subnet} {PORT} {STREAM_PORT} 1900\n")
                self.toast("Firewall liberado para a TV")
            elif code in (126, 127):
                self.toast("Cancelado")
            else:
                self.toast(f"Não foi possível liberar: {err or code}")
            self.refresh_status()
        self.bg(work, done)

    # ================================================================ pastas
    def render_folders(self):
        for r in self.folder_rows:
            self.folder_group.remove(r)
        self.folder_rows = []
        for path in self.cfg.folders:
            row = Adw.ActionRow(title=GLib.markup_escape_text(os.path.basename(path.rstrip("/")) or path),
                                subtitle=GLib.markup_escape_text(path), icon_name="folder-videos-symbolic")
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

    # ================================================================ vídeos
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
                            vids.append((full, os.path.relpath(full, folder), size))
                    if len(vids) >= MAX_VIDEOS_PER_FOLDER:
                        break
                vids.sort(key=lambda v: v[1])
                result.append((folder, vids))
            return result
        self.bg(work, self.render_videos)

    def render_videos(self, result):
        for r in self.video_rows:
            self.video_group.remove(r)
        self.video_rows = []
        self.video_widgets = {}
        total = 0
        for folder, vids in result:
            total += len(vids)
            exp = Adw.ExpanderRow(title=GLib.markup_escape_text(os.path.basename(folder.rstrip("/")) or folder),
                                  subtitle=f"{len(vids)} vídeo(s)", icon_name="folder-videos-symbolic")
            exp.set_expanded(0 < len(vids) <= 12)
            if vids and not tv_convert.is_light(vids[0][0]):
                all_btn = Gtk.Button(icon_name="folder-download-symbolic", valign=Gtk.Align.CENTER,
                                     tooltip_text="Criar versão leve de todos desta pasta", css_classes=["flat"])
                all_btn.connect("clicked", lambda _b, vs=vids: self.convert_many([v[0] for v in vs]))
                exp.add_suffix(all_btn)
            for full, rel, size in vids:
                sub = os.path.dirname(rel)
                row = Adw.ActionRow(title=GLib.markup_escape_text(os.path.basename(rel)),
                                    subtitle=GLib.markup_escape_text(f"{sub}  ·  {human_size(size)}" if sub
                                                                     else human_size(size)),
                                    icon_name="video-x-generic-symbolic")
                row.set_title_lines(2)
                play = Gtk.Button(icon_name="media-playback-start-symbolic", tooltip_text="Tocar na TV",
                                  valign=Gtk.Align.CENTER, css_classes=["circular", "suggested-action"])
                play.connect("clicked", lambda _b, p=full: self.play_on_tv(p))
                if not tv_convert.is_light(full):
                    prog = Gtk.Label(css_classes=["caption", "dim-label", "numeric"])
                    conv = Gtk.Button(icon_name="folder-download-symbolic", valign=Gtk.Align.CENTER,
                                      css_classes=["circular", "flat"])
                    conv.connect("clicked", lambda _b, p=full: self.convert_many([p]))
                    row.add_suffix(prog)
                    row.add_suffix(conv)
                    self.video_widgets[full] = (row, conv, prog)
                    self.update_video_row(full)
                row.add_suffix(play)
                exp.add_row(row)
            self.video_group.add(exp)
            self.video_rows.append(exp)
        self.video_group.set_description(
            f"{total} vídeo(s). Clique em ▶ para tocar direto na TV." if total
            else "Nenhum vídeo encontrado nas pastas compartilhadas.")

    # ================================================================ versão leve
    def update_video_row(self, path, frac=None):
        w = self.video_widgets.get(path)
        if not w:
            return
        _row, conv, prog = w
        if self.converter.busy(path):
            conv.set_visible(False)
            prog.set_visible(True)
            prog.set_label(f"convertendo {int(frac * 100)}%" if frac is not None
                           else ("convertendo…" if path == self.converter.current else "na fila"))
        elif tv_convert.light_version(path):
            conv.set_visible(False)
            prog.set_visible(True)
            prog.set_label("✔ versão leve")
        else:
            conv.set_visible(True)
            conv.set_tooltip_text("Criar versão leve (720p): trava muito menos no Wi‑Fi")
            prog.set_visible(False)

    def convert_many(self, paths):
        added = [p for p in paths if self.converter.add(p)]
        for p in paths:
            self.update_video_row(p)
        if added:
            self.toast(f"Convertendo {len(added)} vídeo(s) para a versão leve. Leva uns minutos cada.")
        else:
            self.toast("Esses vídeos já têm versão leve")

    def on_convert_progress(self, src, frac):
        self.update_video_row(src, frac)

    def on_convert_done(self, src, ok, msg):
        name = os.path.splitext(os.path.basename(src))[0]
        if ok:
            self.toast(f"Versão leve pronta: {name}")
            if tv_convert.CACHE_DIR not in self.cfg.folders:
                self.cfg.folders = self.cfg.folders + [tv_convert.CACHE_DIR]
                self.cfg.save()
                self.restart_if_running()
                self.render_folders()
        elif msg != "cancelado":
            self.toast(f"Falha ao converter {name}: {msg}")
        for p in list(self.video_widgets):
            self.update_video_row(p)
        self.refresh_optimize()
        if self.converter.current is None:
            self.scan_videos()

    def on_light_toggle(self, row, _p):
        self.settings["use_light"] = row.get_active()
        save_settings(self.settings)

    def on_clear_light(self, _b):
        dlg = Adw.AlertDialog(heading="Apagar as versões leves?",
                              body="Os vídeos originais não são afetados. Dá para criar de novo quando quiser.")
        dlg.add_response("cancel", "Cancelar")
        dlg.add_response("clear", "Apagar")
        dlg.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)

        def resp(_d, r):
            if r != "clear":
                return
            self.converter.cancel_all()
            tv_convert.clear_cache()
            self.toast("Versões leves apagadas")
            self.refresh_optimize()
            self.scan_videos()
        dlg.connect("response", resp)
        dlg.present(self)

    def on_wifi_optimize(self, _b):
        iface, _, _ = network_info()
        script = (f"printf '[connection]\nwifi.powersave = 2\n' > {WIFI_CONF} && "
                  f"/usr/sbin/iw dev {iface} set power_save off")
        self.wifi_btn.set_sensitive(False)

        def done(res):
            code, _, err = res
            self.wifi_btn.set_sensitive(True)
            if code == 0:
                self.toast("Economia de energia do Wi‑Fi desligada")
            elif code in (126, 127):
                self.toast("Cancelado")
            else:
                self.toast(f"Não deu: {err or code}")
            self.refresh_optimize()
        self.bg(lambda: run("pkexec", "/bin/sh", "-c", script), done)

    # ================================================================ tocar na TV (DLNA)
    def find_renderer(self):
        """Encontra a TV para reprodução (prefere a TV pareada)."""
        if self.renderer:
            return self.renderer
        loc = self.tv_info.get("location")
        if loc:
            try:
                self.renderer = tv_dlna.Renderer(loc)
                return self.renderer
            except Exception:  # noqa: BLE001
                pass
        found = tv_dlna.discover()
        if not found:
            raise tv_dlna.DLNAError("Nenhuma TV encontrada. Ela está ligada e no mesmo Wi‑Fi?")
        ip = self.tv_info.get("ip")
        pick = next((f for f in found if ip and f"//{ip}:" in f[1]), found[0])
        self.renderer = tv_dlna.Renderer(pick[1])
        self.tv_info.setdefault("ip", self.renderer.host)
        self.tv_info.setdefault("name", self.renderer.name)
        self.tv_info["location"] = pick[1]
        tv_remote.save_tv(self.tv_info)
        return self.renderer

    def play_on_tv(self, path):
        title = os.path.splitext(os.path.basename(path))[0]
        light = tv_convert.light_version(path) if self.settings.get("use_light", True) else None
        if light:
            path = light
            title += " (leve)"
        self.toast(f"Enviando “{title}” para a TV…")
        if not self.firewall_ok():
            self.toast("Se a TV não tocar, clique em “Liberar acesso da TV” na aba Vídeos")

        def work():
            r = self.find_renderer()
            if not self.stream_server:
                try:
                    self.stream_server = tv_dlna.MediaServer()
                except OSError as e:
                    raise tv_dlna.DLNAError(f"Porta {STREAM_PORT} ocupada ({e})")
            host_ip = tv_dlna.local_ip_for(r.host)
            url = self.stream_server.url_for(path, host_ip)
            sub_url = None
            srt = os.path.splitext(path)[0] + ".srt"
            if os.path.exists(srt):
                sub_url = self.stream_server.url_for(srt, host_ip)
            ext = os.path.splitext(path)[1].lower()
            r.play_url(url, title, tv_dlna.MIME.get(ext, "video/x-matroska"), os.path.getsize(path), sub_url)
            return r.name

        def done(name):
            self.now_playing = title
            self._seen_playing = False
            self._duration = 0
            self.np_title.set_label(title)
            self.np_state.set_label("Carregando…")
            self.view.set_reveal_bottom_bars(True)
            self.toast(f"Tocando em {name}")

        def error(e):
            self.renderer = None
            self.toast(f"Não deu para tocar: {e}")
        self.bg(work, done, error)

    def poll_player(self):
        if not self.now_playing or not self.renderer or self._polling:
            return True
        self._polling = True
        r = self.renderer

        def done(res):
            self._polling = False
            st, pos, dur = res
            if st == "PLAYING":
                self._seen_playing = True
            if st in ("STOPPED", "NO_MEDIA_PRESENT") and self._seen_playing:
                self.close_player()
                return
            self.np_state.set_label({"PLAYING": "Tocando", "PAUSED_PLAYBACK": "Pausado",
                                     "TRANSITIONING": "Carregando…"}.get(st, st.title()))
            self.np_play.set_icon_name("media-playback-pause-symbolic" if st != "PAUSED_PLAYBACK"
                                       else "media-playback-start-symbolic")
            if dur:
                self._duration = dur
                self.np_scale.set_range(0, dur)
                self.np_dur.set_label(tv_dlna.hms(dur))
            if self._seek_pending is None:
                self.np_scale.set_value(pos)
                self.np_pos.set_label(tv_dlna.hms(pos))

        def error(_e):
            self._polling = False
        self.bg(r.state, done, error)
        return True

    def close_player(self):
        self.now_playing = None
        self.view.set_reveal_bottom_bars(False)

    def on_np_toggle(self, _b):
        r = self.renderer
        if not r:
            return
        pausing = self.np_play.get_icon_name() == "media-playback-pause-symbolic"
        self.np_play.set_icon_name("media-playback-start-symbolic" if pausing else "media-playback-pause-symbolic")
        self.bg(r.pause if pausing else r.play)

    def on_np_stop(self, _b):
        r = self.renderer
        self.close_player()
        if r:
            self.bg(r.stop)

    def np_skip(self, delta):
        r = self.renderer
        if not r:
            return
        target = max(0, min(self.np_scale.get_value() + delta, self._duration or 1e9))
        self.np_scale.set_value(target)
        self.np_pos.set_label(tv_dlna.hms(target))
        self.bg(lambda: r.seek(target))

    def on_np_seek(self, _scale, _scroll, value):
        self.np_pos.set_label(tv_dlna.hms(value))
        first = self._seek_pending is None
        self._seek_pending = value
        if first:
            GLib.timeout_add(500, self._do_seek)
        return False

    def _do_seek(self):
        target, self._seek_pending = self._seek_pending, None
        r = self.renderer
        if r is not None and target is not None:
            self.bg(lambda: r.seek(target))
        return False

    # ================================================================ controle (webOS)
    def update_tv_ui(self):
        paired = bool(self.tv_info.get("key"))
        connected = bool(self.tv and self.tv.connected)
        name = self.tv_info.get("name") or "TV"
        if paired:
            self.tv_row.set_title(GLib.markup_escape_text(name))
            self.tv_row.set_subtitle(f"{self.tv_info.get('ip')} · " + ("conectada" if connected else "desconectada"))
            self.tv_connect_btn.set_label("Reconectar" if not connected else "Esquecer")
            self.tv_connect_btn.set_css_classes(["suggested-action"] if not connected else ["flat"])
        else:
            self.tv_row.set_title("Nenhuma TV conectada")
            self.tv_row.set_subtitle("Procure a TV para usar o controle remoto")
            self.tv_connect_btn.set_label("Procurar TV")
            self.tv_connect_btn.set_css_classes(["suggested-action"])
        self.search_group.set_visible(not paired)
        self.power_row.set_visible(paired)
        for g in self.remote_groups:
            g.set_sensitive(connected)

    def on_tv_connect_clicked(self, _b):
        if not self.tv_info.get("key"):
            self.search_tvs()
        elif self.tv and self.tv.connected:
            dlg = Adw.AlertDialog(heading="Esquecer esta TV?",
                                  body="Para controlar de novo, será preciso aceitar o pedido na TV outra vez.")
            dlg.add_response("cancel", "Cancelar")
            dlg.add_response("forget", "Esquecer")
            dlg.set_response_appearance("forget", Adw.ResponseAppearance.DESTRUCTIVE)
            dlg.connect("response", lambda _d, resp: resp == "forget" and self.forget_tv())
            dlg.present(self)
        else:
            self.tv_connect()

    def forget_tv(self):
        if self.tv:
            self.tv.close()
        self.tv = None
        self.tv_info = {}
        tv_remote.forget_tv()
        self.update_tv_ui()

    def search_tvs(self):
        for r in self.search_rows:
            self.search_group.remove(r)
        self.search_rows = []
        spinner = Adw.ActionRow(title="Procurando TVs…")
        spinner.add_prefix(Adw.Spinner())
        self.search_group.add(spinner)
        self.search_rows.append(spinner)

        def done(found):
            for r in self.search_rows:
                self.search_group.remove(r)
            self.search_rows = []
            if not found:
                r = Adw.ActionRow(title="Nenhuma TV encontrada",
                                  subtitle="Confira se a TV está ligada e no mesmo Wi‑Fi")
                self.search_group.add(r)
                self.search_rows.append(r)
            for name, loc in found:
                ip = urllib.parse.urlparse(loc).hostname
                row = Adw.ActionRow(title=GLib.markup_escape_text(name), subtitle=ip,
                                    icon_name="video-display-symbolic")
                b = Gtk.Button(label="Conectar", valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
                b.connect("clicked", lambda _b, i=ip, n=name, l=loc: self.pair_with(i, n, l))
                row.add_suffix(b)
                self.search_group.add(row)
                self.search_rows.append(row)
        self.bg(tv_dlna.discover, done)

    def pair_with(self, ip, name, location):
        if not ip:
            return
        self.toast("Aceite o pedido que apareceu na tela da TV")
        tv = tv_remote.WebOSTV(ip)

        def work():
            key = tv.connect(timeout=60)
            info = {"ip": ip, "key": key, "name": name or ip, "location": location,
                    "mac": tv_remote.mac_for_ip(ip)}
            try:
                si = tv.system_info()
                if not name and si.get("modelName"):
                    info["name"] = f"LG {si['modelName']}"
            except tv_remote.TVError:
                pass
            return info

        def done(info):
            self.tv = tv
            self.tv_info = info
            tv_remote.save_tv(info)
            self.renderer = None
            self.update_tv_ui()
            self.toast("TV conectada!")
            self.load_tv_lists()
            self.bg(lambda: tv.toast("Mídia na TV conectado ✔"))

        def error(e):
            self.toast(str(e))
        self.bg(work, done, error)

    def tv_connect(self, silent=False):
        info = self.tv_info
        tv = tv_remote.WebOSTV(info["ip"], info.get("key"))

        def work():
            tv.connect(timeout=30)
            return tv

        def done(t):
            self.tv = t
            if t.client_key != info.get("key"):
                info["key"] = t.client_key
                tv_remote.save_tv(info)
            self.update_tv_ui()
            self.load_tv_lists()
            if not silent:
                self.toast("TV conectada")

        def error(e):
            self.update_tv_ui()
            if not silent:
                self.toast(str(e))
        self.bg(work, done, error)

    def _tv_ready(self):
        if self.tv and self.tv.connected:
            return self.tv
        if not self.tv_info.get("key"):
            raise tv_remote.TVError("Conecte a TV primeiro (aba Controle)")
        tv = tv_remote.WebOSTV(self.tv_info["ip"], self.tv_info["key"])
        tv.connect(timeout=15)
        self.tv = tv
        return tv

    def tv_cmd(self, fn, ok_msg=None, refresh_volume=False):
        def work():
            tv = self._tv_ready()
            try:
                fn(tv)
            except tv_remote.TVError:
                tv.close()
                fn(self._tv_ready())
            return tv.get_volume() if refresh_volume else None

        def done(vol):
            self.update_tv_ui()
            if ok_msg:
                self.toast(ok_msg)
            if vol:
                self.show_volume(vol)

        def error(e):
            self.update_tv_ui()
            self.toast(str(e))
        self.bg(work, done, error)

    def show_volume(self, vol):
        level, muted = vol
        self.vol_row.set_subtitle("Mudo" if muted else f"{level}")

    def tv_button(self, name):
        self.tv_cmd(lambda tv: tv.button(name))

    def load_tv_lists(self):
        def work():
            tv = self._tv_ready()
            apps, inputs, vol = [], [], None
            try:
                apps = sorted(tv.apps(), key=lambda a: a[1].lower())
            except tv_remote.TVError:
                pass
            try:
                inputs = tv.inputs()
            except tv_remote.TVError:
                pass
            try:
                vol = tv.get_volume()
            except tv_remote.TVError:
                pass
            return apps, inputs, vol

        def done(res):
            apps, inputs, vol = res
            self.app_ids = [a[0] for a in apps]
            self.apps_model.splice(0, self.apps_model.get_n_items(), [a[1] for a in apps])
            self.input_ids = [i[0] for i in inputs]
            self.inputs_model.splice(0, self.inputs_model.get_n_items(), [i[1] for i in inputs])
            if vol:
                self.show_volume(vol)
        self.bg(work, done, lambda e: None)

    def on_launch_app(self, _b):
        i = self.apps_row.get_selected()
        if 0 <= i < len(self.app_ids):
            app_id = self.app_ids[i]
            self.tv_cmd(lambda tv: tv.launch(app_id))

    def on_set_input(self, _b):
        i = self.inputs_row.get_selected()
        if 0 <= i < len(self.input_ids):
            inp = self.input_ids[i]
            self.tv_cmd(lambda tv: tv.set_input(inp))

    def on_send_text(self, row):
        text = row.get_text()
        row.set_text("")
        self.tv_cmd(lambda tv: (tv.send_text(text), tv.send_enter()))

    def on_send_toast(self, row):
        text = row.get_text().strip()
        row.set_text("")
        if text:
            self.tv_cmd(lambda tv: tv.toast(text), "Mensagem enviada")

    def on_power_on(self, _b):
        mac = self.tv_info.get("mac")
        if not mac:
            self.toast("Não sei o endereço da TV para ligá-la. Conecte com ela ligada uma vez.")
            return
        tv_remote.wake_on_lan(mac, self.tv_info.get("ip"))
        self.toast("Sinal enviado. Se não ligar, ative “Ligar via Wi‑Fi” na TV")
        GLib.timeout_add_seconds(8, lambda: (self.tv_connect(silent=True), False)[1])

    KEYMAP = {
        "Up": "UP", "Down": "DOWN", "Left": "LEFT", "Right": "RIGHT", "Return": "ENTER",
        "KP_Enter": "ENTER", "BackSpace": "BACK", "Escape": "BACK", "Home": "HOME",
    }

    def on_key(self, _ctl, keyval, _code, _state):
        if self.stack.get_visible_child_name() != "controle" or not (self.tv and self.tv.connected):
            return False
        focus = self.get_focus()
        if isinstance(focus, Gtk.Editable) or (focus and focus.get_ancestor(Gtk.Editable)):
            return False
        name = self.KEYMAP.get(Gdk.keyval_name(keyval))
        if not name:
            return False
        self.tv_button(name)
        return True


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self):
        win = self.get_active_window() or Window(self)
        win.present()


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))
