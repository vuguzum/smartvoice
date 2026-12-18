"""Опытный скрипт: окно записи без запроса фокуса, два варианта.

Вариант gtk4: окно GTK4 без декораций, показ без запроса фокуса (нативный Wayland).
Вариант x11: окно override-redirect через XWayland (GDK_BACKEND=x11, GTK3).

Окно показывается по горячей клавише или по таймеру и закрывается само.
Каждое событие печатается с меткой времени и пишется в журнал.

Примеры:
    python tools/probe_overlay.py --variant gtk4 --position corner --duration 5
    python tools/probe_overlay.py --variant x11 --position bottom --duration 5 --log FILE
    python tools/probe_overlay.py --variant x11 --trigger timer --delay 2 --duration 3
"""

import argparse
import math
import os
import select
import signal
import sys
from datetime import datetime
from pathlib import Path

import gi
from evdev import ecodes

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from handy2 import keys  # noqa: E402

WIDTH, HEIGHT = 180, 36
MARGIN = 24
TOP_OFFSET = 48  # отступ сверху больше: над окном находится панель GNOME
PULSE_SECONDS = 1.2
POLL_INTERVAL_MS = 20

# Анимация мигания сделана средствами GTK: привязка cairo в окружении не работает.
CSS = f"""
window.background {{ background: transparent; }}
.overlay {{
    background-color: alpha(#121216, 0.8);
    border-radius: 10px;
}}
.overlay label {{ color: #ff9500; font-weight: 700; font-size: 15px; }}
.dot {{
    min-width: 16px;
    min-height: 16px;
    border-radius: 8px;
    background-color: #ffad33;
    animation: pulse {PULSE_SECONDS}s ease-in-out infinite alternate;
}}
@keyframes pulse {{ from {{ opacity: 0.35; }} to {{ opacity: 1; }} }}
"""


class Report:
    """Печатает строки с меткой времени на экран и в файл журнала."""

    def __init__(self, path):
        self.file = open(path, "a", encoding="utf-8", newline="\n") if path else None

    def __call__(self, text):
        line = f"{datetime.now():%H:%M:%S.%f}"[:-3] + f"  {text}"
        print(line, flush=True)
        if self.file is not None:
            self.file.write(line + "\n")
            self.file.flush()

    def close(self):
        if self.file is not None:
            self.file.close()


def place(position, area):
    """Координаты окна в прямоугольнике основного монитора."""
    if position == "bottom":
        return area.x + (area.width - WIDTH) // 2, area.y + area.height - HEIGHT - MARGIN
    return area.x + area.width - WIDTH - MARGIN, area.y + TOP_OFFSET


class HotkeySource:
    """Слежение за горячей клавишей через evdev внутри главного цикла GLib."""

    def __init__(self, hotkey, on_down, report):
        self.watcher = keys.HotkeyWatcher(hotkey)
        self.on_down = on_down
        self.report = report
        self.devices = []
        self.refresh()

    def refresh(self):
        for device in self.devices:
            device.close()
        self.devices, errors = keys.find_keyboards()
        for device in self.devices:
            self.report(f"читается {device.path} [{device.name}]")
        for path, error in errors:
            self.report(f"устройство {path} не открыто: {error}")

    def close(self):
        for device in self.devices:
            device.close()
        self.devices = []

    def install(self, glib):
        glib.timeout_add(POLL_INTERVAL_MS, self.poll)

    def poll(self):
        # Словарь составляется один раз: после обновления списка устройств
        # старые дескрипторы больше не читаются.
        fds = {device.fileno(): device for device in self.devices}
        try:
            if fds:
                ready, _, _ = select.select(list(fds), [], [], 0)
                for fd in ready:
                    if not self.read(fds[fd]):
                        break
        except OSError as error:
            # Источник обязан вернуть True, иначе GLib снимет его и клавиатура замолчит.
            self.report(f"ошибка опроса устройств: {error}, список устройств обновлён")
            self.refresh()
        return True

    def read(self, device):
        """Возвращает False, если список устройств был обновлён."""
        while True:
            try:
                event = device.read_one()
            except OSError as error:
                self.report(f"ошибка чтения {device.path}: {error}, список устройств обновлён")
                self.refresh()
                return False
            if event is None:
                return True
            if event.type != ecodes.EV_KEY:
                continue
            if self.watcher.handle(event.code, event.value != keys.KEY_UP) == keys.HOTKEY_DOWN:
                self.report(f"горячая клавиша {self.watcher.hotkey} нажата [{device.name}]")
                self.on_down()


def build_content(gtk):
    """Содержимое окна: подпись по центру плашки, мигающий кружок у левого края.

    Подпись и кружок наложены друг на друга (Gtk.Overlay): так подпись стоит
    точно по центру окна, а кружок не сдвигает её.
    """
    plate = gtk.Overlay()
    label = gtk.Label(label="Идёт запись")
    label.set_hexpand(True)
    label.set_vexpand(True)
    label.set_halign(gtk.Align.CENTER)
    # По вертикали элементы центрируются: иначе GTK3 растягивает кружок на всю высоту окна.
    label.set_valign(gtk.Align.CENTER)

    dot = gtk.Box()
    dot.set_size_request(16, 16)
    dot.set_halign(gtk.Align.START)
    dot.set_valign(gtk.Align.CENTER)
    dot.set_margin_start(16)

    for widget, name in ((plate, "overlay"), (dot, "dot")):
        if hasattr(widget, "add_css_class"):
            widget.add_css_class(name)
        else:
            widget.get_style_context().add_class(name)
    if hasattr(plate, "set_child"):
        plate.set_child(label)
    else:
        plate.add(label)
    plate.add_overlay(dot)
    return plate


def load_css(gtk, target, for_screen):
    css = gtk.CssProvider()
    css.load_from_data(CSS.encode())
    priority = gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    if for_screen:
        gtk.StyleContext.add_provider_for_screen(target, css, priority)
    else:
        gtk.StyleContext.add_provider_for_display(target, css, priority)


class Gtk4Overlay:
    """Окно GTK4 без декораций, показ без запроса фокуса.

    В Wayland клиент не может задать положение обычного окна, поэтому ключ
    --position для этого варианта действует только на бэкенде X11.
    """

    def __init__(self, args, report):
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import GLib, Gtk

        self.args = args
        self.glib = GLib
        self.report = report
        GLib.set_prgname("handy2-probe-overlay")

        window = Gtk.Window(title="Handy2 probe overlay")
        window.set_default_size(WIDTH, HEIGHT)
        window.set_decorated(False)
        window.set_resizable(False)
        window.set_focusable(False)
        window.set_icon_name("audio-input-microphone")

        plate = build_content(Gtk)
        # Плашка занимает всё окно: кружок у левого края, подпись по центру.
        plate.set_hexpand(True)
        plate.set_vexpand(True)
        window.set_child(plate)
        load_css(Gtk, window.get_display(), for_screen=False)

        window.connect("map", self.on_map)
        window.connect("notify::is-active", self.on_notify, "is-active")
        window.connect("notify::has-focus", self.on_notify, "has-focus")
        self.window = window

    def on_notify(self, window, _, name):
        value = window.is_active() if name == "is-active" else window.has_focus()
        warning = "  ВНИМАНИЕ: окно получило фокус" if value else ""
        self.report(f"{name}={value}" + warning)

    def on_map(self, window):
        # Размер окно получает после раскладки, поэтому отчёт чуть позже.
        from gi.repository import Gdk

        backend = window.get_display().__gtype__.name
        if "X11" in backend:
            monitor = window.get_display().get_primary_monitor()
            window.move(*place(self.args.position, monitor.get_geometry()))
        self.glib.timeout_add(200, self.report_shown)

    def report_shown(self):
        wayland = "Wayland" in self.window.get_display().__gtype__.name
        who = "положение задаёт композитор, ключ --position не действует" if wayland else "положение задано скриптом"
        self.report(f"окно показано, размер {self.window.get_width()}x{self.window.get_height()}, {who}")
        return False

    def show(self):
        self.window.set_visible(True)

    def hide(self):
        self.window.set_visible(False)


class Gtk3Overlay:
    """Окно override-redirect через XWayland: им не управляет оконный менеджер.

    Окну типа POPUP не нужны указания оконному менеджеру (поверх окон, без
    задач и пейджера, без фокуса): он такое окно не видит.
    """

    def __init__(self, args, report):
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import GLib, Gtk

        self.args = args
        self.glib = GLib
        self.report = report
        Gtk.init([])

        window = Gtk.Window(type=Gtk.WindowType.POPUP)
        window.set_title("Handy2 probe overlay")
        window.set_visual(window.get_screen().get_rgba_visual())
        window.set_app_paintable(True)
        window.set_size_request(WIDTH, HEIGHT)

        # Основной монитор X-экрана XWayland. Если он не помечен как primary,
        # GDK берёт монитор 0, и он может не совпасть с основным в GNOME.
        from gi.repository import Gdk

        area = window.get_display().get_primary_monitor().get_geometry()
        self.x, self.y = place(args.position, area)
        report(f"основной монитор {area.width}x{area.height} в {area.x},{area.y}, окно в {self.x},{self.y}")

        window.add(build_content(Gtk))
        load_css(Gtk, window.get_screen(), for_screen=True)
        window.connect("map", self.on_map)
        self.window = window

    def on_map(self, window):
        gdk_window = window.get_window()
        geometry = gdk_window.get_geometry()
        self.report(f"окно показано, размер {geometry[2]}x{geometry[3]}, положение {geometry[0]},{geometry[1]}")

    def show(self):
        self.window.resize(WIDTH, HEIGHT)
        self.window.move(self.x, self.y)
        self.window.show_all()

    def hide(self):
        self.window.hide()


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Окно записи без запроса фокуса, опытный скрипт")
    parser.add_argument("--variant", choices=("gtk4", "x11"), required=True)
    parser.add_argument("--position", choices=("corner", "bottom"), default="corner")
    parser.add_argument("--trigger", choices=("hotkey", "timer"), default="hotkey")
    parser.add_argument("--delay", type=float, default=5, help="секунды до показа при trigger=timer")
    parser.add_argument("--duration", type=float, default=5, help="секунды, сколько окно видно")
    parser.add_argument("--hotkey", default="ctrl+space")
    parser.add_argument("--count", type=int, default=0, help="сколько раз показать, 0 означает без ограничения")
    parser.add_argument("--log", help="дополнительно писать журнал в файл")
    args = parser.parse_args(argv)
    for name in ("delay", "duration"):
        value = getattr(args, name)
        if not math.isfinite(value) or value < 0:
            parser.error(f"--{name} должно быть конечным неотрицательным числом секунд")
    if args.count < 0:
        parser.error("--count не может быть отрицательным")
    if args.trigger == "timer" and not args.count:
        args.count = 1
    try:
        args.hotkey = keys.as_hotkey(args.hotkey)
    except ValueError as error:
        parser.error(f"{error}. Пример записи: ctrl+space")
    return args


def main(argv=None):
    args = parse_args(argv)

    os.environ["GDK_BACKEND"] = "wayland" if args.variant == "gtk4" else "x11"
    try:
        if args.log:
            Path(args.log).parent.mkdir(parents=True, exist_ok=True)
        report = Report(args.log)
    except OSError as error:
        raise SystemExit(f"Журнал не открыт: {error}")
    report(
        f"# probe_overlay, {datetime.now():%d.%m.%Y %H:%M:%S}, вариант {args.variant}, "
        f"положение {args.position}, показ {args.duration} с, запуск по {args.trigger}"
    )

    overlay_class = Gtk4Overlay if args.variant == "gtk4" else Gtk3Overlay
    overlay = overlay_class(args, report)
    glib = overlay.glib
    loop = glib.MainLoop()
    state = {"shown": 0, "hide_timer": None, "finished": False}
    source = HotkeySource(args.hotkey, None, report) if args.trigger == "hotkey" else None

    def more_to_show():
        return not args.count or state["shown"] < args.count

    def hide_overlay():
        state["hide_timer"] = None
        report("окно скрыто")
        overlay.hide()
        if not more_to_show():
            state["finished"] = True
            glib.idle_add(loop.quit)
        elif args.trigger == "timer":
            # По таймеру показы повторяются с паузой --delay, пока не исчерпан --count.
            glib.timeout_add(int(args.delay * 1000), show)

    def show():
        if state["finished"]:
            return
        state["shown"] += 1
        # Таймер скрытия ставится до показа: окно не должно остаться без таймера.
        if state["hide_timer"] is not None:
            glib.source_remove(state["hide_timer"])
        state["hide_timer"] = glib.timeout_add(int(args.duration * 1000), hide_overlay)
        try:
            overlay.show()
        except Exception as error:  # noqa: BLE001
            report(f"ошибка показа окна: {error!r}")
            hide_overlay()

    if source is not None:
        source.on_down = show
        source.install(glib)
    else:
        glib.timeout_add(int(args.delay * 1000), show)

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: glib.idle_add(loop.quit))
    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    finally:
        if source is not None:
            source.close()
        if state["hide_timer"] is not None:
            glib.source_remove(state["hide_timer"])
        overlay.hide()
        report("скрипт завершён")
        report.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
