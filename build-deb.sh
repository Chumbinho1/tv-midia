#!/bin/sh
# Gera tv-midia_<versão>_all.deb nesta pasta.
set -e
umask 022
VERSION=1.3.0
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(mktemp -d)
chmod 755 "$ROOT"
trap 'rm -rf "$ROOT"' EXIT

install -Dm755 "$HERE/tv_midia.py"                     "$ROOT/usr/share/tv-midia/tv_midia.py"
install -Dm644 "$HERE/tv_remote.py"                    "$ROOT/usr/share/tv-midia/tv_remote.py"
install -Dm644 "$HERE/tv_dlna.py"                      "$ROOT/usr/share/tv-midia/tv_dlna.py"
install -Dm644 "$HERE/tv_convert.py"                   "$ROOT/usr/share/tv-midia/tv_convert.py"
install -Dm644 "$HERE/tv_guard.py"                     "$ROOT/usr/share/tv-midia/tv_guard.py"
install -Dm644 "$HERE/packaging/tv-midia-guard.service" "$ROOT/usr/lib/systemd/user/tv-midia-guard.service"
install -Dm644 "$HERE/packaging/app.tvmidia.Painel.desktop" "$ROOT/usr/share/applications/app.tvmidia.Painel.desktop"
install -Dm644 "$HERE/packaging/icon.svg"              "$ROOT/usr/share/icons/hicolor/scalable/apps/app.tvmidia.Painel.svg"
install -Dm644 "$HERE/packaging/rygel-tv.service"      "$ROOT/usr/lib/systemd/user/rygel-tv.service"
mkdir -p "$ROOT/usr/bin"
printf '#!/bin/sh\nexec /usr/bin/python3 /usr/share/tv-midia/tv_midia.py "$@"\n' > "$ROOT/usr/bin/tv-midia"
chmod 755 "$ROOT/usr/bin/tv-midia"

mkdir -p "$ROOT/DEBIAN"
SIZE=$(du -sk "$ROOT/usr" | cut -f1)
cat > "$ROOT/DEBIAN/control" <<CTRL
Package: tv-midia
Version: $VERSION
Architecture: all
Maintainer: Midia na TV <noreply@localhost>
Installed-Size: $SIZE
Depends: python3, python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, rygel, pkexec, iproute2, xdg-user-dirs, ffmpeg, iw, systemd
Recommends: ufw
Section: video
Priority: optional
Description: Mídia na TV - envie vídeos do PC para a Smart TV
 Painel simples para compartilhar pastas de vídeos (MKV, MP4...) com
 Smart TVs (LG, Samsung, etc.) pela rede usando DLNA (Rygel), tocar um
 vídeo na TV com um clique e controlar TVs LG webOS como um controle remoto.
CTRL
cat > "$ROOT/DEBIAN/postinst" <<'POST'
#!/bin/sh
set -e
umask 022
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t /usr/share/icons/hicolor || true
command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/share/applications || true
POST
chmod 755 "$ROOT/DEBIAN/postinst"

dpkg-deb --root-owner-group --build "$ROOT" "$HERE/tv-midia_${VERSION}_all.deb"
