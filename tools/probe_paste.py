"""Опытный скрипт: вставка через буфер обмена и ydotool (задача 7.5).

Режим диктовок (по умолчанию): вставляет текст в активное поле `--count` раз
подряд, как приложение: прежний буфер, держатель, пауза, `Ctrl+V`, пауза,
возврат прежнего буфера. Перед запуском поставить курсор в поле ввода и не
менять окно до конца: нажатия идут в активное поле.

    python tools/probe_paste.py --count 20

Режим проверки буфера без нажатий: читает прежний буфер, кладёт пробный текст,
читает его назад и возвращает прежний. Окно и курсор не трогает.

    python tools/probe_paste.py --no-key

Каждая диктовка попадает в журнал с числом нажатий вставки. Код завершения 0,
если все вставки удачны (в режиме --no-key: если текст читается назад верно).
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from handy2.paste import Clipboard, Paster, PasteError  # noqa: E402

RESULT_TIMEOUT = 40  # последовательность с отказами может занять до 26 с


def run_one(service, text, generation):
    """Вставляет одну диктовку и ждёт результат: (удалось, ошибка)."""
    outcome = []
    service.paste(text, generation, lambda: outcome.append((True, None)), lambda error: outcome.append((False, error)))
    deadline = time.monotonic() + RESULT_TIMEOUT
    while not outcome and time.monotonic() < deadline:
        service.poll()
        time.sleep(0.005)
    return outcome[0] if outcome else (False, "результат не получен за 15 с")


def check_buffer(log):
    board = Clipboard()
    holder, previous = None, None
    try:
        previous = board.read()
        log(f"прежний буфер: {previous!r}")
        holder = board.hold("проверка буфера Handy2")
        read_back = board.read()
        log(f"прочитано назад: {read_back!r}")
        ok = read_back == "проверка буфера Handy2"
    except PasteError as error:
        log(f"ОШИБКА: {error}")
        ok = False
    finally:
        # Буфер возвращается при любом исходе, включая Ctrl+C.
        if holder is not None:
            if previous is not None:
                try:
                    board.hold(previous)
                except PasteError as error:
                    log(f"ОШИБКА: прежний буфер не возвращён: {error}")
            holder.stop()
    return ok


def check_pastes(args, log):
    service = Paster(before_ms=args.before_ms, restore_ms=args.restore_ms, log=log)
    failures = 0
    started = time.monotonic()
    for number in range(1, args.count + 1):
        text = args.text.replace("{n}", str(number))
        ok, error = run_one(service, text, number)
        log(f"диктовка {number}: {'вставлена' if ok else 'ОШИБКА ' + error}")
        failures += not ok
        if args.pause:
            time.sleep(args.pause)
    log(f"итог: диктовок {args.count}, вставлено {args.count - failures}, ошибок {failures}, " f"{time.monotonic() - started:.1f} с")
    service.shutdown()
    return not failures


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Вставка через буфер обмена и ydotool, опытный скрипт")
    parser.add_argument("--count", type=int, default=20, help="число вставок подряд")
    parser.add_argument("--text", default="Диктовка {n}: сегодня хорошая погода", help="текст вставки; {n} заменяется номером")
    parser.add_argument("--before-ms", type=int, default=700, help="пауза перед нажатием")
    parser.add_argument("--restore-ms", type=int, default=300, help="пауза до возврата буфера")
    parser.add_argument("--pause", type=float, default=0, help="пауза между вставками, секунды")
    parser.add_argument("--no-key", action="store_true", help="только проверить буфер, без нажатий")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    stamp = lambda text: print(f"{time.monotonic():12.3f}  {text}", flush=True)  # noqa: E731
    if args.no_key:
        return 0 if check_buffer(stamp) else 1
    if args.count < 1:
        print("--count должен быть не меньше 1", file=sys.stderr)
        return 2
    print(f"вставок: {args.count}, нажмите Ctrl+C для остановки; курсор должен стоять в поле ввода")
    try:
        return 0 if check_pastes(args, stamp) else 1
    except KeyboardInterrupt:
        print("остановлено")
        return 130


if __name__ == "__main__":
    sys.exit(main())
