"""Значок в трее с меню: включить и выключить диктовку, настройки, выход.

Значок показывается через `AyatanaAppIndicator3`: расширение AppIndicator
включено в GNOME 50 на этой машине (`docs/check-00-environment.md`, 1.8).
При выключенной диктовке значок становится серым, меню предлагает «Включить».
Статус значка остаётся ACTIVE в обоих состояниях: статус PASSIVE в этой
библиотеке прячет значок вместе с меню, и включить диктовку было бы нечем.

Работа с библиотекой спрятана в `IndicatorBackend`; тесты заменяют его
поддельным объектом с теми же методами.
"""

from pathlib import Path

from handy2.i18n import t

DATA = Path(__file__).resolve().parent / "data"
ICON_ON = DATA / "smart-voice.svg"
ICON_OFF = DATA / "smart-voice-off.svg"
ID = "smart-voice"
TITLE_ON = "Smart Voice"


class IndicatorBackend:
    """Настоящий AppIndicator и меню GTK3."""

    def __init__(self, on_toggle, on_settings, on_quit):
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("AyatanaAppIndicator3", "0.1")
        from gi.repository import AyatanaAppIndicator3 as AppIndicator
        from gi.repository import Gtk

        self._app_indicator = AppIndicator
        self.indicator = AppIndicator.Indicator.new(ID, str(ICON_ON), AppIndicator.IndicatorCategory.APPLICATION_STATUS)
        self.indicator.set_icon_full(str(ICON_ON), TITLE_ON)
        self.indicator.set_title(TITLE_ON)
        menu = Gtk.Menu()
        self.toggle_item = Gtk.MenuItem(label="")
        self.toggle_item.connect("activate", lambda *_: on_toggle())
        settings_item = Gtk.MenuItem(label=t("Настройки"))
        settings_item.connect("activate", lambda *_: on_settings())
        quit_item = Gtk.MenuItem(label=t("Выход"))
        quit_item.connect("activate", lambda *_: on_quit())
        for item in (self.toggle_item, settings_item, quit_item):
            item.show()
            menu.append(item)
        self.indicator.set_menu(menu)
        self.indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)

    def set_enabled(self, enabled):
        icon, title = (ICON_ON, TITLE_ON) if enabled else (ICON_OFF, t("Smart Voice: диктовка выключена"))
        self.indicator.set_icon_full(str(icon), title)
        self.indicator.set_title(title)
        self.toggle_item.set_label(t("Выключить") if enabled else t("Включить"))

    def remove(self):
        self.indicator.set_status(self._app_indicator.IndicatorStatus.PASSIVE)


class Tray:
    """Меню значка: действия идут через Runner и окно настроек."""

    def __init__(self, runner, settings, quit, log=None, backend_factory=None):
        self.runner = runner
        self.settings = settings
        self.quit = quit
        self.log = log if log is not None else (lambda text: None)
        factory = backend_factory if backend_factory is not None else IndicatorBackend
        self.backend = factory(self.toggle, self.open_settings, self.exit)
        self.backend.set_enabled(runner.enabled)

    def toggle(self):
        self.runner.set_enabled(not self.runner.enabled)
        self.backend.set_enabled(self.runner.enabled)

    def open_settings(self):
        """Открывает настройки поверх окон. Вызывается из обработчика пункта меню.

        Время события клика передаётся окну: иначе оконный менеджер считает
        показ навязанным и держит окно позади, показывая уведомление
        «приложение готово».
        """
        try:
            import gi

            gi.require_version("Gtk", "3.0")
            from gi.repository import Gtk

            event_time = Gtk.get_current_event_time()
        except Exception:  # noqa: BLE001
            event_time = 0
        self.settings.present(event_time)

    def exit(self):
        self.log(t("выход по команде из меню значка"))
        self.quit()

    def remove(self):
        self.backend.remove()
