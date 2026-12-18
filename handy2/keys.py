"""Клавиатура: состояние клавиш, разбор сочетания, отбор устройств ввода.

Состояние клавиш и HotkeyWatcher работают с кодами клавиш и проверяются
unit-тестами без настоящей клавиатуры.
"""

from dataclasses import dataclass

from evdev import InputDevice, ecodes, list_devices

from handy2.i18n import t

KEY_UP = 0
KEY_DOWN = 1
KEY_REPEAT = 2

HOTKEY_DOWN = "down"
HOTKEY_UP = "up"

# Имена модификаторов в настройках и коды обеих клавиш каждого модификатора.
MODIFIERS = {
    "ctrl": (ecodes.KEY_LEFTCTRL, ecodes.KEY_RIGHTCTRL),
    "shift": (ecodes.KEY_LEFTSHIFT, ecodes.KEY_RIGHTSHIFT),
    "alt": (ecodes.KEY_LEFTALT, ecodes.KEY_RIGHTALT),
    "super": (ecodes.KEY_LEFTMETA, ecodes.KEY_RIGHTMETA),
}

# Части имени виртуального устройства, через которое приложение само отправляет нажатия.
VIRTUAL_DEVICE_MARKS = ("ydotool",)

# Имена из таблицы клавиш evdev, которые обозначают границы таблицы, а не клавиши.
LIMITS = frozenset({"max", "cnt"})


@dataclass(frozen=True)
class Hotkey:
    """Сочетание: клавиша с необязательными модификаторами."""

    mods: frozenset
    key: int

    def __str__(self):
        parts = [name for name in MODIFIERS if name in self.mods]
        return "+".join(parts + [key_name(self.key)])


def key_name(code):
    """Имя клавиши для настроек: «ctrl», «space», «capslock»."""
    for name, codes in MODIFIERS.items():
        if code in codes:
            return name
    name = ecodes.KEY.get(code)
    if name is None:
        return f"key{code}"
    return name.removeprefix("KEY_").lower()


def parse_hotkey(text):
    """Разбирает запись вида «ctrl+space» или «capslock»."""
    parts = [part.strip().lower() for part in text.split("+")]
    if not text.strip() or not all(parts):
        raise ValueError(t("Пустая часть в сочетании «{}»", text))

    mods = []
    key = None
    for part in parts:
        if part in MODIFIERS:
            if part in mods:
                raise ValueError(t("Модификатор «{}» повторяется в сочетании «{}»", part, text))
            mods.append(part)
            continue
        code = getattr(ecodes, "KEY_" + part.upper(), None)
        # KEY_MAX и KEY_CNT входят в таблицу имён, но клавишами не являются.
        if part in LIMITS or code is None or code not in ecodes.KEY:
            raise ValueError(t("Неизвестная клавиша «{}» в сочетании «{}»", part, text))
        if key is not None:
            raise ValueError(t("В сочетании «{}» больше одной клавиши", text))
        key = code

    if key is None:
        raise ValueError(t("В сочетании «{}» нет клавиши", text))
    return Hotkey(frozenset(mods), key)


def as_hotkey(value):
    """Принимает запись вида «ctrl+space» или готовый Hotkey."""
    if isinstance(value, Hotkey):
        return value
    if isinstance(value, str):
        return parse_hotkey(value)
    raise TypeError(t("Сочетание задаётся строкой или Hotkey, получен {}", type(value).__name__))


class KeyState:
    """Состояние клавиш: повтор при удержании и отпускание без нажатия гасятся."""

    def __init__(self):
        self._down = set()

    def is_down(self, code):
        return code in self._down

    def press(self, code):
        """Возвращает True, если это новое нажатие, а не повтор."""
        if code in self._down:
            return False
        self._down.add(code)
        return True

    def release(self, code):
        """Возвращает True, если клавиша была нажата."""
        if code not in self._down:
            return False
        self._down.discard(code)
        return True

    def modifier_down(self, name):
        return any(code in self._down for code in MODIFIERS[name])


class HotkeyWatcher:
    """Выдаёт одно событие «нажата» и одно «отпущена» на каждое нажатие горячей клавиши.

    Сочетание можно менять между событиями, перезапуск не нужен. Если сочетание
    сменено, пока прежняя клавиша удерживается, её отпускание всё равно даёт
    событие «отпущена»: нажатая клавиша не может остаться висеть нажатой.
    """

    def __init__(self, hotkey, state=None):
        self._state = state if state is not None else KeyState()
        self._hotkey = as_hotkey(hotkey)
        # Код клавиши, для которой выдано событие «нажата» и ещё не выдано «отпущена».
        self._held_key = None

    @property
    def hotkey(self):
        return self._hotkey

    @hotkey.setter
    def hotkey(self, value):
        new = as_hotkey(value)
        if new != self._hotkey:
            self._hotkey = new

    @property
    def active(self):
        """Горячая клавиша нажата и ещё не отпущена."""
        return self._held_key is not None

    @property
    def state(self):
        """Состояние всех клавиш, какое watcher видел до сих пор."""
        return self._state

    def handle(self, code, down):
        """Принимает событие клавиши. Возвращает «down», «up» или None."""
        state = self._state
        if down:
            if not state.press(code):
                return None
            if code == self._hotkey.key and self._held_key is None and self._mods_match():
                self._held_key = code
                return HOTKEY_DOWN
            return None

        if not state.release(code):
            return None
        # Отпускание сверяется с клавишей, которая была нажата, а не с текущим сочетанием.
        if code == self._held_key:
            self._held_key = None
            return HOTKEY_UP
        return None

    def _mods_match(self):
        # Держатся все нужные модификаторы и ни один лишний из известных.
        state = self._state
        return all(state.modifier_down(name) for name in self._hotkey.mods) and not any(
            state.modifier_down(name) for name in MODIFIERS if name not in self._hotkey.mods
        )


def is_virtual(device):
    """Виртуальное устройство, через которое приложение само отправляет нажатия."""
    name = device.name.lower()
    return any(mark in name for mark in VIRTUAL_DEVICE_MARKS)


def is_keyboard(device):
    """Устройство с клавишами-модификаторами: клавиатура, а не мышь или мультимедийные кнопки."""
    keys = device.capabilities().get(ecodes.EV_KEY, ())
    return any(code in keys for codes in MODIFIERS.values() for code in codes)


def find_keyboards(paths=None):
    """Открывает физические клавиатуры.

    Возвращает кортеж (клавиатуры, ошибки), где ошибки, список пар вида (путь, текст),
    перечисляют устройства, которые не удалось открыть. Открытыми остаются
    только клавиатуры, остальные устройства закрываются.
    """
    keyboards = []
    errors = []
    for path in (paths if paths is not None else list_devices()):
        device = None
        try:
            device = InputDevice(path)
            needed = is_keyboard(device) and not is_virtual(device)
        except OSError as error:
            if device is not None:
                device.close()
            errors.append((path, str(error)))
            continue
        if not needed:
            device.close()
            continue
        keyboards.append(device)
    return keyboards, errors
