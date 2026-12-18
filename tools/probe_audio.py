"""Опытный скрипт: запись звука с микрофона.

Показывает устройства записи и пишет заданное число секунд в WAV 16 кГц моно
с выбранного или стандартного устройства. Печатает уровень сигнала и признаёт
запись пустой, если размах ни разу не превысил минус 50 дБ относительно полной
шкалы (порог тишины из спецификации audio-capture).

Примеры:
    python tools/probe_audio.py --list
    python tools/probe_audio.py --duration 5
    python tools/probe_audio.py --device "USB2.0 Microphone" --duration 5 --out /tmp/phrase.wav
    python tools/probe_audio.py --set tests/fixtures/audio/reference.json --duration 5

Ключ --set записывает набор фраз по описанию в JSON: печатает текст каждой
недостающей фразы, даёт три секунды на подготовку и пишет файл рядом с JSON.

Ошибки устройства (устройство не найдено, не открывается или замолчало во время
записи) дают понятное сообщение и код завершения 1.
"""

import argparse
import json
import math
import sys
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

import numpy as np
import sounddevice as sd

RATE, CHANNELS = 16000, 1
SILENCE_DBFS = -50.0
STALL_SECONDS = 2.0
OPEN_TIMEOUT_SECONDS = 5.0
DEFAULT_DIR = Path.home() / ".local/share/smart-voice/logs"


class DeviceError(Exception):
    """Устройство записи недоступно или отказало."""


def input_devices():
    """Устройства с входным каналом: (номер, сервер, каналы, частота, имя)."""
    devices = sd.query_devices()
    return [
        (d["index"], sd.query_hostapis(d["hostapi"])["name"], d["max_input_channels"], int(d["default_samplerate"]), d["name"])
        for d in devices
        if d["max_input_channels"] > 0
    ]


def find_device(query):
    """Номер устройства записи по номеру или части имени."""
    devices = input_devices()
    if query.lstrip("-").isdigit():
        index = int(query)
        if any(d[0] == index for d in devices):
            return index
        raise DeviceError(f"устройства записи с номером {index} нет")
    matches = [d for d in devices if query.lower() in d[4].lower()]
    if not matches:
        raise DeviceError(f"устройства записи с именем «{query}» нет")
    if len(matches) > 1:
        names = "; ".join(f"{d[0]}: {d[4]}" for d in matches)
        raise DeviceError(f"имя «{query}» подходит нескольким устройствам: {names}. Укажите номер")
    return matches[0][0]


def default_device():
    """Номер стандартного устройства записи."""
    index = sd.default.device[0]
    if index is None or index < 0:
        raise DeviceError("стандартное устройство записи не задано")
    return index


def dbfs(value):
    """Уровень относительно полной шкалы в децибелах; для нуля минус бесконечность."""
    return 20 * math.log10(value) if value > 0 else -math.inf


def levels(data):
    """Словарь уровней записи: размах и среднеквадратичное значение в дБ.

    Отсчёты NaN не считаются сигналом.
    """
    finite = data[np.isfinite(data)]
    if not finite.size:
        return {"peak": 0.0, "peak_dbfs": -math.inf, "rms_dbfs": -math.inf, "empty": True}
    peak = float(np.abs(finite).max())
    rms = float(np.sqrt(np.mean(np.square(finite, dtype=np.float64))))
    return {"peak": peak, "peak_dbfs": dbfs(peak), "rms_dbfs": dbfs(rms), "empty": dbfs(peak) <= SILENCE_DBFS}


def write_wav(path, data):
    """Пишет float-отсчёты в WAV 16 кГц моно, 16 бит."""
    samples = np.clip(np.round(data * 32767), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(CHANNELS)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(samples.tobytes())


def quiet_close(stream):
    """Останавливает и закрывает поток, не поднимая исключений: ошибки здесь уже не исправить."""
    try:
        stream.stop()
        stream.close()
    except Exception:  # noqa: BLE001
        pass


def open_stream(device, callback):
    """Открывает и запускает поток записи в отдельной нити.

    Открытие потока на этой машине один раз зависло больше чем на две минуты,
    поэтому на него отведён отдельный срок. Нить закрыта как демон: если открытие
    всё же зависло, процесс завершается, не дожидаясь её.
    """
    done = threading.Event()
    box = {}

    def worker():
        stream = None
        try:
            stream = sd.InputStream(device=device, samplerate=RATE, channels=CHANNELS, dtype="float32", callback=callback)
            stream.start()
            box["stream"] = stream
        except Exception as error:  # noqa: BLE001
            box["error"] = error
            if stream is not None:
                quiet_close(stream)
        finally:
            done.set()

    threading.Thread(target=worker, daemon=True, name="probe-audio-open").start()
    if not done.wait(OPEN_TIMEOUT_SECONDS):
        raise DeviceError(f"устройство записи не отвечает дольше {OPEN_TIMEOUT_SECONDS:g} с при открытии")
    if "error" in box:
        raise DeviceError(f"устройство записи не открыто: {box['error']}")
    return box["stream"]


def close_stream(stream):
    """Останавливает и закрывает поток в нити-демоне, тоже со сроком.

    Возвращает False, если поток не закрылся за срок.
    """
    done = threading.Event()

    def worker():
        quiet_close(stream)
        done.set()

    threading.Thread(target=worker, daemon=True, name="probe-audio-close").start()
    return done.wait(OPEN_TIMEOUT_SECONDS)


def record(device, seconds):
    """Записывает seconds секунд с устройства device. Возвращает массив float32.

    Данные приходят в callback-функцию PortAudio. Если данных нет дольше
    STALL_SECONDS, устройство отключили или поток завис: запись прекращается
    с ошибкой.
    """
    chunks = []
    state = {"status": set(), "last": time.monotonic()}

    def callback(indata, frames, clock, status):
        if indata.size:
            chunks.append(indata.copy())
            state["last"] = time.monotonic()
        if status:
            state["status"].update(part for part in str(status).split(",") if part)

    stream = open_stream(device, callback)
    try:
        deadline = time.monotonic() + seconds
        state["last"] = time.monotonic()
        while time.monotonic() < deadline:
            time.sleep(0.05)
            if time.monotonic() - state["last"] > STALL_SECONDS:
                raise DeviceError("устройство записи перестало давать данные, возможно, оно отключено")
    finally:
        stopped = close_stream(stream)
    if not stopped:
        raise DeviceError("поток записи не отвечает при закрытии")
    if state["status"]:
        # Флаги PortAudio (переполнение и подобные) не мешают записи, но о них стоит знать.
        print(f"состояние потока: {', '.join(sorted(state['status']))}", file=sys.stderr)
    return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Запись микрофона в WAV 16 кГц моно")
    parser.add_argument("--list", action="store_true", help="показать устройства записи и выйти")
    parser.add_argument("--device", help="номер устройства записи или часть имени; по умолчанию системное")
    parser.add_argument("--duration", type=float, default=3.0, help="секунды записи")
    parser.add_argument("--out", help="файл WAV; по умолчанию в каталоге журналов Handy 2")
    parser.add_argument("--set", help="JSON с набором фраз: записывает недостающие файлы рядом с ним")
    parser.add_argument("--redo", action="store_true", help="в режиме --set перезаписать и уже записанные фразы")
    args = parser.parse_args(argv)
    if not math.isfinite(args.duration) or args.duration <= 0:
        parser.error("--duration должно быть положительным конечным числом секунд")
    if args.set and args.out:
        parser.error("--out не сочетается с --set: файлы набора лежат рядом с JSON")
    return args


def guarded(action):
    """Выполняет обращение к звуковому серверу и превращает его ошибку в DeviceError."""
    try:
        return action()
    except sd.PortAudioError as error:
        raise DeviceError(f"звуковой сервер недоступен: {error}") from error


def show_devices():
    try:
        default = default_device()
    except DeviceError:
        default = None
    for index, hostapi, channels, rate, name in input_devices():
        mark = "*" if index == default else " "
        print(f"{mark}{index:>3}  {hostapi:<11} вход={channels:<3} {rate} Гц  {name}")
    if default is None:
        print("стандартное устройство записи не задано", file=sys.stderr)


def choose_device(query):
    return find_device(query) if query else default_device()


def save_recording(device, seconds, path):
    """Записывает seconds секунд и пишет файл.

    Возвращает кортеж (код завершения, строка итога, уровни или None).
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = record(device, seconds)
        write_wav(path, data)
    except DeviceError as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1, None, None
    except (OSError, sd.PortAudioError, wave.Error) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1, None, None
    result = levels(data)
    verdict = "пустая запись" if result["empty"] else "сигнал есть"
    summary = (
        f"записано {len(data)} отсчётов ({len(data) / RATE:.2f} с), размах {result['peak_dbfs']:.1f} дБ, "
        f"среднеквадратичное {result['rms_dbfs']:.1f} дБ, {verdict}"
    )
    return 0, summary, result


def read_set(path, default_duration):
    """Читает описание набора фраз и проверяет его целиком до первой записи.

    Возвращает список кортежей (путь файла, текст, секунды). Бросает ValueError
    с описанием первого найденного недостатка.
    """
    try:
        spec = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"описание набора не прочитано: {error}") from error
    phrases = spec.get("phrases") if isinstance(spec, dict) else None
    if not isinstance(phrases, list) or not phrases:
        raise ValueError("в описании набора нет списка phrases")

    folder = Path(path).resolve().parent
    items = []
    for number, phrase in enumerate(phrases, 1):
        valid = isinstance(phrase, dict) and isinstance(phrase.get("file"), str) and bool(phrase["file"].strip())
        valid = valid and isinstance(phrase.get("text"), str) and bool(phrase["text"].strip())
        if not valid:
            raise ValueError(f"фраза {number}: нужны непустые строки file и text")
        # Файл фразы обязан лежать в каталоге набора и не может быть самим каталогом.
        try:
            target = (folder / phrase["file"]).resolve()
        except (OSError, ValueError) as error:
            raise ValueError(f"фраза {number}: недопустимое имя файла ({error})") from error
        if Path(phrase["file"]).is_absolute() or target == folder or not target.is_relative_to(folder):
            raise ValueError(f"фраза {number}: файл {phrase['file']} лежит вне каталога набора")
        raw = phrase.get("duration", default_duration)
        if not isinstance(raw, (int, float)) or isinstance(raw, bool):
            raise ValueError(f"фраза {number}: duration должно быть числом секунд")
        try:
            beyond_range = not math.isfinite(raw)
        except OverflowError:
            # Целое, которое не вмещается в float, тоже выходит за допустимые пределы.
            beyond_range = True
        if beyond_range or raw <= 0:
            raise ValueError(f"фраза {number}: duration должно быть положительным конечным числом секунд")
        items.append((target, phrase["text"], float(raw)))
    return items


def record_set(device, path, redo, duration):
    """Записывает набор фраз по описанию в JSON.

    Файл фразы пишется рядом с JSON. Уже записанные фразы пропускаются, если
    нет --redo. Фраза, записанная в тишине, не сохраняется: её записывают при
    следующем запуске.
    """
    try:
        items = read_set(path, duration)
    except ValueError as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1

    failed = 0
    for number, (target, text, seconds) in enumerate(items, 1):
        if target.exists() and not redo:
            print(f"{number} из {len(items)}. {target.name}: уже записана, пропущена")
            continue
        print(f"\n{number} из {len(items)}. Произнесите: {text}", flush=True)
        for second in (3, 2, 1):
            print(f"Запись через {second}", flush=True)
            time.sleep(1)
        print("Говорите", flush=True)
        code, summary, result = save_recording(device, seconds, target)
        if code:
            return code
        if result["empty"]:
            try:
                target.unlink(missing_ok=True)
            except OSError as error:
                print(f"Ошибка: файл тишины не удалён: {error}", file=sys.stderr)
                return 1
            print(f"{target.name}: {summary}; фраза не сохранена, она будет предложена при следующем запуске")
            failed += 1
        else:
            print(f"{target.name}: {summary}")
    print(f"\nГотово: фраз в наборе {len(items)}, не записано {failed}")
    return 1 if failed else 0


def main(argv=None):
    args = parse_args(argv)
    try:
        if args.list:
            guarded(show_devices)
            return 0
        device = guarded(lambda: choose_device(args.device))
        name = guarded(lambda: sd.query_devices(device, "input")["name"])
    except DeviceError as error:
        print(f"Ошибка: {error}. Список устройств: --list", file=sys.stderr)
        return 1

    if args.set:
        print(f"устройство {device} [{name}], {RATE} Гц, {CHANNELS} канал")
        return record_set(device, args.set, args.redo, args.duration)

    path = Path(args.out) if args.out else DEFAULT_DIR / f"probe-audio-{datetime.now():%Y%m%d-%H%M%S}.wav"
    print(f"устройство {device} [{name}], запись {args.duration:g} с, {RATE} Гц, {CHANNELS} канал")
    code, summary, _ = save_recording(device, args.duration, path)
    if code:
        return code
    print(summary)
    print(f"файл {path}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
