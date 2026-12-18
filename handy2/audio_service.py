"""Сервис звука: запись с микрофона для диктовки (раздел D5, спецификация audio-capture).

Звук пишется из callback-функции PortAudio в кольцевой буфер, чтение по
запросу. Частота 16 кГц, один канал, отсчёты float32.

Устройство выбирается по имени: номер устройства меняется между запусками.
Если устройство не задано в настройках, берётся системный источник записи
по умолчанию: его внутреннее имя из `wpctl inspect @DEFAULT_AUDIO_SOURCE@`
совпадает с именем устройства PulseAudio в PortAudio. В журнал идёт то же
имя, которое показывает `wpctl status`.

Ошибки устройства не попадают в главный цикл как исключения: текст ошибки
сохраняется и забирается вызовом `poll()`, который делает главный цикл.
"""

import math
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import sounddevice as sd

from handy2.i18n import t

RATE, CHANNELS = 16000, 1
MAX_SECONDS = 62  # предел удержания 60 с с запасом на задержку отпускания
STALL_SECONDS = 2.0  # нет данных дольше: устройство отключилось или зависло
OPEN_TIMEOUT_SECONDS = 5.0
DEFAULT_SILENCE_DB = -30.0
SERVER_HOST = "PulseAudio"  # устройства этого сервера пишут 16 кГц; «сырые» устройства ALSA (hw:N,M) не пишут
WPCTL = "wpctl"
SOURCE_LINE = re.compile(r"^\s*[│├─\s]*\*?\s*(\d+)\.\s+(.+?)\s+\[vol")
NODE_FIELD = re.compile(r'(node\.(?:name|description)) = "(.*)"')


class RingBuffer:
    """Потокобезопасный кольцевой буфер отсчётов: перезаписывает старые данные."""

    def __init__(self, capacity):
        self._data = np.zeros(capacity, dtype=np.float32)
        self._lock = threading.Lock()
        self._start = 0  # позиция самых старых данных
        self._size = 0

    def write(self, samples):
        """Дописывает отсчёты; при переполнении самые старые затираются."""
        samples = np.asarray(samples, dtype=np.float32).reshape(-1)
        count = min(samples.size, self._data.size)
        if not count:
            return
        samples = samples[-count:]  # при переполнении лишнее отбрасывается с начала
        with self._lock:
            capacity = self._data.size
            end = (self._start + self._size) % capacity
            first = min(count, capacity - end)
            self._data[end:end + first] = samples[:first]
            self._data[:count - first] = samples[first:]
            if self._size + count > capacity:
                # Буфер заполнен целиком: самые старые данные начинаются сразу за записью.
                self._start = (end + count) % capacity
            self._size = min(self._size + count, capacity)

    def read(self):
        """Копия содержимого в порядке записи, от старых к новым."""
        with self._lock:
            if self._size == self._data.size:
                end = self._start
                return np.concatenate((self._data[end:], self._data[:end]))
            return self._data[self._start:self._start + self._size].copy()

    def clear(self):
        with self._lock:
            self._start, self._size = 0, 0

    def __len__(self):
        with self._lock:
            return self._size


def dbfs(value):
    """Уровень относительно полной шкалы в децибелах; для нуля минус бесконечность."""
    return 20 * math.log10(value) if value > 0 else -math.inf


def peak_dbfs(samples):
    """Размах записи в децибелах. Отсчёты NaN и Inf не считаются сигналом."""
    finite = np.asarray(samples, dtype=np.float64)
    finite = finite[np.isfinite(finite)]
    return dbfs(float(np.abs(finite).max())) if finite.size else -math.inf


def is_empty(samples, threshold_db=DEFAULT_SILENCE_DB):
    """True, если запись пустая: размах ни разу не превысил порог."""
    return peak_dbfs(samples) <= threshold_db


def input_devices():
    """Устройства с входным каналом: (номер, сервер, каналы, частота, имя)."""
    try:
        devices = sd.query_devices()
        return [
            (d["index"], sd.query_hostapis(d["hostapi"])["name"], d["max_input_channels"], int(d["default_samplerate"]), d["name"])
            for d in devices
            if d["max_input_channels"] > 0
        ]
    except sd.PortAudioError as error:
        raise AudioError(t("звуковой сервер недоступен: {}", error)) from error


def is_monitor(name):
    """Монитор выхода: не микрофон, в список устройств записи не попадает."""
    return name.endswith(".monitor")


def default_source(wpctl=WPCTL):
    """Системный источник записи по умолчанию: (имя для журнала, внутреннее имя).

    Имя для журнала совпадает с тем, что показывает `wpctl status`.
    Бросает AudioError, если источник определить не удалось.
    """
    try:
        result = subprocess.run([wpctl, "inspect", "@DEFAULT_AUDIO_SOURCE@"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as error:
        raise AudioError(t("системный источник записи не определён: {}", error)) from error
    fields = {}
    for line in result.stdout.splitlines():
        for key in ("node.description", "node.name"):
            if key in line and '"' in line:
                fields[key] = line.split('"')[1]
    if "node.description" not in fields or "node.name" not in fields:
        raise AudioError(t("системный источник записи не задан"))
    return fields["node.description"], fields["node.name"]


def server_devices(devices=None):
    """Устройства для записи: источники звукового сервера без мониторов выхода.

    «Сырые» устройства ALSA (например `hw:0,0`) в список не попадают: они
    отказывают на частоте 16 кГц («Invalid sample rate»).
    """
    devices = input_devices() if devices is None else devices
    return [d for d in devices if d[1] == SERVER_HOST and not is_monitor(d[4])]


def device_descriptions(wpctl=WPCTL):
    """Источники звука с понятными именами: [(источник по умолчанию, внутреннее имя, описание)].

    Имена берутся из `wpctl status`, внутренние имена из `wpctl inspect`.
    При любой ошибке возвращается пустой список: список устройств тогда
    показывает внутренние имена.
    """
    try:
        status = subprocess.run([wpctl, "status"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    sources, section, in_sources = [], None, False
    for line in status.splitlines():
        if not line.startswith((" ", "│", "├")):  # заголовки разделов: Audio, Video, Settings
            section, in_sources = line.strip(), False
        elif section == "Audio":
            if "Sources:" in line:
                in_sources = True
            elif re.search(r"\S:$", line):  # следующий подраздел: Sinks, Filters
                in_sources = False
            elif in_sources:
                match = SOURCE_LINE.match(line)
                if match:
                    is_default = "*" in line[: line.find(match.group(1))]
                    sources.append([is_default, None, match.group(2).strip(), int(match.group(1))])
    if not sources:
        return []
    # `wpctl inspect` с несколькими идентификаторами печатает только первый объект,
    # поэтому запрос идёт по одному на источник, одновременно.
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        texts = list(pool.map(lambda source: _inspect(source[3], wpctl), sources))
    result = []
    for (is_default, _, description, identifier), text in zip(sources, texts, strict=True):
        found = dict(NODE_FIELD.findall(text))
        if "node.name" in found:
            result.append((is_default, found["node.name"], found.get("node.description") or description))
    return result


def _inspect(identifier, wpctl):
    """Ответ `wpctl inspect` для одного объекта; пустая строка при ошибке или отказе."""
    try:
        return subprocess.run([wpctl, "inspect", str(identifier)], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def resolve_device(query=""):
    """Номер и имя устройства записи.

    `query` это часть имени из настроек или пусто (системное устройство).
    Поиск идёт только по источникам звукового сервера: мониторы выходов и
    «сырые» устройства ALSA в него не попадают.
    """
    devices = server_devices()
    if not devices:
        raise AudioError(t("источники записи звукового сервера не найдены"))
    if not query:
        description, node_name = default_source()
        for index, _, _, _, name in devices:
            if name == node_name:
                return index, description
        raise AudioError(t("устройство записи «{}» не найдено среди устройств звука", description))
    wanted = query.lower()
    matches = [d for d in devices if wanted in d[4].lower() and not is_monitor(d[4])]
    if not matches:
        raise AudioError(t("устройства записи с именем «{}» нет", query))
    if len(matches) > 1:
        names = "; ".join(f"{d[0]}: {d[4]}" for d in matches)
        raise AudioError(t("имя «{}» подходит нескольким устройствам: {}. Укажите точнее", query, names))
    return matches[0][0], matches[0][4]


class AudioError(Exception):
    """Устройство записи недоступно или отказало."""


def quiet_close(stream):
    """Останавливает и закрывает поток, не поднимая исключений: закрытие идёт и после неудачной остановки."""
    try:
        stream.stop()
    except Exception:  # noqa: BLE001
        pass
    try:
        stream.close()
    except Exception:  # noqa: BLE001
        pass


class AudioService:
    """Захват звука по командам автомата: start, discard, stop."""

    def __init__(self, device_query="", threshold_db=DEFAULT_SILENCE_DB, log=None, clock=None, opener=None, resolver=None):
        self.device_query = device_query
        self.threshold_db = threshold_db
        self.log = log if log is not None else (lambda text: None)
        self.clock = clock if clock is not None else time.monotonic
        self._opener = opener if opener is not None else self._open_stream
        self._resolver = resolver if resolver is not None else resolve_device
        self.buffer = RingBuffer(RATE * MAX_SECONDS)
        self.stream = None
        self.device_name = ""
        self._failure = None  # текст ошибки, ждущий передачи в главный цикл
        self._session = 0  # номер захвата: отсчёты прежних захватов не принимаются
        self._closers = []  # нити, закрывающие прежние потоки звука
        self._last_data = None
        self._lock = threading.Lock()

    @property
    def capturing(self):
        return self.stream is not None

    def poll(self):
        """Возвращает текст ошибки устройства или None. Вызывает главный цикл.

        Здесь же замечается устройство, которое замолчало во время записи.
        """
        if self.stream is not None:
            with self._lock:
                last = self._last_data
            if last is not None and self.clock() - last > STALL_SECONDS:
                self._fail(t("устройство записи перестало давать данные, возможно, оно отключено"))
                self.discard()
        failure, self._failure = self._failure, None
        if failure is not None and self.stream is not None:
            self.discard()
        return failure

    def start(self):
        """Начинает захват. При ошибке захват не начинается, текст ошибки отдаёт poll()."""
        self.discard()
        self._failure = None
        try:
            index, name = self._resolver(self.device_query)
            self.device_name = name
            session = self._session
            stream = self._opener(index, lambda *args: self._callback(session, *args))
        except Exception as error:  # noqa: BLE001  ошибка устройства не должна уходить в главный цикл
            self._fail(t("запись не начата: {}", error))
            return
        with self._lock:
            self._last_data = self.clock()  # до присваивания stream, иначе poll() увидит захват без времени
        self.stream = stream
        self.log(t("запись начата, устройство {}", name))

    def discard(self):
        """Останавливает захват и отбрасывает записанное. Безопасна и без захвата."""
        self._end_capture()
        stream, self.stream = self.stream, None
        if stream is not None:
            self._close(stream)
        self.buffer.clear()

    def stop(self):
        """Останавливает захват и возвращает записанные отсчёты float32."""
        self._end_capture()
        stream, self.stream = self.stream, None
        if stream is None:
            return np.zeros(0, dtype=np.float32)
        self._close(stream)
        return self.buffer.read()

    def is_empty(self, samples):
        return is_empty(samples, self.threshold_db)

    def _end_capture(self):
        """Закрывает текущий захват для новых отсчётов (под той же блокировкой, что и запись)."""
        with self._lock:
            self._session += 1

    def _callback(self, session, indata, frames, clock, status):
        if not indata.size:
            return
        # Проверка номера и запись атомарны относительно discard() и stop():
        # поток прежнего захвата закрывается не сразу и может присылать кадры.
        with self._lock:
            if session != self._session:
                return
            self.buffer.write(indata)
            self._last_data = self.clock()
        # Флаги PortAudio (переполнение и подобные) записи не мешают, в журнал не пишутся.

    def _open_stream(self, index, callback):
        """Открывает поток в отдельной нити со сроком: открытие один раз зависло надолго."""
        done = threading.Event()
        box = {}

        def worker():
            stream = None
            try:
                stream = sd.InputStream(device=index, samplerate=RATE, channels=CHANNELS, dtype="float32", callback=callback)
                stream.start()
                if box.get("abandoned"):
                    quiet_close(stream)  # главный цикл уже отказался ждать: микрофон не должен остаться занят
                else:
                    box["stream"] = stream
            except Exception as error:  # noqa: BLE001
                box["error"] = error
                if stream is not None:
                    quiet_close(stream)
            finally:
                done.set()

        threading.Thread(target=worker, daemon=True, name="handy2-audio-open").start()
        if not done.wait(OPEN_TIMEOUT_SECONDS):
            box["abandoned"] = True
            raise AudioError(t("устройство записи не отвечает дольше {:g} с при открытии", OPEN_TIMEOUT_SECONDS))
        if "error" in box:
            raise AudioError(t("устройство записи не открыто: {}", box["error"]))
        return box["stream"]

    def _close(self, stream):
        """Закрывает поток в нити-демоне, чтобы главный цикл не завис. Возвращает нить."""
        self._closers = [thread for thread in self._closers if thread.is_alive()]
        thread = threading.Thread(target=quiet_close, args=(stream,), daemon=True, name="handy2-audio-close")
        thread.start()
        self._closers.append(thread)
        return thread

    def shutdown(self):
        """Завершает работу сервиса: останавливает захват и ждёт закрытия потоков звука.

        Вызывается при выходе из приложения: завершать процесс, пока нити
        PulseAudio закрывают поток, нельзя, библиотека падает при остановке.
        """
        self.discard()
        for thread in self._closers:
            thread.join(OPEN_TIMEOUT_SECONDS)
        self._closers = []

    def _fail(self, text):
        self._failure = text
        self.log(t("ошибка: {}", text))
