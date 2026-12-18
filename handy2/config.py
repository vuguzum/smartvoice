"""Настройки приложения: чтение и запись `~/.config/smart-voice/config.json`.

Окно настроек меняет сочетание клавиш, модель, язык, устройство записи
и положение окна записи. Интервалы вставки (раздел D8) и дополнительные
пути к файлам моделей меняются правкой файла и действуют после перезапуска.

Файл с ошибкой формата не читается по частям: приложение берёт настройки
по умолчанию, а повреждённый файл сохраняется рядом как `config.json.broken`.
Неизвестные параметры пропускаются: так файл от другой версии приложения
не теряет остальные настройки.
"""

import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from handy2 import keys, paths
from handy2.i18n import t

CONFIG_PATH = paths.CONFIG_PATH
BROKEN_SUFFIX = ".broken"

DEFAULT_HOTKEY = "ctrl+space"
LANGUAGES = ("auto", "ru", "en")  # «Авто», «русский», «английский»
OVERLAY_POSITIONS = ("bottom", "corner")  # низ по центру, правый верхний угол
DEFAULT_MODEL = "ggml-whisper-large-v3-q8_0.bin"


@dataclass
class Config:
    hotkey: str = DEFAULT_HOTKEY
    model: str = DEFAULT_MODEL  # имя файла в каталоге моделей или полный путь
    language: str = "auto"
    device: str = ""  # часть имени устройства записи; пусто означает системное
    overlay_position: str = "bottom"
    paste_delay_ms: int = 700  # пауза перед нажатием вставки
    restore_delay_ms: int = 300  # пауза до возврата прежнего буфера обмена
    silence_threshold_db: float = -30.0  # порог пустой записи, размах в децибелах относительно полной шкалы
    model_paths: tuple = ()  # дополнительные пути к файлам моделей
    trailing_space: bool = False  # добавлять пробел после вставленного текста


def default_config():
    return Config()


def unknown_parameters(data):
    """Имена параметров, которых нет в Config."""
    known = {item.name for item in fields(Config)}
    return sorted(set(data) - known)


def validate(data):
    """Проверяет словарь настроек. Возвращает текст первой найденной ошибки или None."""
    if not isinstance(data, dict):
        return t("настройки должны быть объектом JSON")
    hotkey = data.get("hotkey", DEFAULT_HOTKEY)
    if not isinstance(hotkey, str):
        return t("hotkey должно быть строкой")
    try:
        keys.parse_hotkey(hotkey)
    except ValueError as error:
        return str(error)
    for name, allowed in (("language", LANGUAGES), ("overlay_position", OVERLAY_POSITIONS)):
        if data.get(name, allowed[0]) not in allowed:
            return t("{} должно быть одним из: {}", name, ", ".join(allowed))
    model = data.get("model", DEFAULT_MODEL)
    if not isinstance(model, str) or not model.strip():
        return t("model должно быть непустой строкой")
    if not isinstance(data.get("device", ""), str):
        return t("device должно быть строкой")
    for name, default in (("paste_delay_ms", 700), ("restore_delay_ms", 300)):
        value = data.get(name, default)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return t("{} должно быть целым числом миллисекунд не меньше нуля", name)
    threshold = data.get("silence_threshold_db", -30.0)
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
        return t("silence_threshold_db должно быть числом децибел")
    if not math.isfinite(threshold) or not -200 < threshold <= 0:
        return t("silence_threshold_db должно быть больше минус 200 и не больше нуля")
    paths = data.get("model_paths", ())
    if not isinstance(paths, (list, tuple)) or not all(isinstance(item, str) and item.strip() for item in paths):
        return t("model_paths должно быть списком непустых строк")
    if not isinstance(data.get("trailing_space", False), bool):
        return t("trailing_space должно быть true или false")
    return None


def from_dict(data):
    """Собирает Config из проверенного словаря настроек."""
    values = dict(data)
    values["hotkey"] = str(keys.parse_hotkey(values.get("hotkey", DEFAULT_HOTKEY)))
    values["model_paths"] = tuple(values.get("model_paths", ()))
    if "silence_threshold_db" in values:
        values["silence_threshold_db"] = float(values["silence_threshold_db"])
    names = {item.name for item in fields(Config)}
    return Config(**{name: value for name, value in values.items() if name in names})


def load(path=None):
    """Читает настройки с диска.

    Возвращает (config, note): note это текст для журнала или None, когда
    замечаний нет. При ошибке формата возвращаются настройки по умолчанию,
    а повреждённый файл переименовывается в `config.json.broken`.
    """
    path = Path(path) if path else CONFIG_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default_config(), None
    except UnicodeDecodeError:
        return _broken(path, t("файл настроек {} сохранён не в кодировке UTF-8", path))
    except OSError as error:
        return default_config(), t("файл настроек не прочитан: {}", error)
    try:
        data = json.loads(text)
        problem = validate(data)
    except ValueError as error:  # ошибка JSON
        return _broken(path, t("файл настроек {} не разобран: {}", path, error))
    if problem is not None:
        return _broken(path, t("файл настроек {} повреждён: {}", path, problem))
    unknown = unknown_parameters(data)
    note = None
    if unknown:
        note = t("в файле настроек пропущены неизвестные параметры: {}", ", ".join(unknown))
    return from_dict(data), note


def _broken(path, reason):
    """Заменяет повреждённый файл настройками по умолчанию и описывает это для журнала."""
    try:
        os.replace(path, path.with_name(path.name + BROKEN_SUFFIX))
        note = t("{}. Взять настройки по умолчанию, повреждённый файл сохранён как {}{}", reason, path.name, BROKEN_SUFFIX)
    except OSError as error:
        note = t("{}. Взять настройки по умолчанию, повреждённый файл не перемещён: {}", reason, error)
    return default_config(), note


def save(config, path=None):
    """Записывает настройки на диск целиком.

    Сначала пишется временный файл в том же каталоге, затем заменяет прежний.
    При ошибке записи прежний файл остаётся на месте, временный удаляется.
    """
    path = Path(path) if path else CONFIG_PATH
    problem = validate(asdict(config))
    if problem is not None:
        raise ValueError(problem)
    data = json.dumps(asdict(config), ensure_ascii=False, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
