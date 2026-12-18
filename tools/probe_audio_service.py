"""Опытная проверка задачи 7.2: сервис записи на настоящем микрофоне.

Записывает `--duration` секунд через `handy2.audio_service.AudioService`
и печатает имя устройства, длину записи, размах и вердикт «пустая запись».
С ключом `--out` сохраняет WAV 16 кГц моно 16 бит.

Пример:
    python tools/probe_audio_service.py --duration 5 --out /tmp/handy2-check.wav
"""

import argparse
import math
import sys
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from handy2 import audio_service  # noqa: E402


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Сервис записи на настоящем микрофоне")
    parser.add_argument("--duration", type=float, default=5, help="секунды записи")
    parser.add_argument("--device", default="", help="часть имени устройства записи; по умолчанию системное")
    parser.add_argument("--out", help="файл WAV для сохранения записи")
    args = parser.parse_args(argv)
    if not math.isfinite(args.duration) or not 0 < args.duration <= audio_service.MAX_SECONDS:
        parser.error(f"--duration должно быть числом секунд больше нуля и не больше {audio_service.MAX_SECONDS}")
    return args


def write_wav(path, data):
    samples = np.clip(np.round(data * 32767), -32768, 32767).astype("<i2")
    with open(path, "wb") as stream:
        with wave.open(stream, "wb") as wav:
            wav.setnchannels(audio_service.CHANNELS)
            wav.setsampwidth(2)
            wav.setframerate(audio_service.RATE)
            wav.writeframes(samples.tobytes())


def main(argv=None):
    args = parse_args(argv)
    service = audio_service.AudioService(device_query=args.device, log=lambda text: print(text, flush=True))
    try:
        service.start()
        failure = service.poll()
        if failure:
            print(f"Ошибка: {failure}")
            return 1
        deadline = time.monotonic() + args.duration
        while time.monotonic() < deadline:
            time.sleep(0.05)
            failure = service.poll()
            if failure:
                print(f"Ошибка: {failure}")
                return 1
    except KeyboardInterrupt:
        pass
    data = service.stop()
    peak = audio_service.peak_dbfs(data)
    level = "тишина (все отсчёты нулевые)" if peak == -math.inf else f"размах {peak:.1f} дБ"
    print(f"устройство: {service.device_name}")
    print(f"записано {len(data)} отсчётов ({len(data) / audio_service.RATE:.2f} с), {level}")
    print("пустая запись" if service.is_empty(data) else "сигнал есть")
    if args.out:
        try:
            write_wav(args.out, data)
        except OSError as error:
            print(f"Ошибка: файл записи не создан: {error}")
            return 1
        print(f"файл {args.out}")
    service.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
