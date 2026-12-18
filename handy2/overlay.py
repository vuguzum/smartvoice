"""Окно записи: плашка состояния диктовки поверх окон (спецификация recording-overlay).

Вариант `x11` из теста Б: окно override-redirect через XWayland на GTK3. Таким
окном не управляет оконный менеджер: оно не получает фокус ввода, не попадает
в переключатель окон и лежит поверх остальных окон (`docs/check-B.md`).

Окно показывается по свойству `overlay` автомата: «recording» (мигающий
кружок), «transcribing», «error» (текст ошибки), None (закрыто). При вставке
окно закрыто: надпись «Вставляю» убрана по желанию пользователя (17.12.2026).
Состояние «download» (ход скачивания модели) показывает приложение, а не автомат.
Положение «bottom» (низ по центру основного монитора) или «corner» (правый
верхний угол) приходит из настроек.

Логика окна (`Overlay`) отделена от GTK (`Gtk3Window`) и проверяется тестами
с поддельным окном. Окно создаётся при первом показе: если GTK или экран X11
недоступны, ошибка записывается в журнал, а диктовка работает без плашки.

Внешний вид (решение пользователя от 13.12.2026, тест Б): 180x36, скругление
10 пикселей, кружок у левого края, подпись по центру, цвет ярко-оранжевый.
"""

import os

from handy2.i18n import t

WIDTH, HEIGHT = 180, 36
MARGIN = 24
TOP_OFFSET = 48  # отступ сверху больше: над окном находится панель GNOME
MAX_WIDTH = 760  # длинное сообщение ошибки не должно уходить за край экрана
CHAR_WIDTH = 9  # оценка ширины символа подписи в пикселях, шрифт 15 px
PULSE_SECONDS = 1.2
NAME = "Smart Voice"

POSITIONS = ("bottom", "corner")
KINDS = ("recording", "transcribing", "error", "download")
TEXT_KINDS = ("error", "download")  # состояния, у которых показывается переданный текст
DOT = {"recording": "blink", "transcribing": "still", "error": "none", "download": "blink"}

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
}}
.dot.blink {{ animation: pulse {PULSE_SECONDS}s ease-in-out infinite alternate; }}
@keyframes pulse {{ from {{ opacity: 0.35; }} to {{ opacity: 1; }} }}
"""


def place(position, area):
    """Положение левого верхнего угла окна в прямоугольнике основного монитора."""
    if position == "bottom":
        return area.x + (area.width - WIDTH) // 2, area.y + area.height - HEIGHT - MARGIN
    return area.x + area.width - WIDTH - MARGIN, area.y + TOP_OFFSET


def label_for(kind):
    """Подпись состояния на текущем языке."""
    return t("Идёт запись") if kind == "recording" else t("Распознаю")


def width_for(kind, text):
    """Ширина плашки: под сообщение ошибки плашка расширяется до MAX_WIDTH."""
    label = text if kind in TEXT_KINDS else label_for(kind)
    return min(MAX_WIDTH, max(WIDTH, len(label) * CHAR_WIDTH + 72))


class Overlay:
    """Что показано в окне записи. Вызывается из главного цикла."""

    def __init__(self, position="bottom", log=None, window_factory=None):
        if position not in POSITIONS:
            raise ValueError(t("положение окна должно быть одним из: {}", ", ".join(POSITIONS)))
        self._log = log if log is not None else (lambda text: None)
        self._window_factory = window_factory if window_factory is not None else Gtk3Window
        self._window = None  # окно создаётся при первом показе
        self._broken = False  # окно недоступно: диктовка продолжается без плашки
        self.position = position
        self.kind = None  # что показано сейчас: элемент KINDS или None
        self.text = ""

    def show(self, kind, text=""):
        """Показывает состояние kind с текстом text; kind None закрывает окно.

        Отказ GTK записывается в журнал, исключение наружу не идёт: диктовка
        продолжается без плашки.
        """
        if kind is not None and kind not in KINDS:
            raise ValueError(t("неизвестное состояние окна: {}", kind))
        shown_text = text if kind in TEXT_KINDS else ""
        changed = (kind, shown_text) != (self.kind, self.text)
        if not changed:
            return
        if kind is None:
            self._update(None, "")
            if self._window is not None:
                self._guarded(t("скрыть"), lambda window: window.hide())
            return
        self._update(kind, shown_text)
        if self._ensure_window():
            self._guarded(t("показать"), lambda window: window.draw(kind, text))

    def set_position(self, position):
        """Меняет положение; показанное окно сразу переезжает."""
        if position not in POSITIONS:
            raise ValueError(t("положение окна должно быть одним из: {}", ", ".join(POSITIONS)))
        self.position = position
        if self._window is not None and self.kind is not None:
            self._guarded(t("показать"), lambda window: (window.place(position), window.draw(self.kind, self.text)))
        elif self._window is not None:
            self._guarded(t("разместить"), lambda window: window.place(position))

    def close(self):
        """Скрывает окно и освобождает ресурсы GTK."""
        self._update(None, "")
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception as error:  # noqa: BLE001
                self._log(t("окно записи не закрыто: {}", error))
            self._window = None

    @property
    def available(self):
        return not self._broken

    def prepare(self):
        """Создаёт окно заранее. Возвращает False и пишет в журнал, если окно недоступно."""
        return self._ensure_window()

    def _update(self, kind, text):
        self.kind, self.text = kind, text

    def _guarded(self, action, call):
        """Вызывает работу окна; при отказе GTK окно закрывается и ошибка идёт в журнал."""
        try:
            call(self._window)
        except Exception as error:  # noqa: BLE001  окно не должно мешать диктовке
            self._log(t("окно записи недоступно, не удалось {}: {}", t(action), error))
            self._broken = True
            try:
                self._window.destroy()
            except Exception:  # noqa: BLE001
                pass
            self._window = None

    def _ensure_window(self):
        """Готовит окно к показу. Возвращает False, если окно недоступно."""
        if self._broken:
            return False
        if self._window is None:
            try:
                self._window = self._window_factory(log=self._log)
                self._window.place(self.position)
            except Exception as error:  # noqa: BLE001  окно не должно мешать диктовке
                self._log(t("окно записи недоступно: {}", error))
                self._broken = True
                self._window = None
                return False
        return True


class Gtk3Window:
    """Окно override-redirect через XWayland на GTK3.

    Окну типа POPUP не нужны указания оконному менеджеру (поверх окон, без
    задач и пейджера, без фокуса): он такое окно не видит.
    """

    def __init__(self, log=None):
        use_x11_backend()  # выбор бэкенда действует до инициализации GTK
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gtk, Pango

        self._gtk = Gtk
        self._pango = Pango
        self._log = log if log is not None else (lambda text: None)
        Gtk.init([])  # безопасно при повторном вызове

        window = Gtk.Window(type=Gtk.WindowType.POPUP)
        window.set_title(NAME)
        window.set_visual(window.get_screen().get_rgba_visual())
        window.set_app_paintable(True)
        window.set_size_request(WIDTH, HEIGHT)

        self.label = Gtk.Label(label=label_for("recording"))
        self.label.set_hexpand(True)
        self.label.set_vexpand(True)
        self.label.set_halign(Gtk.Align.CENTER)
        # По вертикали элементы центрируются: иначе GTK3 растягивает кружок на всю высоту окна.
        self.label.set_valign(Gtk.Align.CENTER)
        self.label.set_ellipsize(Pango.EllipsizeMode.END)
        self.dot = Gtk.Box()
        self.dot.set_size_request(16, 16)
        self.dot.set_halign(Gtk.Align.START)
        self.dot.set_valign(Gtk.Align.CENTER)
        self.dot.set_margin_start(16)

        # Подпись и кружок наложены друг на друга: подпись стоит точно по центру плашки.
        plate = Gtk.Overlay()
        plate.get_style_context().add_class("overlay")
        plate.add(self.label)
        plate.add_overlay(self.dot)
        self.dot.get_style_context().add_class("dot")
        window.add(plate)

        css = Gtk.CssProvider()
        css.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_screen(window.get_screen(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.window = window
        self.shown = False

    def place(self, position):
        """Считает координаты для положения по основному монитору."""
        # Если основной монитор не помечен как primary, GDK берёт монитор 0,
        # и он может не совпасть с основным в GNOME.
        area = self.window.get_display().get_primary_monitor().get_geometry()
        self.x, self.y = place(position, area)

    def draw(self, kind, text):
        """Обновляет содержимое и показывает окно."""
        label = text if kind in TEXT_KINDS else label_for(kind)
        self.label.set_text(label)
        self.label.set_tooltip_text(text if kind in TEXT_KINDS else "")
        style = self.dot.get_style_context()
        for name in ("blink", "still"):
            style.remove_class(name)
        if DOT[kind] != "none":
            style.add_class(DOT[kind])
        self.dot.set_visible(DOT[kind] != "none")
        width = width_for(kind, text)
        self.window.resize(width, HEIGHT)
        self.window.move(self.x, self.y)
        self.window.show_all()
        self.dot.set_visible(DOT[kind] != "none")  # show_all показывает и скрытый кружок
        geometry = self.window.get_window().get_geometry()
        if not self.shown:
            self._log(
                t(
                    "окно записи показано, размер {}x{}, положение {},{}, состояние {}",
                    geometry[2], geometry[3], geometry[0], geometry[1], kind,
                )
            )
        self.shown = True

    def hide(self):
        self.shown = False
        self.window.hide()

    def destroy(self):
        self.window.destroy()


def use_x11_backend():
    """Направляет GDK в XWayland и задаёт имя приложения до инициализации GTK.

    Имя нужно оконному менеджеру: без него окно настроек и уведомления
    показывают имя сценария («__main__.py»). Повторный вызов безопасен.
    """
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    global _named
    if not _named:
        GLib.set_prgname("smart-voice")
        GLib.set_application_name(NAME)
        _named = True
    os.environ["GDK_BACKEND"] = "x11"


_named = False
