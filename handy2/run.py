"""Главный цикл приложения: сборка сервисов вокруг автомата (раздел D10).

`Runner` соединяет `DictationApp` с сервисами и делает один шаг цикла:
считывает клавиатуру, спрашивает звук об ошибке устройства, забирает готовые
результаты распознавания и вставки, подаёт автомату таймер. Шаг вызывается
главным циклом GLib каждые 10 мс; окно записи рисуется тем же циклом.

Здесь же включение и выключение диктовки (пункт меню значка в трее) и
применение изменённых настроек без перезапуска.

Журнал лежит в `~/.local/share/smart-voice/logs/`, по файлу на день. Каждая строка
начинается местным временем с миллисекундами.
"""

import os
import time
from datetime import datetime
from pathlib import Path

from handy2 import keys, paths, state
from handy2.i18n import t
from handy2.models import KNOWN, MODELS_DIR

LOG_DIR = paths.LOG_DIR
NAME = "Smart Voice"
DOWNLOAD_ERROR_SECONDS = 8.0  # сколько окно записи показывает ошибку скачивания модели


def open_journal(directory=None, clock=None):
    """Открывает журнал на сегодня. Возвращает функцию записи строк."""
    directory = Path(directory) if directory else LOG_DIR
    handle = None
    day = None
    now = clock if clock is not None else datetime.now

    def write(text):
        nonlocal handle, day
        moment = now()
        try:
            directory.mkdir(parents=True, exist_ok=True)
            if handle is None or moment.date() != day:
                if handle is not None:
                    handle.close()
                day = moment.date()
                handle = open(directory / f"app-{day:%Y%m%d}.log", "a", encoding="utf-8", newline="\n")
            handle.write(f"{moment:%Y-%m-%d %H:%M:%S}.{moment.microsecond // 1000:03d} {text}\n")
            handle.flush()
        except OSError:
            pass  # журнал не должен мешать диктовке

    def close():
        nonlocal handle
        if handle is not None:
            handle.close()
            handle = None

    write.close = close
    return write


def resolve_model(name, extra_paths=(), directory=None):
    """Полный путь к файлу модели: имя в каталоге моделей, полный путь или дополнительный путь."""
    directory = Path(directory) if directory else MODELS_DIR
    candidate = Path(name).expanduser()
    if candidate.is_absolute():
        return str(candidate)
    for source in [directory, *(Path(item).expanduser() for item in extra_paths)]:
        if source.is_dir() and (source / name).is_file():
            return str(source / name)
        if source.is_file() and source.name == name:
            return str(source)
    return str(directory / name)  # не найден: распознавание сообщит об отсутствии файла


def _same_hotkey(first, second):
    """Одно ли это сочетание: сервис хранит объект Hotkey, настройки строку."""
    try:
        return keys.as_hotkey(first) == keys.as_hotkey(second)
    except (TypeError, ValueError):
        return False


def _same_file(first, second):
    """Один ли это файл: сравнение по реальному пути, чтобы символическая ссылка не меняла модель."""
    return first is not None and second is not None and os.path.realpath(first) == os.path.realpath(second)


class Runner:
    """Один шаг главного цикла и управление диктовкой. Все вызовы идут из главного потока."""

    def __init__(self, app, keyboard, audio, transcriber, paster, overlay, log=None):
        self.app = app
        self.keyboard = keyboard
        self.audio = audio
        self.transcriber = transcriber
        self.paster = paster
        self.overlay = overlay
        self.log = log if log is not None else (lambda text: None)
        self.enabled = True
        self.model_loading = False  # модель по умолчанию скачивается: запись не начинается
        self.download_path = None  # какой файл скачивается
        self.download = None  # текущая загрузка (ModelDownloader) или None
        self.download_factory = None  # создаёт загрузчик для пути; задаёт сборка приложения
        self._download_error_until = None  # до какого момента показывать ошибку скачивания

    # События клавиатуры.

    def key_down(self, now=None):
        if self.model_loading:
            self.log(t("модель скачивается, запись не начата"))
        elif self.enabled:
            self.app.key_down(now)
        else:
            self.log(t("горячая клавиша нажата, диктовка выключена"))

    def key_up(self, now=None):
        self.app.key_up(now)  # отпускание нужно и при выключенной диктовке: захват мог идти

    # Шаг цикла.

    def step(self):
        """Один шаг. Возвращает True, чтобы источник таймера продолжал работу."""
        try:
            self.keyboard.poll(0)
            failure = self.audio.poll()
            if failure:
                self.app.record_failed(failure)
            self.transcriber.poll()
            self.paster.poll()
            self.app.tick()
        except Exception as error:  # noqa: BLE001  ошибка шага не должна останavливать приложение
            self.log(t("ошибка: шаг главного цикла: {!r}", error))
        self._expire_download_error()
        return True

    # Скачивание модели по умолчанию.

    def start_download(self, path):
        """Начинает скачивание известной модели. Возвращает False, если загрузчик не задан."""
        if self.download_factory is None:
            return False
        if self.download is not None and self.download.running:
            # Выбрана другая модель: прежний поток останавливается и ждётся, иначе два потока
            # писали бы в один `.part`. Недокачанное остаётся для докачки.
            self.download.shutdown(2)
        self.attach_download(self.download_factory(path))
        self.download.start()
        return True

    def attach_download(self, download):
        """Берёт под наблюдение уже идущую или готовую загрузку."""
        self.download = download
        self.download_started(download.path)

    def download_step(self):
        """Читает события загрузки. Вызывается главным циклом; возвращает True, чтобы таймер продолжался."""
        if self.download is None:
            return True
        download = self.download
        if not download.poll(lambda kind, value: self.download_event(kind, value, download.path)):
            self.download = None
        return True

    def _download_needed(self, model):
        """Известная модель без файла, которую сейчас не скачивают."""
        if Path(model).is_file() or Path(model).name not in KNOWN or self.download_factory is None:
            return False
        return not (self.download is not None and self.download.running and _same_file(self.download.path, model))

    def download_started(self, path):
        """Модель по умолчанию начала скачиваться при запуске: запись закрыта, окно показывает ноль процентов."""
        self.model_loading = True
        self.download_path = str(path)
        self._show_download("download", t("Скачиваю модель: {}%", 0))

    def download_event(self, kind, value, path):
        """Событие от `ModelDownloader.poll()`; вызывается из главного цикла.

        kind: progress (value процент), done, failed (value причина), stopped.
        path: файл модели, который скачивался.
        """
        try:
            self._download_event(kind, value, path)
        except Exception as error:  # noqa: BLE001  ошибка обработки не должна снимать таймер и оставлять окно
            self.log(t("ошибка: шаг главного цикла: {!r}", error))

    def _download_event(self, kind, value, path):
        wanted = _same_file(self.transcriber.model_path, path)  # скачаемая модель всё ещё выбрана
        if kind == "progress":
            self.model_loading = wanted  # пользователь мог вернуться к установленной модели
            self._download_error_until = None
            if wanted:
                self._show_download("download", t("Скачиваю модель: {}%", value))
        elif kind == "done":
            self.model_loading = False
            if wanted:
                self.transcriber.set_model(path)
            self._show_download(None, "")
        elif kind == "failed":
            self.model_loading = False
            self._show_download(
                "error", t("Модель не скачана: {}. Проверьте соединение и перезапустите приложение", value)
            )
            self._download_error_until = time.monotonic() + DOWNLOAD_ERROR_SECONDS
        else:  # stopped
            self.model_loading = False
            self._show_download(None, "")

    def _show_download(self, kind, text):
        """Показывает ход или ошибку скачивания в окне записи, пока нет диктовки; kind None закрывает."""
        if self.app.machine.state is state.State.IDLE:
            self.overlay.show(kind, text)

    def _expire_download_error(self):
        if self._download_error_until is not None and time.monotonic() >= self._download_error_until:
            self._download_error_until = None
            self._show_download(None, "")

    # Управление.

    def set_enabled(self, enabled):
        """Включает или выключает диктовку. Начатая запись при выключении завершается как обычно."""
        enabled = bool(enabled)
        if enabled == self.enabled:
            return
        self.enabled = enabled
        if not enabled and self.app.machine.state in state.CAPTURING:
            self.app.key_up()
        if enabled:
            self.log(t("диктовка включена"))
        else:
            self.log(t("диктовка выключена"))

    def apply_settings(self, config):
        """Применяет настройки к следующей диктовке без перезапуска. Возвращает список изменений."""
        changed = []
        if self.app.trailing_space != config.trailing_space:
            self.app.trailing_space = config.trailing_space
            changed.append(t("пробел после текста включён") if config.trailing_space else t("пробел после текста выключен"))
        if not _same_hotkey(self.keyboard.hotkey, config.hotkey):
            self.keyboard.hotkey = config.hotkey
            changed.append(t("сочетание клавиш {}", config.hotkey))
        if self.transcriber.language != config.language:
            self.transcriber.set_language(config.language)
            changed.append(t("язык {}", config.language))
        model = resolve_model(config.model, config.model_paths)
        if not _same_file(self.transcriber.model_path, model):
            self.transcriber.set_model(model)
            changed.append(t("модель {}", Path(model).name))
        if self._download_needed(model):
            # известной модели нет на диске: она скачивается, по окончании загрузится сама.
            # Повторное сохранение после ошибки запускает новую попытку.
            self.start_download(model)
            changed.append(t("модель {} скачивается", Path(model).name))
        elif self.model_loading and not _same_file(model, self.download_path):
            # выбрана другая модель, пока идёт загрузка: ждать её не нужно
            self.model_loading = False
            self._show_download(None, "")
        if self.audio.device_query != config.device:
            self.audio.device_query = config.device
            changed.append(t("устройство записи"))
        if self.overlay.position != config.overlay_position:
            self.overlay.set_position(config.overlay_position)
            changed.append(t("положение окна {}", config.overlay_position))
        if changed:
            self.log(t("настройки применены: {}", "; ".join(changed)))
        return changed
