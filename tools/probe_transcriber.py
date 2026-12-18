"""Опытный скрипт: настоящий запуск модуля распознавания (задача 7.3).

Работает так же, как приложение: Transcriber грузит библиотеку и модель в
рабочем потоке и прогревает их, скрипт подаёт фразы набора через poll(),
язык каждой фразы задаётся по эталону.

Память видеокарты меряется по nvidia-smi: до загрузки, с моделью, после смены
модели (режим --switch-to) и после завершения. Значения печатаются; вывод о
выгрузке прежней модели делается сравнением с отдельным запуском новой модели
без --switch-to.

Примеры:
    python tools/probe_transcriber.py --model ~/.local/share/smart-voice/models/ggml-whisper-large-v3-q8_0.bin
    python tools/probe_transcriber.py --model A.bin --switch-to B.bin
    python tools/probe_transcriber.py --model missing.bin

Код завершения 0, если модель загрузилась, каждая фраза набора распознана не
хуже критерия (не больше 1 отличия на фразе), после смены модели распознавание
работает и рабочий поток завершился; иначе 1.
"""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

PHRASES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "audio"
MODELS = Path("~/.local/share/smart-voice/models").expanduser()
MAX_DIFFERENCE = 1  # критерий спецификации whisper-transcription
LOAD_TIMEOUT = 120
RELEASE_PAUSE = 0.5  # драйвер освобождает память не сразу


def gpu_memory():
    """Память видеокарты, занятая всеми процессами, в МиБ."""
    result = subprocess.run(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        check=True,
    )
    return int(result.stdout.split()[0])


def wait_ready(service, limit=LOAD_TIMEOUT):
    """Ждёт готовности модели. Возвращает причину отказа или None."""
    started = time.perf_counter()
    while not service.ready and service.unavailable is None and time.perf_counter() - started < limit:
        time.sleep(0.01)
    if service.ready:
        return None
    return service.unavailable or f"модель не готова за {limit} с"


def recognize(service, samples, generation):
    """Отдаёт (текст или None, ошибка или None, секунды ожидания)."""
    outcome = []
    service.transcribe(samples, generation, lambda text: outcome.append((text, None)), lambda error: outcome.append((None, error)))
    started = time.perf_counter()
    while not outcome and time.perf_counter() - started < 60:
        service.poll()
        time.sleep(0.002)
    return (outcome[0] + (time.perf_counter() - started,)) if outcome else (None, "результат не получен за 60 с", 60.0)


def run(args):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from handy2 import whisper
    from handy2.transcriber import Transcriber

    reference = json.loads((PHRASES / "reference.json").read_text(encoding="utf-8"))["phrases"]
    phrases = [(item, whisper.read_wav(str(PHRASES / item["file"]))) for item in reference]
    first, second = str(Path(args.model).expanduser()), args.switch_to and str(Path(args.switch_to).expanduser())
    before = gpu_memory()
    service = Transcriber(first, log=lambda line: print(f"журнал: {line}", flush=True))
    failures = 0
    try:
        started = time.perf_counter()
        service.start()
        reason = wait_ready(service)
        if reason is not None:
            print(f"ОТКАЗ: {reason}")
            return 1
        loaded = gpu_memory()
        print(f"память видеокарты до загрузки: {before} МиБ")
        print(
            f"модель {Path(first).name}: {service.model_type}, загрузка {service.load_seconds:.2f} с, "
            f"готовность с момента запуска {time.perf_counter() - started:.2f} с"
        )
        print(f"память видеокарты с моделью: {loaded} МиБ (занято моделью {loaded - before} МиБ)")

        total = 0.0
        for number, (item, samples) in enumerate(phrases, 1):
            service.set_language(item["language"])
            text, error, elapsed = recognize(service, samples, number)
            total += elapsed
            name = item["file"]
            if error is not None:
                failures += 1
                print(f"{name}: ОШИБКА {error}")
                continue
            difference = whisper.difference(item["text"], text)
            note = "" if difference <= MAX_DIFFERENCE else "  НЕ ПРОХОДИТ"
            failures += difference > MAX_DIFFERENCE
            print(f"{name}: отличий {difference}, {elapsed:.2f} с{note}")
            print(f"  эталон: {item['text']}")
            print(f"  текст:  {text}")
        print(f"фраз {len(phrases)}, среднее время распознавания {total / len(phrases):.2f} с, вне критерия {failures}")

        if second:
            if second == first:
                print("смена на тот же файл пропущена")
            else:
                service.set_model(second)
                switched = time.perf_counter()
                reason = wait_ready(service)
                if reason is not None:
                    print(f"ОТКАЗ ПОСЛЕ СМЕНЫ: {reason}")
                    return 1
                after_switch = gpu_memory()
                print(
                    f"смена на {Path(second).name}: {service.model_type}, загрузка {service.load_seconds:.2f} с, "
                    f"готовность {time.perf_counter() - switched:.2f} с"
                )
                print(f"память видеокарты после смены: {after_switch} МиБ (занято {after_switch - before} МиБ)")
                service.set_language(reference[0]["language"])
                text, error, elapsed = recognize(service, phrases[0][1], len(phrases) + 1)
                print(f"после смены {reference[0]['file']}: {error or text} ({elapsed:.2f} с)")
                failures += error is not None
        return 1 if failures else 0
        if not stopped:
            return 1
    except KeyboardInterrupt:
        service.shutdown()
        return 130
    finally:
        try:
            stopped = service.shutdown()
            print("рабочий поток завершился" if stopped else "ОШИБКА: рабочий поток не завершился за 10 с")
            time.sleep(RELEASE_PAUSE)
            released = gpu_memory()
            print(f"память видеокарты после завершения: {released} МиБ (было до загрузки {before} МиБ)")
        except (subprocess.CalledProcessError, OSError) as error:
            print(f"память видеокарты после завершения не измерена: {error}")


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Настоящий запуск модуля распознавания, опытный скрипт")
    parser.add_argument("--model", default=str(MODELS / "ggml-whisper-large-v3-q8_0.bin"), help="файл модели")
    parser.add_argument("--switch-to", help="сменить модель на этот файл после набора фраз")
    return parser.parse_args(argv)


def main(argv=None):
    try:
        return run(parse_args(argv))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
