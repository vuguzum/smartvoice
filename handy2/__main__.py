"""Точка входа приложения Smart Voice (команда `handy2`).

    handy2             запустить без окон: значок в трее, горячая клавиша, окно записи
    handy2 --settings  запустить и сразу открыть окно настроек
    handy2 --version   версия

Выход по сигналу `SIGTERM` или `SIGINT` и по пункту меню «Выход». Порядок
завершения важен: клавиатура закрывается, вставка и распознавание дожидаются
рабочих потоков, звук выключается с ожиданием закрытия потока (без этого
процесс падает на выходе), окно записи освобождается.
"""

import os
import signal
import sys
from pathlib import Path

from handy2 import __version__, i18n, paths
from handy2.i18n import t

STEP_MS = 10
DOWNLOAD_STEP_MS = 300


def build(parts, log):
    """Создаёт настройки, сервисы и сборку, складывая их в `parts` по мере создания.

    Так при сбое посреди сборки уже созданные сервисы завершаются в `shutdown`.
    """
    from handy2 import config as config_module
    from handy2.app import DictationApp
    from handy2.audio_service import AudioService
    from handy2.downloader import ModelDownloader, missing
    from handy2.keyboard_service import KeyboardService
    from handy2.models import KNOWN
    from handy2.overlay import Overlay
    from handy2.paste import Paster
    from handy2.run import NAME, Runner, resolve_model
    from handy2.transcriber import Transcriber

    config, note = config_module.load()
    if note:
        log(t("настройки: {}", note))
    log(t("{} {} запущен, pid {}, сочетание {}", NAME, __version__, os.getpid(), config.hotkey))
    parts["config"] = config
    parts["overlay"] = Overlay(config.overlay_position, log=log)
    parts["overlay"].prepare()  # окно создаётся до цикла: ошибка GTK видна в журнале сразу
    parts["paster"] = Paster(config.paste_delay_ms, config.restore_delay_ms, log=log)
    model = resolve_model(config.model, config.model_paths)
    transcriber = Transcriber(model, config.language, log=log)
    parts["transcriber"] = transcriber
    transcriber.start()  # загрузка и разогрев модели идут в рабочем потоке
    # Настройки хранят как имя файла, так и полный путь; известная модель узнаётся по имени файла.
    if Path(config.model).name in KNOWN and missing(model):
        # без модели диктовки не будет (первый запуск или оборванная загрузка): она скачивается,
        # по окончании главный цикл применит её
        parts["download"] = ModelDownloader(model, log=log)
        parts["download"].start()
    parts["audio"] = AudioService(config.device, config.silence_threshold_db, log)
    parts["app"] = DictationApp(parts["audio"], transcriber, parts["paster"], parts["overlay"], log)
    parts["app"].trailing_space = config.trailing_space
    keyboard = KeyboardService(lambda now=None: None, lambda now=None: None, config.hotkey, report=log)
    parts["keyboard"] = keyboard
    runner = Runner(parts["app"], keyboard, parts["audio"], transcriber, parts["paster"], parts["overlay"], log)
    parts["runner"] = runner
    if "download" in parts:
        runner.attach_download(parts["download"])
    runner.download_factory = lambda path: ModelDownloader(path, log=log)  # модели, выбранные в настройках
    keyboard.on_down, keyboard.on_up = runner.key_down, runner.key_up


def shutdown(parts, log):
    """Завершает сервисы в порядке, безопасном для рабочих потоков."""
    from handy2.run import NAME

    log(t("завершение"))
    for sig in (signal.SIGINT, signal.SIGTERM):  # повторный сигнал не должен прерывать завершение
        signal.signal(sig, signal.SIG_IGN)
    runner = parts.get("runner")
    if runner is not None and runner.download is not None:  # загрузка, начатая из настроек
        parts["download"] = runner.download
    steps = (
        (t("значок в трее"), "tray", "remove"),
        (t("клавиатура"), "keyboard", "close"),
        (t("вставка"), "paster", "shutdown"),
        (t("распознавание"), "transcriber", "shutdown"),
        (t("скачивание модели"), "download", "shutdown"),
        (t("звук"), "audio", "shutdown"),
        (t("окно записи"), "overlay", "close"),
    )
    for title, part, method in steps:
        service = parts.get(part)
        if service is None:
            continue
        try:
            result = getattr(service, method)()
            if result is False:
                log(t("{} не завершились за отведённое время", title))
        except Exception as error:  # noqa: BLE001
            log(t("{}: ошибка при завершении: {!r}", title, error))
    log(t("{} завершён", NAME))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["--version"]:
        print(__version__)
        return 0
    if argv not in ([], ["--settings"]):
        print(t("использование: {} [--settings | --version]", Path(sys.argv[0]).name), file=sys.stderr)
        return 2
    i18n.language()  # язык выбирается при запуске, до сборки: чтение системы не задержит первое сообщение журнала
    moved, rebased, failures = paths.migrate()  # старые каталоги handy2 переносятся до того, как открываются журнал и настройки
    from gi.repository import GLib

    from handy2.run import open_journal

    log = open_journal()
    for item in moved:
        log(t("перенесено из старого каталога handy2: {}", item))
    if rebased:
        log(t("в файле настроек путь к модели переведён на новый каталог"))
    for failure in failures:
        log(t("старый каталог handy2 перенесён не полностью: {}", failure))
    parts, failed = {}, False
    try:
        build(parts, log)
        from handy2.settings_window import SettingsWindow
        from handy2.tray import Tray

        settings = SettingsWindow(parts["config"], parts["runner"], log=log)
        loop = GLib.MainLoop()
        timer = GLib.timeout_add(STEP_MS, parts["runner"].step)
        # События скачивания (при запуске и из настроек) читаются в главном потоке, как и клавиатура.
        download_timer = GLib.timeout_add(DOWNLOAD_STEP_MS, parts["runner"].download_step)
        parts["tray"] = Tray(parts["runner"], settings, loop.quit, log=log)
        if argv == ["--settings"]:
            GLib.idle_add(settings.present)

        def quit(*_):
            GLib.idle_add(loop.quit)

        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, quit)
        try:
            loop.run()
        finally:
            GLib.source_remove(timer)
            GLib.source_remove(download_timer)
    except Exception as error:  # noqa: BLE001
        failed = True
        log(t("ошибка: запуск не удался: {!r}", error))
    finally:
        shutdown(parts, log)
        log.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
