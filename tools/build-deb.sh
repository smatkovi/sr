#!/bin/sh
# Packt SR in ein Harmattan-.deb.
#
#   tools/build-deb.sh            # Fassung aus src/sr
#   tools/build-deb.sh 1.4.1
set -e
cd "$(dirname "$0")/.."

VERSION=${1:-$(sed -n 's/.*=== SR \([0-9.]*\) Starting.*/\1/p' src/sr | head -1)}
[ -n "$VERSION" ] || { echo "Fassung nicht erkannt -- als Argument angeben"; exit 1; }

STAGE=build/stage
DEB=build/sr_${VERSION}_all.deb

rm -rf "$STAGE"
mkdir -p "$STAGE/DEBIAN" "$STAGE/opt/sr/qml" \
         "$STAGE/usr/share/applications" \
         "$STAGE/usr/share/icons/hicolor/80x80/apps"

cp src/sr              "$STAGE/opt/sr/sr"
cp src/stream_proxy.py "$STAGE/opt/sr/stream_proxy.py"
cp qml/main.qml        "$STAGE/opt/sr/qml/main.qml"
cp data/sr.desktop     "$STAGE/usr/share/applications/sr.desktop"
cp icons/sr-80.png     "$STAGE/usr/share/icons/hicolor/80x80/apps/sr.png"
chmod 755 "$STAGE/opt/sr/sr" "$STAGE/opt/sr/stream_proxy.py"

cat > "$STAGE/DEBIAN/control" <<CONTROL
Package: sr
Version: $VERSION
Section: multimedia
Priority: optional
Architecture: all
Maintainer: smatkovi
Replaces: sr (<< $VERSION)
Depends: python, python-pyside.qtcore, python-pyside.qtgui, python-pyside.qtdeclarative, libqtm-multimedia
Description: Sveriges Radio for MeeGo Harmattan
 Listen to Swedish Radio live streams and on-demand content.
 v$VERSION: wget sends a browser user agent -- SR's Akamai answers 403
 to wget's own, which left the app without data and without sound.
XB-Maemo-Display-Name: SR
XB-Maemo-Icon-26: /usr/share/icons/hicolor/80x80/apps/sr.png
CONTROL

# Das alte postinst machte "chmod +x /opt/splay/splay" -- ein Rest aus dem
# Fork, der hier nie existierte. Die Rechte stehen ohnehin schon im tar.
cat > "$STAGE/DEBIAN/postinst" <<'POSTINST'
#!/bin/sh
gtk-update-icon-cache -f /usr/share/icons/hicolor 2>/dev/null || true
exit 0
POSTINST
chmod 755 "$STAGE/DEBIAN/postinst"

python3 tools/mkdeb.py "$STAGE" "$DEB"
echo "fertig: $DEB"
