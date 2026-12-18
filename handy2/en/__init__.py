"""Английские переводы русских текстов приложения, по одному файлу на модуль.

Ключи те же строки, что переданы в `handy2.i18n.t()`; ключ без перевода возвращает русский текст.
"""

import pkgutil


def merge(table, messages):
    """Добавляет переводы в общую таблицу; один текст в двух таблицах должен иметь один перевод."""
    for key, value in messages.items():
        if key in table and table[key] != value:
            raise ValueError(f"Разные переводы текста {key!r}: {table[key]!r} и {value!r}")
    table.update(messages)


MESSAGES = {}

for _module in pkgutil.iter_modules(__path__):
    merge(MESSAGES, __import__(f"{__name__}.{_module.name}", fromlist=[_module.name]).MESSAGES)
