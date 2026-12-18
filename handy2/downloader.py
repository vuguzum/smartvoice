"""Скачивание модели по умолчанию при первом запуске (спецификация model-download).

Модель large v3 Q8_0 лежит в репозитории `terriblekiwi/whisper-large-v3-whispercpp-q8_0`
на Hugging Face. Файл качается во временный `<имя>.part` рядом с местом модели и
докачивается с того места, где оборвался; сервер отдаёт диапазоны байтов.
Готовый файл должен иметь известный размер и контрольную сумму SHA-256, иначе
временный файл удаляется. Файл модели появляется в каталоге только после проверки.

`fetch()` качает синхронно и ничего не знает о потоках. `ModelDownloader` делает
то же в рабочем потоке и складывает события в очередь, которую читает главный
поток в `poll()`.
"""

import hashlib
import os
import queue
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from handy2.i18n import t
from handy2.models import KNOWN

CHUNK = 1 << 18  # блок чтения, 256 КиБ: остановка и ход загрузки проверяются не реже
TIMEOUT = 30  # секунды на соединение и на чтение блока
PART_SUFFIX = ".part"

DONE = "done"
STOPPED = "stopped"


class DownloadError(Exception):
    """Модель не получена; текст причины показывается пользователю."""


def missing(path):
    """True, если файла модели нет на месте."""
    return not Path(path).is_file()


def source_for(path):
    """Известная модель для файла `path`: адрес, размер и SHA-256; None, если модель не известна."""
    return KNOWN.get(Path(path).name)


def _connect(request, opener):
    try:
        return opener(request, timeout=TIMEOUT)
    except urllib.error.HTTPError as error:  # 404, 416, превышение лимита запросов
        raise DownloadError(t("сервер модели ответил ошибкой: HTTP {}", error.code)) from error
    except OSError as error:  # urllib.error.URLError и ошибки сокета
        raise DownloadError(t("сервер модели недоступен: {}", error)) from error


def _read(response, count):
    """Один блок данных; `read1` возвращает то, что уже пришло, и не ждёт заполнения блока."""
    read = response.read1 if hasattr(response, "read1") else response.read
    try:
        return read(count)
    except OSError as error:
        raise DownloadError(t("соединение оборвалось: {}", error)) from error


def _digest_of_part(part):
    """Контрольная сумма уже скачанной части: докачанный файл проверяется целиком."""
    digest = hashlib.sha256()
    with open(part, "rb") as stream:
        while True:
            block = stream.read(CHUNK)
            if not block:
                return digest
            digest.update(block)


def fetch(
    path,
    progress=None,
    should_stop=None,
    url=None,
    size=None,
    sha256=None,
    opener=urllib.request.urlopen,
):
    """Качает файл `url` в `path`. Возвращает DONE, STOPPED или бросает DownloadError.

    Адрес, размер и сумма по умолчанию берутся из известных моделей по имени файла.

    progress(done, size) вызывается после каждого блока. should_stop() проверяется
    перед каждым блоком: при True докачка прекращается, `.part` остаётся для следующего запуска.
    """
    target = Path(path)
    if target.is_file():
        return DONE  # модель уже есть, размер проверяется при загрузке модели
    source = source_for(target)
    if url is None or size is None or sha256 is None:
        if source is None:
            raise DownloadError(t("адрес модели не известен: {}", target.name))
        url = url if url is not None else source.url
        size = size if size is not None else source.size
        sha256 = sha256 if sha256 is not None else source.sha256
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + PART_SUFFIX)
    done = part.stat().st_size if part.exists() else 0
    if done > size:  # остаток чужого файла
        part.unlink(missing_ok=True)
        done = 0
    digest = _digest_of_part(part) if done else hashlib.sha256()
    if done < size:
        try:
            response = _connect(urllib.request.Request(url, headers={"Range": f"bytes={done}-"} if done else {}), opener)
        except DownloadError:
            if not done:
                raise
            part.unlink(missing_ok=True)  # докачка отклонена (например, HTTP 416): сначала
            done, digest = 0, hashlib.sha256()
            response = _connect(urllib.request.Request(url), opener)
        if done and not _continues(response, done):  # ответ не с того места: сначала
            response.close()
            part.unlink(missing_ok=True)
            done, digest = 0, hashlib.sha256()
            response = _connect(urllib.request.Request(url), opener)
        with open(part, "ab") as stream, response:
            while done < size:
                if should_stop is not None and should_stop():
                    return STOPPED
                block = _read(response, CHUNK)
                if not block:
                    break
                stream.write(block)
                digest.update(block)
                done += len(block)
                if progress is not None:
                    progress(done, size)
    if done != size:
        raise DownloadError(t("соединение оборвалось: {} байт из {}", done, size))  # `.part` остаётся для докачки
    if digest.hexdigest() != sha256:
        part.unlink(missing_ok=True)
        raise DownloadError(t("скачанный файл не совпал с моделью: {} байт из {}", done, size))
    os.replace(part, target)
    return DONE


def _continues(response, done):
    """Ответ 206 с продолжением от байта done (заголовок Content-Range: bytes done-.../size)."""
    return response.status == 206 and response.headers.get("Content-Range", "").startswith(f"bytes {done}-")


class ModelDownloader:
    """Скачивание модели в рабочем потоке; события читаются главным потоком в `poll()`."""

    def __init__(self, path, log=None, fetcher=fetch):
        self.path = str(path)
        self._log = log if log is not None else (lambda text: None)
        self._fetch = fetcher
        self._events = queue.Queue()
        self._percent = None
        self._stopped = False
        self._thread = None
        self.finished = False

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        """Начинает загрузку. Повторный вызов ничего не делает."""
        if self._thread is not None:
            return
        self._log(t("модель скачивается: {}", self.path))
        self._thread = threading.Thread(target=self._run, name="handy2-download", daemon=True)
        self._thread.start()

    def cancel(self):
        """Просит остановить загрузку; недокачанное остаётся в `.part`."""
        self._stopped = True

    def wait(self, timeout):
        """Ждёт остановки потока после `cancel()`."""
        if self._thread is not None:
            self._thread.join(timeout)

    def shutdown(self, timeout=5):
        """Останавливает загрузку при выходе. Возвращает False, если поток не завершился за `timeout` секунд."""
        self.cancel()
        self.wait(timeout)
        return not self.running

    def _run(self):
        started = time.monotonic()
        try:
            result = self._fetch(self.path, progress=self._progress, should_stop=lambda: self._stopped)
        except Exception as error:  # noqa: BLE001  любая ошибка загрузки не должна ронять приложение
            reason = str(error) if isinstance(error, DownloadError) else repr(error)
            self._log(t("модель не скачана: {}", reason))
            self._events.put(("failed", reason))
        else:
            if result == DONE:
                self._log(t("модель скачана: {}, {} с", self.path, time.monotonic() - started))
            else:
                self._log(t("скачивание модели остановлено"))
            self._events.put((result, None))

    def _progress(self, done, size):
        percent = done * 100 // size
        if percent != self._percent:
            self._percent = percent
            self._events.put(("progress", percent))

    def poll(self, on_event):
        """Отдаёт накопившиеся события on_event(вид, значение): progress, done, failed, stopped.

        Возвращает False, когда загрузка закончилась и все события отданы.
        """
        while True:
            try:
                kind, value = self._events.get_nowait()
            except queue.Empty:
                break
            on_event(kind, value)
            if kind != "progress":
                self.finished = True
        return not self.finished
