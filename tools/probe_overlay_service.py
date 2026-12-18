"""Опытный скрипт: окно записи из модуля `handy2/overlay.py` (задача 7.4).

Показывает настоящую плашку через `Overlay` в той же последовательности, что
и автомат диктовки: запись, распознавание, вставка, закрытие; затем отдельно
ошибку. Каждая смена записывается в журнал с меткой времени.

Примеры:
    python tools/probe_overlay_service.py --position bottom --rounds 2
    python tools/probe_overlay_service.py --trigger timer --delay 3
    python tools/probe_overlay_service.py --position corner --text "Микрофон не найден"

Триггер hotkey: показ по нажатию `Ctrl+пробел` (чтение evdev), курсор при этом
остаётся в активном поле. Триггер timer: показ через --delay секунд.

Код завершения 0, если все показы прошли без ошибки в журнале.
"""

import argparse
import select
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

from evdev import ecodes
from gi.repository import GLib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from handy2 import keys  # noqa: E402
from handy2.overlay import Overlay, use_x11_backend  # noqa: E402

POLL_INTERVAL_MS = 20
# (состояние, текст, секунды показа) в порядке диктовки
SEQUENCE = (("recording", "", 3), ("transcribing", "", 2), (None, "", 1))  # окно закрывается до вставки
ERROR_SECONDS = 3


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


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Окно записи из handy2/overlay.py, опытный скрипт")
    parser.add_argument("--position", choices=("bottom", "corner"), default="bottom")
    parser.add_argument("--trigger", choices=("hotkey", "timer"), default="hotkey")
    parser.add_argument("--delay", type=float, default=5, help="секунды до показа при trigger=timer")
    parser.add_argument("--rounds", type=int, default=0, help="сколько раз показать последовательность, 0 без ограничения")
    parser.add_argument("--hotkey", default="ctrl+space")
    parser.add_argument("--error", action="store_true", help="после последовательности показать ошибку")
    parser.add_argument("--text", default="Микрофон не найден, проверьте устройство записи", help="текст ошибки")
    parser.add_argument("--log", help="дополнительно писать журнал в файл")
    args = parser.parse_args(argv)
    if args.delay < 0 or args.rounds < 0:
        parser.error("--delay и --rounds не могут быть отрицательными")
    if args.trigger == "timer" and not args.rounds:
        args.rounds = 1
    try:
        args.hotkey = keys.as_hotkey(args.hotkey)
    except ValueError as error:
        parser.error(f"{error}. Пример записи: ctrl+space")
    return args


def main(argv=None):
    args = parse_args(argv)
    use_x11_backend()
    if args.log:
        Path(args.log).parent.mkdir(parents=True, exist_ok=True)
    report = Report(args.log)
    report(f"# probe_overlay_service, {datetime.now():%d.%m.%Y %H:%M:%S}, положение {args.position}, запуск по {args.trigger}")
    loop = GLib.MainLoop()
    state = {"rounds": 0, "errors": 0, "finished": False, "timer": None}

    overlay = Overlay(position=args.position, log=report)
    if not overlay.prepare():  # окно создаётся сразу: ошибка GTK видна до показа
        report("ОШИБКА: окно записи недоступно")
        report.close()
        return 1
    state["busy"] = False

    def step(index, with_error):
        if state["finished"]:
            return
        if index >= len(SEQUENCE):
            if with_error:
                play_error(0)
            else:
                state["busy"] = False
                finish_round()
            return
        kind, text, seconds = SEQUENCE[index]
        started = time.perf_counter()
        overlay.show(kind, text)
        report(f"состояние {kind}{': ' + text if text else ''}, показ {time.perf_counter() - started:.3f} с")
        state["timer"] = GLib.timeout_add(int(seconds * 1000), step, index + 1, with_error)

    def play_error(index):
        if index == 0:
            overlay.show("error", args.text)
            report(f"состояние error: {args.text}")
            state["timer"] = GLib.timeout_add(ERROR_SECONDS * 1000, play_error, 1)
        else:
            overlay.show(None)
            report("окно закрыто")
            state["busy"] = False
            finish_round()

    def finish_round():
        state["rounds"] += 1
        if args.rounds and state["rounds"] >= args.rounds:
            state["finished"] = True
            GLib.idle_add(loop.quit)

    def start():
        if state["finished"]:
            return False
        if state["busy"]:
            report("нажатие пропущено: последовательность идёт")
            return False
        state["busy"] = True
        report("запуск последовательности")
        step(0, args.error)
        return False  # таймеру срабатить один раз

    def guarded(function):
        # Исключение в обработчике GLib прерывает цикл молча: ошибка пишется в журнал.
        def run(*arguments):
            state["timer"] = None  # сработавший таймер снят; новый поставит сам обработчик
            try:
                return function(*arguments)
            except Exception as error:  # noqa: BLE001
                state["errors"] += 1
                report(f"ОШИБКА: {error!r}")
                state["finished"] = True
                GLib.idle_add(loop.quit)
                return False

        return run

    step = guarded(step)
    play_error = guarded(play_error)
    start = guarded(start)

    source = None
    poll_timer = None
    if args.trigger == "hotkey":
        source = HotkeySource(args.hotkey, start, report)
        if not source.devices:  # ни одна клавиатура не открыта: ждать нечего
            report("ОШИБКА: ни одна клавиатура не открыта")
            overlay.close()
            report.close()
            return 2
        poll_timer = source.install(GLib)
        report(f"ждёт нажатия {args.hotkey}, выход по Ctrl+C")
    else:
        GLib.timeout_add(int(args.delay * 1000), start)

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: GLib.idle_add(loop.quit))
    try:
        loop.run()
    finally:
        if source is not None:
            source.close()
        if poll_timer is not None:
            GLib.source_remove(poll_timer)
        if state["timer"] is not None:
            GLib.source_remove(state["timer"])
        overlay.close()
        report(f"скрипт завершён, последовательностей {state['rounds']}, ошибок {state['errors']}")
        report.close()
    return 1 if state["errors"] else 0


class HotkeySource:
    """Слежение за горячей клавишей через evdev внутри главного цикла GLib (как в probe_overlay.py)."""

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
        return glib.timeout_add(POLL_INTERVAL_MS, self.poll)

    def poll(self):
        fds = {device.fileno(): device for device in self.devices}
        try:
            self._read_ready(fds)
        except OSError as error:
            self.report(f"ошибка опроса устройств: {error}, список устройств обновлён")
            self.refresh()
        return True

    def _read_ready(self, fds):
        if not fds:
            return
        ready, _, _ = select.select(list(fds), [], [], 0)
        for fd in ready:
            if not self.read(fds[fd]):
                break

    def read(self, device):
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


if __name__ == "__main__":
    sys.exit(main())
