"""Каталоги приложения в домашней папке.

Приложение называлось handy2, пока не получило имя Smart Voice. Старые каталоги
(`~/.local/share/handy2`, `~/.config/handy2`, `~/.local/lib/handy2/lib`) при первом
запуске новой версии переносятся в каталоги `smart-voice`: настройки, журнал и модели
не приходится создавать заново.
"""

import os
from pathlib import Path

NAME = "smart-voice"
DATA_DIR = Path("~/.local/share/smart-voice").expanduser()
CONFIG_DIR = Path("~/.config/smart-voice").expanduser()
LIBRARY_DIR = Path("~/.local/lib/smart-voice/lib").expanduser()
CONFIG_PATH = CONFIG_DIR / "config.json"
LOG_DIR = DATA_DIR / "logs"
MODELS_DIR = DATA_DIR / "models"


def directories(home=None):
    """Пары (старый каталог handy2, новый каталог smart-voice): данные, настройки, библиотека распознавания."""
    base = Path(home).expanduser() if home is not None else Path("~").expanduser()
    local = base / ".local"
    return (
        (local / "share/handy2", local / "share/smart-voice"),
        (base / ".config/handy2", base / ".config/smart-voice"),
        (local / "lib/handy2/lib", local / "lib/smart-voice/lib"),
    )


def migrate(home=None):
    """Переносит данные из каталогов handy2 в smart-voice.

    Возвращает (перенесённые пути, переписан ли путь модели в настройках, ошибки переноса).
    Старого каталога нет: ничего не делается. Нового нет: старый переименовывается целиком.
    Оба есть: переносятся те элементы старого, которых нет в новом (каталоги соединяются
    рекурсивно, файлы нового остаются). Ошибка одного элемента (другая файловая система,
    нет прав) не мешает остальным и попадает в журнал: приложение продолжит работу с тем,
    что перенеслось, а при следующем запуске перенос повторится.
    """
    moved, errors = [], []
    data_ready = False  # каталог данных перенесён: пути в настройках можно переписывать
    for index, (old, new) in enumerate(directories(home)):
        if not old.exists():
            continue
        try:
            moved.extend(_merge(old, new, errors))
        except OSError as error:
            errors.append(f"{old}: {error}")
            continue
        if index == 0:
            data_ready = True
    return moved, _rebase_config(home, errors) if data_ready else False, errors


def _merge(old, new, errors):
    """Переносит содержимое каталога old в new. Возвращает список перенесённых путей; ошибки добавляет в errors."""
    new.parent.mkdir(parents=True, exist_ok=True)
    if not new.exists():
        os.rename(old, new)
        return [new]
    moved = []
    for item in sorted(old.iterdir()):
        target = new / item.name
        try:
            if not target.exists() and not target.is_symlink():
                os.rename(item, target)
                moved.append(target)
            elif item.is_dir() and not item.is_symlink() and target.is_dir():
                moved.extend(_merge(item, target, errors))
        except OSError as error:
            errors.append(f"{item}: {error}")
    try:
        if not any(old.iterdir()):  # опустевший старый каталог убирается
            old.rmdir()
    except OSError as error:
        errors.append(f"{old}: {error}")
    return moved


def _rebase_config(home, errors):
    """Заменяет в файле настроек полные пути к старому каталогу данных новыми.

    Вызывается только после переноса данных; путь переписывается лишь тогда, когда файл
    по новому пути существует. Возвращает True, если файл изменён.
    """
    import json
    import tempfile

    (old_data, new_data), (_, new_config) = directories(home)[:2]
    target = new_config / "config.json"
    if not target.is_file():
        return False
    try:
        values = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(values, dict):
        return False

    def rebase(value):
        if not (isinstance(value, str) and value.startswith(str(old_data) + "/")):
            return value
        candidate = str(new_data) + value[len(str(old_data)):]
        return candidate if Path(candidate).exists() else value

    changed = False
    model = rebase(values.get("model"))
    if model != values.get("model"):
        values["model"] = model
        changed = True
    if isinstance(values.get("model_paths"), list):
        rebased = [rebase(item) for item in values["model_paths"]]
        if rebased != values["model_paths"]:
            values["model_paths"] = rebased
            changed = True
    if not changed:
        return False
    try:
        # Запись через временный файл: прерывание не портит настройки.
        handle, temporary = tempfile.mkstemp(dir=str(target.parent), prefix="config.json.", suffix=".tmp")
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(values, ensure_ascii=False, indent=2) + "\n")
        os.replace(temporary, target)
    except OSError as error:
        errors.append(f"{target}: {error}")
        return False
    return True
