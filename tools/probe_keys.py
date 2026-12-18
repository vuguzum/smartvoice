"""Опытный скрипт: читает клавиатуры через evdev и печатает события клавиш.

Устройства читаются пассивно, без захвата и без прав администратора. Каждое
событие печатается с меткой времени и именем устройства, чтобы результат
проверок опирался на журнал, а не на глаз.

Примеры:
    python tools/probe_keys.py
    python tools/probe_keys.py --duration 60 --log ~/.local/share/smart-voice/logs/probe-keys.log
    python tools/probe_keys.py --keys ctrl,space --hotkey ctrl+space --all

По умолчанию печатаются только клавиши Ctrl, пробел и Caps Lock, чтобы журнал не
содержал остального набранного текста. Ключ --all печатает все клавиши.
"""

import argparse
import select
import sys
import time
from datetime import datetime
from pathlib import Path

from evdev import InputDevice, ecodes, list_devices

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from handy2 import keys  # noqa: E402

RAW_NAMES = {keys.KEY_UP: "up", keys.KEY_DOWN: "down", keys.KEY_REPEAT: "repeat"}
DEFAULT_KEYS = "ctrl,space,capslock"
RESCAN_INTERVAL = 1.0
# Виртуальное и не клавиатурное устройство помечается и закрывается.
VERDICTS = {"virtual": "виртуальное, отброшено", "keyboard": "клавиатура", "other": "не клавиатура"}


def classify(path):
    """Открывает устройство и решает, читать ли его.

    Возвращает кортеж (решение, число клавиш, имя, текст ошибки, устройство).
    Устройство остаётся открытым только для решения «keyboard», иначе оно
    закрыто и в кортеже стоит None.
    """
    device = None
    try:
        device = InputDevice(path)
        name = device.name
        count = len(device.capabilities().get(ecodes.EV_KEY, ()))
        if keys.is_virtual(device):
            verdict = "virtual"
        elif keys.is_keyboard(device):
            verdict = "keyboard"
        else:
            verdict = "other"
        if verdict != "keyboard":
            device.close()
            device = None
        return verdict, count, name, None, device
    except OSError as error:
        if device is not None:
            device.close()
        return "error", 0, "-", str(error), None


def device_rows():
    """Описывает все устройства ввода: имя, число клавиш, решение скрипта."""
    rows = []
    for path in list_devices():
        verdict, count, name, error, device = classify(path)
        if device is not None:
            device.close()
        text = VERDICTS.get(verdict, f"ошибка: {error}")
        rows.append((path, name, count, text))
    return rows


def parse_key_list(text):
    codes = set()
    for name in text.split(","):
        name = name.strip().lower()
        if not name:
            continue
        code = getattr(ecodes, "KEY_" + name.upper(), None)
        if name in keys.MODIFIERS:
            codes.update(keys.MODIFIERS[name])
        elif name not in keys.LIMITS and code is not None and code in ecodes.KEY:
            codes.add(code)
        else:
            raise SystemExit(f"Неизвестная клавиша «{name}»")
    return codes


class Probe:
    def __init__(self, args, emit):
        self.args = args
        self.emit = emit
        self.watcher = keys.HotkeyWatcher(args.hotkey)
        self.devices = {}
        self.reported_errors = {}
        self.last_rescan = 0.0
        self.rescan()

    def run(self):
        deadline = time.monotonic() + self.args.duration if self.args.duration else None
        while True:
            fds = {device.fileno(): device for device in self.devices.values()}
            if fds:
                ready, _, _ = select.select(list(fds), [], [], RESCAN_INTERVAL)
            else:
                time.sleep(RESCAN_INTERVAL)
                ready = []
            for fd in ready:
                self.read(fds[fd])
            if time.monotonic() - self.last_rescan >= RESCAN_INTERVAL:
                self.rescan()
            if deadline is not None and time.monotonic() >= deadline:
                return

    def read(self, device):
        while True:
            try:
                event = device.read_one()
            except OSError as error:
                self.emit(f"# ошибка чтения {device.path} ({device.name}): {error}, устройство убрано")
                self.drop(device)
                return
            if event is None:
                return
            if event.type == ecodes.EV_KEY:
                self.key_event(device, event)

    def drop(self, device):
        self.devices.pop(device.path, None)
        device.close()

    def close(self):
        for device in list(self.devices.values()):
            self.drop(device)

    def key_event(self, device, event):
        code, value = event.code, event.value
        show = self.args.all or code in self.args.key_codes
        down = value != keys.KEY_UP
        state = self.watcher.state
        was_down = state.is_down(code)
        hotkey_event = self.watcher.handle(code, down)
        if not show:
            return
        if down:
            verdict = "press" if not was_down else "repeat"
        else:
            verdict = "release" if was_down else "unpaired"
        stamp = datetime.fromtimestamp(event.timestamp()).strftime("%H:%M:%S.%f")
        mods = sorted(name for name in keys.MODIFIERS if state.modifier_down(name))
        marker = hotkey_event.upper() if hotkey_event else "-"
        raw = RAW_NAMES.get(value, str(value))
        self.emit(
            f"{stamp}  {device.path:<20} {keys.key_name(code):<12} {raw:<7} {verdict:<9} "
            f"{marker:<5} mods={','.join(mods) or '-'}  [{device.name}]"
        )

    def rescan(self):
        """Открывает появившиеся клавиатуры и закрывает исчезнувшие.

        Вызывается не чаще раза за RESCAN_INTERVAL.
        """
        self.last_rescan = time.monotonic()
        present = set(list_devices())
        for path, device in list(self.devices.items()):
            if path not in present:
                self.emit(f"# устройство {path} исчезло [{device.name}]")
                self.drop(device)
        for path in present:
            if path in self.devices:
                continue
            verdict, _, name, error, device = classify(path)
            if device is not None:
                self.devices[path] = device
                self.emit(f"# читается {path} [{name}]")
            elif verdict == "error" and self.reported_errors.get(path) != error:
                self.reported_errors[path] = error
                self.emit(f"# устройство {path} не открыто: {error}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Журнал событий клавиатуры через evdev")
    parser.add_argument("--duration", type=float, default=0, help="секунды работы, 0 означает до Ctrl+C")
    parser.add_argument("--keys", default=DEFAULT_KEYS, help="какие клавиши печатать, через запятую")
    parser.add_argument("--all", action="store_true", help="печатать все клавиши")
    parser.add_argument("--hotkey", default="ctrl+space", help="сочетание для колонки событий")
    parser.add_argument("--log", help="дополнительно писать журнал в файл")
    args = parser.parse_args(argv)
    args.key_codes = parse_key_list(args.keys)
    try:
        args.hotkey = keys.parse_hotkey(args.hotkey)
    except ValueError as error:
        raise SystemExit(f"{error}. Пример записи: ctrl+space")

    if args.log:
        try:
            Path(args.log).parent.mkdir(parents=True, exist_ok=True)
            # Журнал дополняется: один файл собирает все шаги проверки.
            log = open(args.log, "a", encoding="utf-8", newline="\n")
        except OSError as error:
            raise SystemExit(f"Журнал не открыт: {error}")
    else:
        log = None

    def emit(line):
        print(line, flush=True)
        if log is not None:
            log.write(line + "\n")
            log.flush()

    probe = None
    try:
        emit(f"# probe_keys, {datetime.now():%d.%m.%Y %H:%M:%S}, горячая клавиша {args.hotkey}")
        emit("# колонки: время  устройство  клавиша  событие  разбор  горячая  модификаторы  [имя устройства]")
        emit("# разбор: press новое нажатие, repeat повтор при удержании, release отпускание, unpaired отпускание без нажатия")
        emit(f"# печатаются клавиши: {'все' if args.all else args.keys}")
        for path, name, count, verdict in sorted(device_rows()):
            emit(f"# {path:<20} клавиш={count:<4} {verdict:<24} [{name}]")
        probe = Probe(args, emit)
        probe.run()
    except KeyboardInterrupt:
        pass
    finally:
        if probe is not None:
            probe.close()
        if log is not None:
            log.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
