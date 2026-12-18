"""Модуль распознавания: whisper.cpp в рабочем потоке (разделы D6 и D9).

Загрузка библиотеки и модели и первый вызов распознавания (разогрев: в новой
установке он занял 4–6 секунд) идут при запуске в рабочем потоке, чтобы
значок в трее появился без ожидания. Распознавание тоже идёт в рабочем
потоке; результаты складываются в очередь и выдаются главному циклу
вызовом `poll()`.

Ускорение обязательно. Если в библиотеке нет устройства Vulkan, модель не
загружается, а каждая диктовка получает ошибку с причиной. После отказа
повторная загрузка идёт только при смене модели.

Отмена (`cancel()`) не прерывает начатый вызов библиотеки: он длится доли
секунды, его результат отбрасывается. Стоящие в очереди диктовки
отбрасываются сразу.

Работа с библиотекой идёт только через `handy2.whisper`: привязка к ней
остаётся в одном месте.
"""

import queue
import threading

import numpy as np

from handy2 import whisper
from handy2.i18n import t

WARMUP_SECONDS = 0.5
DEFAULT_THREADS = 20


class Transcriber:
    """Распознавание записей моделью Whisper в рабочем потоке."""

    def __init__(self, model_path, language="auto", threads=DEFAULT_THREADS, library_dir=None, api=None, log=None):
        self._api = api if api is not None else whisper
        self._log = log if log is not None else (lambda text: None)
        self._library_dir = library_dir
        self._lock = threading.Lock()
        # Состояние под _lock.
        self._model_path = model_path
        self._language = language
        self._threads = threads
        self._ready = False  # модель загружена и прогрета
        self._unavailable = None  # причина отказа: пока она не снята, загрузка не повторяется
        self._callbacks = {}  # номер диктовки -> (on_done, on_error)
        self._pending = []  # номера диктовок, ждущих рабочего потока
        self._pending_samples = []  # их отсчёты, в том же порядке
        self._active = None  # номер диктовки, которую рабочий поток взял в работу
        self._results = []  # (номер диктовки, текст, ошибка): ждут poll()
        self._cancelled = set()  # номера отменённых диктовок, у которых уже есть результат или он придёт
        self._stopping = False
        self._queue = queue.Queue()  # сигналы рабочему потоку: _WAKE или _STOP
        # Состояние рабочего потока (читается главным только для отчёта).
        self.functions = None
        self.context = None
        self.model_type = ""
        self.load_seconds = None
        self._thread = None

    # Свойства для главного цикла.

    @property
    def model_path(self):
        with self._lock:
            return self._model_path

    @property
    def language(self):
        with self._lock:
            return self._language

    @property
    def threads(self):
        with self._lock:
            return self._threads

    @property
    def ready(self):
        with self._lock:
            return self._ready

    @property
    def unavailable(self):
        with self._lock:
            return self._unavailable

    # Главный цикл.

    def start(self):
        """Запускает рабочий поток: он загружает библиотеку и модель и делает разогрев."""
        with self._lock:
            if self._thread is not None:
                return
            self._thread = threading.Thread(target=self._run, daemon=True, name="handy2-transcriber")
            self._thread.start()
        self._queue.put(_WAKE)

    def transcribe(self, samples, generation, on_done, on_error):
        """Ставит запись в очередь. Результат придёт через poll() в on_done(text) или on_error(text)."""
        with self._lock:
            self._callbacks[generation] = (on_done, on_error)
            if self._unavailable is not None:
                self._results.append((generation, None, self._unavailable))
            elif self._stopping:
                self._results.append((generation, None, t("распознавание остановлено")))
            else:
                self._pending.append(generation)
                self._pending_samples.append(np.array(samples, dtype=np.float32, copy=True))
        self._queue.put(_WAKE)

    def cancel(self):
        """Отменяет все диктовки, результат которых ещё не выдан."""
        with self._lock:
            for generation in self._pending:
                self._callbacks.pop(generation, None)
            self._pending.clear()
            if self._active in self._callbacks:
                self._cancelled.add(self._active)  # начатый вызов: его результат будет отброшен
            self._cancelled.update(generation for generation, _, _ in self._results)

    def poll(self):
        """Отдаёт главному циклу готовые результаты: вызывает on_done или on_error."""
        with self._lock:
            ready, self._results = self._results, []
            deliveries = []
            for generation, text, error in ready:
                if generation in self._cancelled:
                    self._cancelled.discard(generation)
                    self._callbacks.pop(generation, None)
                    continue
                callback = self._callbacks.pop(generation, None)
                if callback is not None:
                    deliveries.append((callback, text, error))
        for (on_done, on_error), text, error in deliveries:
            if error is not None:
                on_error(error)
            else:
                on_done(text)

    def set_language(self, language):
        with self._lock:
            self._language = language

    def set_threads(self, threads):
        with self._lock:
            self._threads = threads

    def set_model(self, model_path):
        """Меняет модель: прежняя выгружается, новая загружается и прогревается.

        Тот же путь после отказа загрузки (файла не было, например до скачивания) пробуется заново.
        """
        with self._lock:
            if model_path == self._model_path and self._unavailable is None:
                return
            self._model_path = model_path
            self._ready = False
            self._unavailable = None  # новая модель: попытка загрузки разрешена
        self._queue.put(_WAKE)

    def shutdown(self, timeout=10):
        """Останавливает рабочий поток и выгружает модель. Возвращает True, если поток завершился."""
        with self._lock:
            thread = self._thread
            if thread is None:
                return True
            self._stopping = True
            waiting = [generation for generation in self._callbacks if generation != self._active]
            stopped = t("распознавание остановлено")
            self._results.extend((generation, None, stopped) for generation in waiting)
            self._pending.clear()
            self._pending_samples.clear()
        self._queue.put(_STOP)
        thread.join(timeout)
        return not thread.is_alive()

    # Рабочий поток.

    def _run(self):
        while True:
            kind, job = self._next()
            if kind == _STOP:
                break
            if kind == "load":
                self._load()
            elif kind == "job":
                self._recognize(job)
        self._unload()

    def _next(self):
        """Ждёт работу. Возвращает (_STOP, None), ("load", None) или ("job", задание)."""
        while True:
            signal = self._queue.get()
            with self._lock:
                if self._stopping:
                    return _STOP, None
                if not self._ready and self._unavailable is None:
                    return "load", None
                if self._pending:
                    self._active = self._pending.pop(0)
                    return "job", (self._active, self._pending_samples.pop(0))

    def _recognize(self, job):
        generation, samples = job
        with self._lock:
            language, threads = self._language, self._threads
            waiting = generation in self._callbacks
            if not waiting:
                self._active = None
        if not waiting:
            return  # отменена, пока стояла в очереди
        try:
            text, _, _ = self._api.transcribe(self.functions, self.context, samples, language, threads)
        except Exception as error:  # noqa: BLE001  ошибка библиотеки не должна убивать рабочий поток
            self._push(generation, None, t("распознавание не удалось: {}", error))
        else:
            self._push(generation, text, None)

    def _load(self):
        """Загружает библиотеку и модель, делает разогрев. При отказе все ждущие диктовки получают ошибку."""
        try:
            with self._lock:
                path, language, threads = self._model_path, self._language, self._threads
            if self.functions is None:
                self.functions = self._api.load_library(self._library_dir)
                if not self._api.gpu_available(self.functions):
                    raise whisper.WhisperError(t("ускорение недоступно: в библиотеке нет устройства Vulkan, нужна видеокарта"))
            if self.context is not None:
                # Контекст снимается только после выгрузки: при ошибке он остаётся для повторной попытки.
                self._api.close_model(self.functions, self.context)
                self.context = None
            try:
                self.context, self.model_type, self.load_seconds = self._api.open_model(self.functions, path)
            except whisper.WhisperError as error:
                raise whisper.WhisperError(t("модель не загружена: {}", error)) from error
            silence = np.zeros(int(self._api.SAMPLE_RATE * WARMUP_SECONDS), dtype=np.float32)
            self._api.transcribe(self.functions, self.context, silence, language, threads)
        except Exception as error:  # noqa: BLE001
            self._fail(str(error), path)
            return
        self._log(t("модель {} ({}) загружена за {:.2f} с, разогрев выполнен", path, self.model_type, self.load_seconds))
        with self._lock:
            # Модель могли сменить во время загрузки: тогда сигнал уже в очереди, и поток загрузит новую.
            self._ready = path == self._model_path

    def _unload(self):
        with self._lock:
            self._ready = False
        context, self.context = self.context, None
        if context is not None:
            try:
                self._api.close_model(self.functions, context)
            except Exception as error:  # noqa: BLE001
                self._log(t("ошибка: модель не выгружена: {}", error))

    def _fail(self, text, path):
        """Отказ в загрузке модели path: ждущие диктовки получают ошибку, новые будут получать её сразу.

        Модель могли сменить во время загрузки: отказ по прежней модели тогда
        только записывается в журнал, а новая загружается по уже поданному сигналу.
        """
        self._log(t("ошибка: {}", text))
        with self._lock:
            if path != self._model_path:
                return
            self._ready = False
            self._unavailable = text
            self._results.extend(
                (generation, None, text) for generation in list(self._callbacks) if generation not in self._cancelled
            )  # обратные вызовы остаются до poll(): он отдаёт по ним ошибку
            self._pending.clear()
            self._pending_samples.clear()

    def _push(self, generation, text, error):
        with self._lock:
            if self._active == generation:
                self._active = None
            self._results.append((generation, text, error))


_WAKE, _STOP = "wake", "stop"
