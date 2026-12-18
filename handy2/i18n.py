"""Язык текстов приложения: русский или английский, выбор один раз при запуске.

Русский выбирается, если он установлен в системе, хотя и не как основной:
в переменных окружения, в списке локалей или в источниках ввода GNOME.
Иначе тексты английские. Тексты в модулях записаны по-русски и обёрнуты `t()`:
при английском языке `t()` заменяет их переводом из таблицы `handy2.en`,
при русском или без перевода возвращает как есть.

Строки с подстановкой записываются шаблоном с `{}`: `t("Не сохранено: {}", problem)`.
"""

import os
import re
import subprocess
import threading

RU = "ru"
EN = "en"

VARIABLES = ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")  # в порядке приоритета
LOCALE_COMMAND = ("locale", "-a")
SOURCES_COMMAND = ("gsettings", "get", "org.gnome.desktop.input-sources", "sources")
COMMAND_TIMEOUT = 2.0

_language = None  # язык, выбранный при запуске; None, пока не выбран
_forced = None  # язык, заданный тестами; если задан, система не читается
_messages = {}  # русские шаблоны с английскими переводами


def _code(name):
    """Код языка из записи вида «ru_RU.UTF-8», «ru» или «ru-RU,ru»; пустая строка, если нет."""
    match = re.match(r"[A-Za-z]+", name.strip())
    return match.group(0).lower() if match else ""


def _environment_russian(environ):
    """Русский язык первым указан хотя бы в одной из переменных окружения."""
    for name in VARIABLES:
        first = environ.get(name, "").split(":", 1)[0]
        if _code(first) == RU:
            return True
    return False


def _locales_russian(lines):
    """В списке локалей (`locale -a`) есть локаль с кодом языка ru."""
    for line in lines:
        if _code(line) == RU:
            return True
    return False


def _sources_russian(text):
    """В источниках ввода GNOME есть русская раскладка: запись вида [('xkb', 'us'), ('xkb', 'ru')]."""
    for layout in re.findall(r"\(\s*['\"]xkb['\"]\s*,\s*['\"]([^'\"]+)['\"]", text):
        if _code(layout.split(":")[0]) == RU:
            return True
    return False


def _run(command):
    """Вывод команды списком строк; пустой список, если команда недоступна или отказала."""
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=COMMAND_TIMEOUT, check=False)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    return result.stdout.splitlines()


def detect_language(environ, locale_lines, input_sources):
    """Выбирает язык по данным системы: `ru` или `en`."""
    if _environment_russian(environ) or _locales_russian(locale_lines) or _sources_russian(input_sources):
        return RU
    return EN


def set_language(language):
    """Задаёт язык напрямую (для тестов); `None` возвращает выбор по системе."""
    if language not in (None, RU, EN):
        raise ValueError(f"Неизвестный язык: {language!r}")
    global _forced
    _forced = language


_lock = threading.Lock()  # язык выбирается один раз, даже если t() впервые позвали из двух потоков


def language():
    """Текущий язык: заданный тестами или выбранный по системе при первом обращении."""
    global _language
    if _forced is not None:
        return _forced
    with _lock:
        if _language is None:
            _language = detect_language(
                dict(os.environ), _run(LOCALE_COMMAND), "\n".join(_run(SOURCES_COMMAND))
            )
    return _language


def use_messages(messages):
    """Добавляет переводы: русские шаблоны с `{}` в ключах, английские строки в значениях."""
    _messages.update(messages)


def t(text, *args, **kwargs):
    """Переводит русский текст на текущий язык и подставляет значения, если они переданы."""
    shown = _messages.get(text, text) if language() == EN else text
    return shown.format(*args, **kwargs) if args or kwargs else shown


from handy2 import en as _en  # в конце файла: переводы не зависят от выбора языка

use_messages(_en.MESSAGES)
