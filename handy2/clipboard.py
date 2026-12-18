"""Держатель буфера обмена: отдельный процесс через XWayland (раздел D8).

В Wayland буфер обмена живёт, пока работает заполнивший его процесс, поэтому
текст держит отдельный процесс. Через XWayland (`GDK_BACKEND=x11`, GTK3):
GNOME игнорирует буфер от Wayland-процесса без фокуса ввода.

Запускается командой, а не разветвлением процесса приложения: приложение само
работает на GTK, и разветвлять процесс с загруженным GTK ненадёжно.

    python -m handy2.clipboard hold    текст читается из stdin; печатает строку
                                       «ready», когда текст уже в буфере; держит
                                       его час или до смены владельца буфера
    python -m handy2.clipboard read    печатает JSON {"text": ...} или {"text": null}

Модуль вставки (`handy2.paste`) вызывает эти команды через `Clipboard`.
"""

import json
import os
import sys
import time

HOLD_SECONDS = 3600
OWNER_CHANGE_GRACE_MS = 500  # первое событие смены владельца относится к прежнему содержимому
READ_TIMEOUT = 5
MAX_TEXT_BYTES = 10 * 1024 * 1024


def hold(text):
    os.environ["GDK_BACKEND"] = "x11"
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk

    clipboard = Gtk.Clipboard.get_default(Gdk.Display.get_default())
    clipboard.set_text(text, -1)
    for _ in range(5):
        GLib.MainContext.default().iteration(False)
    sys.stdout.write("ready\n")
    sys.stdout.flush()
    # После готовности журнал и ошибки держателя уходят в никуда: канал занят ответом.
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)
    os.dup2(devnull, 2)
    # Первое событие смены владельца относится к прежнему содержимому буфера,
    # поэтому слежение включается через короткую паузу после записи.
    GLib.timeout_add(OWNER_CHANGE_GRACE_MS, _watch_owner_change, Gtk, clipboard)
    GLib.timeout_add_seconds(HOLD_SECONDS, Gtk.main_quit)
    Gtk.main()


def _watch_owner_change(gtk, clipboard):
    clipboard.connect("owner-change", lambda *_: gtk.main_quit())
    return False


def read():
    os.environ["GDK_BACKEND"] = "x11"
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk

    clipboard = Gtk.Clipboard.get_default(Gdk.Display.get_default())
    answer = []
    clipboard.request_text(lambda clipboard, text: answer.append(text))
    deadline = time.monotonic() + READ_TIMEOUT
    while not answer and time.monotonic() < deadline:  # ответ приходит от владельца буфера
        GLib.MainContext.default().iteration(False)
        time.sleep(0.01)
    sys.stdout.write(json.dumps({"text": answer[0] if answer else None}, ensure_ascii=False))
    sys.stdout.flush()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["hold"]:
        data = sys.stdin.buffer.read(MAX_TEXT_BYTES + 1)
        if len(data) > MAX_TEXT_BYTES:
            return 2
        hold(data.decode("utf-8", "replace"))
        return 0
    if argv == ["read"]:
        read()
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
