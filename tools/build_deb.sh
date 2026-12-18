#!/bin/sh
# Собирает пакет Debian smart-voice_<версия>_amd64.deb в dist/.
#
#   tools/build_deb.sh
#
# Исходники проекта могут лежать на файловой системе без бита выполнения
# (например NTFS), поэтому пакет собирается во временном каталоге в /tmp.
# Библиотека whisper.cpp с Vulkan берётся из $HANDY2_LIB_DIR; без неё ищется в
# ~/.local/lib/smart-voice/lib, а пока данные не перенесены, в ~/.local/lib/handy2/lib.
set -eu

PROJECT=$(cd "$(dirname "$0")/.." && pwd)
VERSION=$(cd "$PROJECT" && python3 -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')
LIB_DIR=${HANDY2_LIB_DIR:-}
if [ -z "$LIB_DIR" ]; then
    for candidate in "$HOME/.local/lib/smart-voice/lib" "$HOME/.local/lib/handy2/lib"; do
        if [ -e "$candidate/libwhisper.so.1" ]; then
            LIB_DIR=$candidate
        fi
    done
fi
MAINTAINER=${HANDY2_MAINTAINER:-Alexander Kazantsev <akazant@gmail.com>}
ARCH=amd64
NAME=smart-voice
LIBRARIES="libggml-base.so.0 libggml-cpu.so.0 libggml-vulkan.so.0 libggml.so.0 libwhisper.so.1"

for library in $LIBRARIES; do
    if [ ! -e "$LIB_DIR/$library" ]; then
        echo "нет библиотеки $LIB_DIR/$library" >&2
        exit 1
    fi
done

WORK=$(mktemp -d /tmp/smart-voice-deb.XXXXXX)
trap 'rm -rf "$WORK"' EXIT
PKG=$WORK/$NAME
DEBIAN=$PKG/DEBIAN
SHARE=$PKG/usr/lib/$NAME

umask 022
mkdir -p "$DEBIAN" "$PKG/usr/bin" "$SHARE/lib" "$PKG/usr/share/applications" \
    "$PKG/usr/share/icons/hicolor/scalable/apps" "$PKG/usr/share/doc/$NAME"

cp -r "$PROJECT/handy2" "$SHARE/handy2"
find "$SHARE" -name __pycache__ -type d -prune -exec rm -rf {} +
for library in $LIBRARIES; do
    real=$(readlink -f "$LIB_DIR/$library")
    if [ "$real" = "$LIB_DIR/$library" ]; then
        cp "$real" "$SHARE/lib/"  # обычный файл
    else
        cp -P "$LIB_DIR/$library" "$SHARE/lib/"  # символическая ссылка вида libggml.so.0
        cp "$real" "$SHARE/lib/"  # файл версии, на который она указывает
    fi
done
install -m 755 "$PROJECT/packaging/smart-voice" "$PKG/usr/bin/smart-voice"
install -m 755 "$PROJECT/packaging/postinst" "$PROJECT/packaging/postrm" "$DEBIAN/"
install -m 644 "$PROJECT/packaging/smart-voice.desktop" "$PKG/usr/share/applications/smart-voice.desktop"
install -m 644 "$PROJECT/handy2/data/smart-voice.svg" "$PKG/usr/share/icons/hicolor/scalable/apps/smart-voice.svg"
install -m 644 "$PROJECT/README.md" "$PROJECT/README.en.md" "$PKG/usr/share/doc/$NAME/"
# Права исходников зависят от файловой системы проекта (на NTFS они шире): в пакете они единые.
find "$PKG" -type d -exec chmod 755 {} +
find "$PKG" -type f -exec chmod 644 {} +
chmod 755 "$PKG/usr/bin/smart-voice" "$DEBIAN/postinst" "$DEBIAN/postrm"

printf '%s\n' \
    "Package: $NAME" \
    "Version: $VERSION" \
    "Architecture: $ARCH" \
    "Maintainer: $MAINTAINER" \
    "Installed-Size: $(du -sk "$PKG" | cut -f1)" \
    "Depends: python3 (>= 3.14), python3-gi, gir1.2-gtk-3.0, gir1.2-ayatanaappindicator3-0.1, ydotool, libvulkan1, libgomp1, python3-numpy, python3-sounddevice, python3-evdev" \
    "Section: sound" \
    "Priority: optional" \
    "Description: Voice input with a held hotkey" \
    " Push-to-talk voice dictation for Ubuntu with GNOME on Wayland: hold a" \
    " hotkey, say a phrase, release, and the recognised text appears in the" \
    " field where the cursor was. Speech is recognised by the Whisper large v3" \
    " model on the graphics card (Vulkan); the model is downloaded at the" \
    " first start. The ydotool user service must be running." \
    > "$DEBIAN/control"

mkdir -p "$PROJECT/dist"
rm -f "$PROJECT/dist/${NAME}_${VERSION}_${ARCH}.deb"
dpkg-deb --root-owner-group --build "$PKG" "$PROJECT/dist/${NAME}_${VERSION}_${ARCH}.deb"
echo "готово: dist/${NAME}_${VERSION}_${ARCH}.deb"
