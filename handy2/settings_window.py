"""Окно настроек: сочетание клавиш, модель, язык, устройство записи, положение окна.

Окно сделано на GTK3 в том же процессе, что и значок в трее и окно записи:
библиотека значка собрана только для GTK3 и не загружается вместе с GTK4.

Список моделей и устройств обновляется при каждом открытии окна. Кнопка
«Сохранить» записывает файл настроек и применяет изменения к следующей
диктовке без перезапуска. Ошибка проверки показывается в самом окне, файл
остаётся прежним.

Сборка значений настроек из полей (`settings_from`) не зависит от GTK и
проверяется тестами.
"""

import dataclasses

from handy2 import config as config_module
from handy2 import models
from handy2.audio_service import device_descriptions, input_devices, is_monitor
from handy2.i18n import t

ALIAS_DEVICES = ("Default Source",)  # псевдоним источника по умолчанию, а не отдельное устройство
KEEP_ABOVE_MS = 400  # сколько окно после показа держится поверх остальных
CSS = b"""
.hint {
    min-width: 16px;
    min-height: 16px;
    border-radius: 9px;
    border: 1px solid #8e8e93;
    color: #5e5e63;
    font-size: 11px;
    font-weight: 700;
}
"""


def _glib():
    """GLib из системной библиотеки (тот же, что использует GTK окна)."""
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    return GLib


def model_label(info):
    """Строка списка моделей без имени файла: тип, квантование и размер."""
    size = info.size / 1_000_000_000
    return t("{} {}, {:.2f} ГБ", info.model, info.quantization, size)


def device_choices(devices, descriptions=()):
    """Строки для списка устройств: (значение для настроек, подпись).

    В список попадают только источники звукового сервера (без мониторов и
    «сырых» устройств ALSA). Подпись берётся понятная, из `wpctl status`;
    если её нет, показывается внутреннее имя.
    """
    labels = {name: (description, is_default) for is_default, name, description in descriptions}
    choices = [("", t("Системное устройство по умолчанию"))]
    for _, host, _, _, name in devices:
        if host != "PulseAudio" or is_monitor(name) or name in ALIAS_DEVICES:
            continue
        description, is_default = labels.get(name, (None, False))
        label = description or name
        if is_default:
            label += t(" (по умолчанию)")
        choices.append((name, label))
    return choices


def settings_from(config, hotkey, model_path, language, device, position, trailing_space=None):
    """Новая Config из полей окна. Возвращает (config, None) или (None, текст ошибки).

    trailing_space=None означает «оставить как было».
    """
    values = dataclasses.asdict(config)
    values.update(hotkey=hotkey.strip(), model=model_path, language=language, device=device, overlay_position=position)
    if trailing_space is not None:
        values["trailing_space"] = bool(trailing_space)
    problem = config_module.validate(values)
    if problem is not None:
        return None, problem
    return config_module.from_dict(values), None


class SettingsWindow:
    """Окно настроек. Создаётся при первом открытии; `present()` вызывается из главного цикла."""

    def __init__(self, config, runner, log=None, scanner=None, devices=None, descriptions=None):
        self.config = config
        self.runner = runner
        self.log = log if log is not None else (lambda text: None)
        self._scanner = scanner if scanner is not None else models.scan
        self._devices = devices if devices is not None else input_devices
        self._descriptions = descriptions if descriptions is not None else device_descriptions
        self._window = None
        self._model_found = []
        self._closing = False
        self._keep_above_timer = None
        self._popup_active = None  # пункт списка, который был выбран при его открытии

    def present(self, event_time=0):
        """Показывает окно поверх остальных, обновив списки моделей и устройств.

        event_time: время события клика по пункту меню (мс). С ним оконный
        менеджер пропускает окно вперёд без предупреждения «приложение готово».
        """
        if self._window is None:
            self._build()
        GLib = _glib()

        self._fill_models()
        self._fill_devices()
        self._load()
        # Пункты меню значка приходят через D-Bus, а не событием экрана, поэтому времени
        # клика у окна нет. Берётся текущее время X-сервера: с ним оконный менеджер
        # считает показ свежим действием и ставит окно вперёд вместо уведомления
        # «приложение готово». Метка ставится в окно при каждом показе: сам GTK ставит
        # её только при первом, поэтому повторное открытие снова считалось старым.
        self._window.present_with_time(self._stamp() or event_time)
        # Оконный менеджер может счесть повторный показ несвежим и оставить окно позади:
        # на короткое время окно удерживается поверх, затем ведёт себя как обычное.
        # Таймер ставится заново при каждом показе: иначе при быстром повторном открытии
        # старый таймер снял бы удержание у уже показанного окна.
        self._cancel_keep_above_timer()
        self._window.set_keep_above(True)
        self._keep_above_timer = GLib.timeout_add(KEEP_ABOVE_MS, self._release_keep_above)

    def _cancel_keep_above_timer(self):
        if self._keep_above_timer is not None:
            _glib().source_remove(self._keep_above_timer)
            self._keep_above_timer = None

    def _release_keep_above(self):
        GLib = _glib()
        # Пока открыт выпадающий список, окно не перестраивается: иначе список может уйти с места.
        if self._popup_open():
            self._keep_above_timer = GLib.timeout_add(200, self._release_keep_above)
            return False
        self._keep_above_timer = None
        if self._window is not None:
            self._window.set_keep_above(False)
        return False

    def _popup_open(self):
        """Открыт ли какой-нибудь из выпадающих списков."""
        return any(combo.get_property("popup-shown") for combo in (self.model, self.language, self.device, self.position))

    def _popup_closed(self, combo, _):
        """Следит за списком: запоминает пункт при открытии, после закрытия ищет щелчок по кнопке.

        Пока список открыт, он держит захват указателя, и щелчок по кнопке «Закрыть» уходит
        только на закрытие списка. Если при закрытии список показывал тот же пункт, что и при
        открытии, значит пункта не выбирали; тогда проверяется, где стоит указатель.
        Выбор пункта отличается тем, что выбранный пункт меняется, даже если список
        раскрылся поверх кнопки.
        """
        if combo.get_property("popup-shown"):
            self._popup_active = combo.get_active_id()
        elif combo.get_active_id() == self._popup_active:
            _glib().idle_add(self._close_if_pointer_on_button)

    def _close_if_pointer_on_button(self):
        """Закрывает окно, если указатель стоит на кнопке «Закрыть».

        Срабатывает и после Esc при указателе, случайно стоящем на кнопке: это принято.
        """
        if self._popup_open() or not self.close_button.get_visible():
            return False
        pointer = self._window.get_display().get_default_seat().get_pointer()
        if pointer is None:
            return False
        position = self._window.get_window().get_device_position(pointer)
        if position is None:
            return False
        _, x, y, _ = position
        placed = self.close_button.translate_coordinates(self._window, 0, 0)  # (x, y) кнопки в окне или None
        if placed is None:
            return False
        size = self.close_button.get_allocation()
        if placed[0] <= x < placed[0] + size.width and placed[1] <= y < placed[1] + size.height:
            self.close()
        return False

    def _stamp(self):
        """Текущее время X-сервера, записанное в окно; 0, если оно недоступно."""
        try:
            import gi

            gi.require_version("GdkX11", "3.0")
            from gi.repository import GdkX11

            self._window.realize()
            window = self._window.get_window()
            moment = GdkX11.x11_get_server_time(window)
            GdkX11.X11Window.set_user_time(window, moment)
            return moment
        except Exception as error:  # noqa: BLE001  без времени окно откроется, как раньше
            self.log(t("время X-сервера не получено: {!r}", error))
            return 0

    def save(self):
        """Читает поля, проверяет, записывает файл и применяет настройки. Возвращает текст статуса."""
        if self.model.get_active_id() is None:
            return self._status(t("Не сохранено: выберите модель"))
        config, problem = settings_from(
            self.config,
            self.hotkey.get_text(),
            self.model.get_active_id(),
            self.language.get_active_id(),
            self.device.get_active_id(),
            self.position.get_active_id(),
            self.trailing_space.get_active(),
        )
        if problem is not None:
            return self._status(t("Не сохранено: {}", problem))
        try:
            config_module.save(config)
        except (OSError, ValueError) as error:
            return self._status(t("Не сохранено: ошибка записи файла: {}", error))
        self.config = config
        try:
            changed = self.runner.apply_settings(config)
        except Exception as error:  # noqa: BLE001  файл уже записан: ошибка видна в окне и журнале
            self.log(t("настройки записаны в файл, но не применены: {!r}", error))
            return self._status(t("Сохранено в файл. Применить при следующем запуске: ошибка: {}", error))
        if changed:
            self.log(t("настройки сохранены в файл, применены: {}", len(changed)))
        else:
            self.log(t("настройки сохранены в файл, без изменений"))
        if changed:
            return self._status(t("Сохранено. Изменения действуют со следующей диктовки."))
        return self._status(t("Сохранено."))

    def _status(self, text):
        if self._window is not None:
            self.status.set_text(text)
        return text

    # Построение окна (GTK3).

    def _build(self):
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        window = Gtk.Window(title=t("Настройки Smart Voice"))
        window.set_default_size(560, -1)
        window.set_border_width(18)
        grid = Gtk.Grid(column_spacing=12, row_spacing=10)
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(window.get_screen(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self.hotkey = Gtk.Entry()
        hint = t(
            "Модификаторы ctrl, alt, shift, super и одна клавиша латиницей, соединённые плюсом. "
            "Примеры: ctrl+space, ctrl+shift+t."
        )
        self.hotkey.set_tooltip_text(hint)
        self.model = Gtk.ComboBoxText()
        self.language = Gtk.ComboBoxText()
        for value, label in (("auto", t("Авто")), ("ru", t("русский")), ("en", t("английский"))):
            self.language.append(value, label)
        self.device = Gtk.ComboBoxText()
        self.position = Gtk.ComboBoxText()
        for value, label in (("bottom", t("Внизу по центру")), ("corner", t("В правом верхнем углу"))):
            self.position.append(value, label)
        for combo in (self.model, self.language, self.device, self.position):
            combo.connect("notify::popup-shown", self._popup_closed)
        self.trailing_space = Gtk.CheckButton(label=t("Добавлять пробел после текста"))
        self.trailing_space.set_tooltip_text(t("После вставки добавляется пробел, чтобы следующая запись не приклеилась к последнему слову"))

        rows = (
            (t("Сочетание клавиш"), self.hotkey),
            (t("Модель"), self.model),
            (t("Язык"), self.language),
            (t("Устройство записи"), self.device),
            (t("Положение окна записи"), self.position),
        )
        for row, (title, widget) in enumerate(rows):
            name = Gtk.Label(label=title, halign=Gtk.Align.END)
            caption = name
            if widget is self.hotkey:
                # Знак «?» в кружке показывает, что у названия есть всплывающая подсказка.
                mark = Gtk.Label(label="?", halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
                circle = Gtk.Box(valign=Gtk.Align.CENTER)
                circle.set_size_request(18, 18)
                circle.get_style_context().add_class("hint")
                circle.pack_start(mark, True, True, 0)
                caption = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, halign=Gtk.Align.END)
                caption.pack_start(name, False, False, 0)
                caption.pack_start(circle, False, False, 0)
                caption.set_tooltip_text(hint)
            widget.set_hexpand(True)
            grid.attach(caption, 0, row, 1, 1)
            grid.attach(widget, 1, row, 1, 1)
        # Флажок стоит во втором столбце, ровно под списками.
        self.trailing_space.set_halign(Gtk.Align.START)
        grid.attach(self.trailing_space, 1, len(rows), 1, 1)
        self.status = Gtk.Label(label="", halign=Gtk.Align.START, wrap=True)
        grid.attach(self.status, 0, len(rows) + 1, 2, 1)
        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, halign=Gtk.Align.END)
        save_button = Gtk.Button(label=t("Сохранить"))
        save_button.connect("clicked", lambda *_: self.save())
        close_button = Gtk.Button(label=t("Закрыть"))
        close_button.connect("clicked", lambda *_: self.close())
        self.close_button = close_button
        buttons.pack_start(save_button, False, False, 0)
        buttons.pack_start(close_button, False, False, 0)
        grid.attach(buttons, 0, len(rows) + 2, 2, 1)
        window.connect("delete-event", self._on_delete)
        window.connect("hide", lambda *_: self.close())  # скрытие окна извне тоже закрывает списки
        # Окно не показывается до present(): показ без времени пользователя
        # вызывает уведомление «приложение готово». Показано только содержимое.
        content = Gtk.Box()
        content.pack_start(grid, True, True, 0)
        window.add(content)
        content.show_all()
        self._window = window

    def _on_delete(self, *_):
        # Крестик закрывает окно, процесс остаётся в трее.
        self.close()
        return True

    def close(self):
        """Закрывает окно вместе с открытыми выпадающими списками.

        Пока список открыт, он держит захват указателя. Сигнал «hide» тоже ведёт
        сюда, поэтому повторный вход в метод блокируется флагом.
        """
        if self._closing:
            return
        self._closing = True
        try:
            self._cancel_keep_above_timer()
            for combo in (self.model, self.language, self.device, self.position):
                if combo.get_property("popup-shown"):
                    combo.popdown()
            if self._window.get_visible():
                self._window.hide()
        finally:
            self._closing = False

    def _fill_models(self):
        self.model.remove_all()
        try:
            found, problems = self._scanner(models.MODELS_DIR, self.config.model_paths)
        except Exception as error:  # noqa: BLE001  без списка моделей окно всё равно открывается
            self.log(t("список моделей не получен: {}", error))
            found, problems = [], []
        for problem in problems:
            self.log(t("список моделей: {}", problem))
        # Известных моделей без файла в списке тоже видно: выбор такой модели запускает её скачивание.
        absent = models.not_installed(models.MODELS_DIR, self.config.model_paths)
        absent_paths = {info.path for info in absent}
        found = sorted([*found, *absent], key=lambda info: info.path)
        self._model_found = found
        # Модели, файла которой нет, в списке нет (просьба пользователя 18.12.2026): поле остаётся пустым,
        # пока не выбрана другая.
        for info in found:
            label = model_label(info) + (t(" (скачается)") if info.path in absent_paths else "")
            self.model.append(info.path, label)

    def _fill_devices(self):
        self.device.remove_all()
        try:
            choices = device_choices(self._devices(), self._descriptions())
        except Exception as error:  # noqa: BLE001  без списка устройств окно всё равно открывается
            self.log(t("список устройств записи не получен: {}", error))
            choices = [("", t("Системное устройство по умолчанию"))]
        current = self.config.device
        if current and current not in [value for value, _ in choices]:
            self.device.append(current, t("{}: устройство не найдено", current))
        for value, label in choices:
            self.device.append(value, label)

    def _load(self):
        """Показывает в полях текущие настройки."""
        self.hotkey.set_text(self.config.hotkey)
        self.language.set_active_id(self.config.language)
        self.position.set_active_id(self.config.overlay_position)
        self.device.set_active_id(self.config.device)
        self.trailing_space.set_active(self.config.trailing_space)
        if self.config.model in [info.path for info in self._model_found]:
            self.model.set_active_id(self.config.model)
        else:
            by_name = [info.path for info in self._model_found if info.name == self.config.model]
            self.model.set_active_id(by_name[0] if by_name else self.config.model)
        self.status.set_text("")
