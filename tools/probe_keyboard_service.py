"""Опытная проверка задачи 7.1: сервис клавиатуры и автомат на настоящей клавиатуре.

Звука, окна, распознавания и вставки нет: скрипт печатает каждое изменение
состояния автомата. Останавливается, когда автомат `--count` раз дошёл до
распознавания (нажатие длиннее порога и отпускание) или через `--duration`
секунд.

Пример:
    python tools/probe_keyboard_service.py --duration 30 --count 2
"""

import argparse
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from handy2 import state  # noqa: E402
from handy2.keyboard_service import KeyboardService  # noqa: E402

POLL_SECONDS = 0.02


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Сервис клавиатуры и автомат на настоящей клавиатуре")
    parser.add_argument("--hotkey", default="ctrl+space")
    parser.add_argument("--duration", type=float, default=30, help="секунды до остановки")
    parser.add_argument("--count", type=int, default=1, help="сколько нажатий с удержанием дождаться")
    args = parser.parse_args(argv)
    if not math.isfinite(args.duration) or args.duration <= 0 or args.count < 1:
        parser.error("--duration должно быть конечным числом секунд больше нуля, --count не меньше 1")
    return args


def main(argv=None):
    args = parse_args(argv)
    machine = state.DictationMachine()
    log = print
    last = None
    reached = 0

    service = KeyboardService(lambda now: machine.key_down(now), lambda now: machine.key_up(now), hotkey=args.hotkey, report=log)
    started = service.clock()
    try:
        while service.clock() - started < args.duration:
            service.poll(POLL_SECONDS)
            machine.tick(service.clock())
            if machine.state is not last:
                last = machine.state
                log(f"{service.clock() - started:7.3f} с  {machine.state.value}")
                if machine.state is state.State.TRANSCRIBING:
                    reached += 1
                    if reached >= args.count:
                        break
    except KeyboardInterrupt:
        pass
    finally:
        service.close()
    log(f"состояние в конце: {machine.state.value}, нажатий с удержанием: {reached}")
    return 0 if reached >= args.count else 1


if __name__ == "__main__":
    sys.exit(main())
