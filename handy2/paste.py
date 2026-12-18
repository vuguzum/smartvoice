"""Вставка: буфер обмена и нажатие Ctrl+V (раздел D8, спецификация text-paste).

Схема рабочего скрипта `handy-paste.py`, перенесённая в приложение:

1. Прочитать прежнее содержимое буфера (через держатель, процесс XWayland).
2. Положить распознанный текст и дождаться готовности держателя.
3. Пауза 700 мс, нажатие `Ctrl+V` от ydotool с теми же кодами и паузами, что
   в рабочем скрипте.
4. Пауза 300 мс, вернуть прежнее содержимое буфера.

Вставки идут строго по одной в рабочем потоке: две последовательности не могут
бороться за буфер. Паузы не задерживают главный цикл. Каждая диктовка попадает
в журнал с числом нажатий вставки, включая ноль. Если ydotool не запустился или
завершился с ошибкой, вставка неуспешна, а распознанный текст остаётся в
буфере: пользователь вставляет его сам.

Отмена: если диктовка отменена до нажатия, нажатие не отправляется, а буфер
возвращается прежним. Начатое нажатие отменить нельзя, его результат просто
не выдаётся.
"""

import json
import subprocess
import sys
import threading
import time

from handy2.i18n import t

CTRL_V = ["29:1", "47:1", "47:0", "29:0"]  # нажать Ctrl, нажать V, отпустить V, отпустить Ctrl
KEY_DELAY_MS = 60
READY_TIMEOUT = 5
ENCODING = dict(encoding="utf-8", errors="replace")  # локаль может быть не задана (автозапуск)


class PasteError(Exception):
    """Буфер обмена или ydotool недоступны, вставка не выполнена."""


def _read_line(stream, timeout):
    """Читает строку с ограничением времени; None, если ответа нет."""
    result = []

    def reader():
        try:
            result.append(stream.readline())
        except (OSError, ValueError):
            result.append("")

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    thread.join(timeout)
    line = result[0] if result else ""
    return line.strip() or None


class Holder:
    """Процесс, который держит текст в буфере обмена."""

    def __init__(self, process):
        self.process = process

    @property
    def alive(self):
        return self.process.poll() is None

    def stop(self):
        """Завершает держатель: после этого текст может исчезнуть из буфера."""
        if not self.alive:
            return
        self.process.terminate()
        try:
            self.process.wait(1)
        except subprocess.TimeoutExpired:
            self.process.kill()


class Clipboard:
    """Буфер обмена через процессы держателя (`python -m handy2.clipboard`)."""

    def __init__(self, runner=None, spawner=None, command=None):
        self._runner = runner if runner is not None else subprocess.run
        self._spawner = spawner if spawner is not None else subprocess.Popen
        self.command = command if command is not None else [sys.executable, "-m", "handy2.clipboard"]

    def read(self):
        """Прежний текст буфера или None, если текста там не было."""
        try:
            result = self._runner(
                self.command + ["read"], capture_output=True, timeout=READY_TIMEOUT, check=True, **ENCODING
            )
            answer = json.loads(result.stdout)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise PasteError(t("буфер обмена не прочитан: {}", error)) from error
        return answer.get("text")

    def hold(self, text):
        """Помещает текст в буфер и ждёт готовости держателя. Возвращает держатель."""
        try:
            process = self._spawner(
                self.command + ["hold"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                **ENCODING,
            )
        except OSError as error:
            raise PasteError(t("держатель буфера не запущен: {}", error)) from error
        try:
            process.stdin.write(text)
            process.stdin.close()
            if _read_line(process.stdout, READY_TIMEOUT) != "ready":
                raise PasteError(t("держатель буфера не подтвердил готовность"))
        except (OSError, ValueError, PasteError) as error:
            process.kill()
            raise PasteError(t("держатель буфера не запущен: {}", error)) from error
        except BaseException:
            process.kill()  # прерывание во время ожидания готовности не должно оставлять держатель
            raise
        return Holder(process)


class Keys:
    """Нажатие вставки через ydotool."""

    def __init__(self, runner=None, key_delay_ms=KEY_DELAY_MS, program="ydotool"):
        self._runner = runner if runner is not None else subprocess.run
        self.command = [program, "key", "-d", str(key_delay_ms)] + CTRL_V

    def press(self):
        """Возвращает (нажатие отправлено, текст ошибки или пусто)."""
        try:
            result = self._runner(self.command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=10, **ENCODING)
        except FileNotFoundError:
            return False, t("ydotool не установлен")
        except subprocess.TimeoutExpired:
            return False, t("ydotool не ответил за 10 с")
        except (OSError, subprocess.SubprocessError) as error:
            return False, t("ошибка запуска ydotool: {}", error)
        if result.returncode != 0:
            detail = (result.stderr or "").strip() or t("код {}", result.returncode)
            return False, t("ошибка ydotool: {}", detail)
        return True, ""


_STOP = object()


class Paster:
    """Вставка распознанного текста: по одной в рабочем потоке."""

    def __init__(self, before_ms=700, restore_ms=300, log=None, clipboard=None, keys=None, sleep=None):
        self._before = before_ms / 1000
        self._restore = restore_ms / 1000
        self._log = log if log is not None else (lambda text: None)
        self._clipboard = clipboard if clipboard is not None else Clipboard()
        self._keys = keys if keys is not None else Keys()
        self._sleep = sleep if sleep is not None else time.sleep
        self._lock = threading.Lock()
        self._callbacks = {}  # номер диктовки -> (on_done, on_error)
        self._results = []  # (номер диктовки, текст ошибки или None)
        self._cancelled = set()
        self._holder = None  # последний запущенный держатель буфера
        self._stopping = False
        self._wake = threading.Event()
        self._queue = []  # (номер диктовки, текст): ждут рабочего потока
        self._active = None  # номер диктовки в работе
        self._thread = threading.Thread(target=self._run, daemon=True, name="handy2-paste")
        self._thread.start()

    def paste(self, text, generation, on_done, on_error):
        """Ставит вставку. Результат придёт через poll(): on_done() или on_error(text)."""
        with self._lock:
            self._callbacks[generation] = (on_done, on_error)
            if not text or not text.strip():
                self._results.append((generation, t("распознан пустой текст")))
                queued, note = False, t("диктовка {}: нажатий вставки: 0, нечего вставлять", generation)
            elif self._stopping:
                self._results.append((generation, t("вставка остановлена")))
                queued, note = False, t("диктовка {}: нажатий вставки: 0, вставка остановлена", generation)
            else:
                self._queue.append((generation, text))
                self._wake.set()
                queued, note = True, t("диктовка {}: текст для вставки, символов {}", generation, len(text))
        self._log(note)
        return queued

    def cancel(self):
        """Отменяет диктовки, результат которых ещё не выдан; не начатые нажатия не отправляются."""
        with self._lock:
            self._cancelled.update(self._callbacks)
            self._cancelled.update(generation for generation, _ in self._results)
            self._wake.set()

    def poll(self):
        """Отдаёт главному циклу готовые результаты. Ошибка в обратном вызове не мешает остальным."""
        with self._lock:
            ready, self._results = self._results, []
            deliveries = []
            for generation, error in ready:
                if generation in self._cancelled:
                    self._cancelled.discard(generation)
                    self._callbacks.pop(generation, None)
                    continue
                callback = self._callbacks.pop(generation, None)
                if callback is not None:
                    deliveries.append((callback, error))
        for (on_done, on_error), error in deliveries:
            try:
                on_error(error) if error is not None else on_done()
            except Exception as failure:  # noqa: BLE001  обратный вызов относится к главному циклу
                self._log(t("ошибка: обработчик результата вставки: {!r}", failure))

    def shutdown(self, timeout=30):
        """Дожидается рабочего потока и завершает держатель буфера. Возвращает True, если поток завершился.

        Если поток не завершился за timeout, держатель не трогается: вставка ещё идёт.
        """
        with self._lock:
            self._stopping = True
            self._queue.clear()
        self._wake.set()
        self._thread.join(timeout)
        if self._thread.is_alive():
            self._log(t("вставка не завершилась за отведённое время, держатель буфера оставлен"))
            return False
        with self._lock:
            holder = self._holder
            self._holder = None
        if holder is not None:
            holder.stop()
        return True

    # Рабочий поток: всё ниже выполняется только в нём, без блокировки.

    def _run(self):
        while True:
            job = self._next()
            if job is _STOP:
                return
            generation, text = job
            try:
                error = self._sequence(generation, text)
            except Exception as failure:  # noqa: BLE001  рабочий поток не должен погибать
                error = t("вставка не удалась: {}", failure)
                self._log(t("диктовка {}: нажатий вставки: 0, {!r}", generation, failure))
            with self._lock:
                self._active = None
                self._results.append((generation, error))

    def _next(self):
        while True:
            with self._lock:
                if self._stopping:
                    return _STOP
                # Отменённые задания пропускаются: их результаты poll() отбросит.
                self._queue = [item for item in self._queue if item[0] not in self._cancelled]
                if self._queue:
                    generation, text = self._queue.pop(0)
                    self._active = generation
                    return generation, text
                self._wake.clear()
            # Задание могли добавить после проверки: проверяем ещё раз после сигнала.
            self._wake.wait(5)

    def _cancelled_now(self, generation):
        with self._lock:
            return generation in self._cancelled

    def _sequence(self, generation, text):
        """Выполняет шаги D8. Возвращает текст ошибки или None."""
        tag = t("диктовка {}: ", generation)
        try:
            previous = self._clipboard.read()
        except PasteError as failure:
            previous = None
            self._log(t("{}{}, прежний буфер не сохранён", tag, failure))
        self._release_holder()  # прежний текст прочитан: его держатель больше не нужен
        try:
            holder = self._clipboard.hold(text)
        except PasteError as failure:
            self._log(t("{}{}, нажатий вставки: 0", tag, failure))
            return str(failure)
        with self._lock:
            self._holder = holder
        self._log(t("{}текст в буфере обмена, символов {}", tag, len(text)))
        self._sleep(self._before)
        if self._cancelled_now(generation):
            self._restore_previous(tag, holder, previous)
            self._log(t("{}диктовка отменена, нажатий вставки: 0", tag))
            return t("вставка отменена")
        alive = holder.alive
        state = t("запущен") if alive else t("завершён")
        self._log(t("{}держатель буфера {} в момент нажатия", tag, state))
        pressed, failure = self._keys.press()
        self._log(t("{}нажатий вставки: {}", tag, int(pressed)) + (f", {failure}" if failure else ""))
        if not pressed:
            self._log(t("{}текст остаётся в буфере обмена", tag))
            return t("вставка не удалась: {}", failure)
        self._sleep(self._restore)
        self._restore_previous(tag, holder, previous)
        return None

    def _restore_previous(self, tag, holder, previous):
        if previous is None:
            holder.stop()
            self._log(t("{}текста в буфере до диктовки не было (либо там было нетекстовое содержимое), держатель завершён", tag))
            return
        try:
            restored = self._clipboard.hold(previous)
        except PasteError as failure:
            self._log(t("{}прежний текст не возвращён: {}; держатель текста оставлен в буфере", tag, failure))
            return
        with self._lock:
            self._holder = restored
        holder.stop()
        self._log(t("{}прежний текст возвращён в буфер обмена, держатель текста завершён", tag))

    def _release_holder(self):
        """Завершает держатель, оставшийся от прошлой диктовки (только из рабочего потока)."""
        with self._lock:
            holder, self._holder = self._holder, None
        if holder is not None:
            holder.stop()
