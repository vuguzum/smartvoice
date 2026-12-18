"""Конечный автомат диктовки (раздел D9 плана).

Один автомат для клавиатуры, окна записи, звука, распознавания и вставки.
Сам он ничего не делает: на каждое событие возвращает список команд,
а сервисы их выполняют. Время передаётся аргументом, поэтому автомат
проверяется таблицами без устройств.

Состояния:
    IDLE           ожидание
    HOLD_PENDING   клавиша нажата, но меньше порога: запись ещё не считается диктовкой
    RECORDING      запись
    TRANSCRIBING   распознавание
    PASTING        вставка текста
    ERROR_SHOW     показ ошибки

Команды (выполняют сервисы):
    START_CAPTURE     начать захват звука
    DISCARD_CAPTURE   остановить захват и отбросить захваченный звук
    TRANSCRIBE        остановить захват и распознать записанное
    CANCEL_WORK       отменить незавершённое распознавание или вставку
    PASTE_TEXT        вставить текст
    SHOW_ERROR        показать ошибку (свойство error_text) и записать её в журнал

Окно записи рисуется по свойству `overlay`, а не по командам: сервис окна
следит за состоянием автомата. Так окно не может остаться открытым или,
наоборот, закрыться на переходе, где команда забыта.

Результаты фоновой работы приходят с номером диктовки (`generation`).
Сервис, выполняющий команду TRANSCRIBE, запоминает номер и возвращает его
в transcribed() или transcription_failed(). Результат отменённой диктовки
с другим номером автомат отбрасывает, в каком бы состоянии он ни был.
Команды выполняются сразу после возврата из метода-события, до следующего
события: иначе номер, прочитанный сервисом позже, может принадлежать уже
другой диктовке.
"""

import enum

HOLD_SECONDS = 0.3  # нажатие короче не считается диктовкой
HOLD_LIMIT_SECONDS = 60.0  # после этого запись останавливается сама
ERROR_SECONDS = 2.0  # ошибка показывается не меньше этого времени


class State(enum.Enum):
    IDLE = "idle"
    HOLD_PENDING = "hold_pending"
    RECORDING = "recording"
    TRANSCRIBING = "transcribing"
    PASTING = "pasting"
    ERROR_SHOW = "error_show"


class Action(enum.Enum):
    START_CAPTURE = "start_capture"
    DISCARD_CAPTURE = "discard_capture"
    TRANSCRIBE = "transcribe"
    CANCEL_WORK = "cancel_work"
    PASTE_TEXT = "paste_text"
    SHOW_ERROR = "show_error"


# Что показывает окно записи в каждом состоянии; None означает «окно закрыто».
# При вставке окно закрыто: надпись «Вставляю» убрана по желанию пользователя (17.12.2026).
OVERLAY = {
    State.IDLE: None,
    State.HOLD_PENDING: None,
    State.RECORDING: "recording",
    State.TRANSCRIBING: "transcribing",
    State.PASTING: None,
    State.ERROR_SHOW: "error",
}

# Состояния, где идёт незавершённая работа: новое нажатие её отменяет.
WORKING = (State.TRANSCRIBING, State.PASTING)
CAPTURING = (State.HOLD_PENDING, State.RECORDING)


class DictationMachine:
    """Автомат последовательности диктовок.

    Событие key_down означает настоящее нажатие: автоповтор клавиатуры
    отсеивается раньше, в модуле клавиатуры.
    """

    def __init__(self):
        self.state = State.IDLE
        self.pressed_at = None  # время последнего нажатия
        self.error_at = None  # время перехода в показ ошибки
        self.error_text = ""
        self.generation = 0  # номер текущей диктовки, растёт с каждым новым началом диктовки

    @property
    def overlay(self):
        return OVERLAY[self.state]

    def key_down(self, now):
        """Настоящее нажатие горячей клавиши."""
        if self.state in WORKING:
            # Новое нажатие отменяет незавершённый результат и начинает новую запись.
            return self._enter(State.HOLD_PENDING, now, Action.CANCEL_WORK, Action.START_CAPTURE)
        if self.state is not State.IDLE:
            # Удержание: состояние не меняется.
            return []
        return self._enter(State.HOLD_PENDING, now, Action.START_CAPTURE)

    def key_up(self, now):
        """Отпускание горячей клавиши."""
        if self.state is State.HOLD_PENDING:
            # Короче порога: захваченный звук отбрасывается.
            return self._enter(State.IDLE, now, Action.DISCARD_CAPTURE)
        if self.state is State.RECORDING:
            return self._enter(State.TRANSCRIBING, now, Action.TRANSCRIBE)
        return []

    def tick(self, now):
        """Вызов таймера: порог удержания, предел записи, срок показа ошибки."""
        if self.state is State.HOLD_PENDING and now - self.pressed_at >= HOLD_SECONDS:
            self.state = State.RECORDING
            return []
        if self.state is State.RECORDING and now - self.pressed_at >= HOLD_LIMIT_SECONDS:
            return self._enter(State.TRANSCRIBING, now, Action.TRANSCRIBE)
        if self.state is State.ERROR_SHOW and now - self.error_at >= ERROR_SECONDS:
            return self._enter(State.IDLE, now)
        return []

    def record_failed(self, now, error):
        """Захват звука не удался: устройство недоступно или отказало."""
        if self.state not in CAPTURING:
            return []
        return self._enter(State.ERROR_SHOW, now, Action.DISCARD_CAPTURE, Action.SHOW_ERROR, text=error)

    def transcribed(self, text, generation):
        """Распознавание диктовки `generation` завершилось текстом."""
        if generation != self.generation or self.state is not State.TRANSCRIBING:
            return []
        if not text or not text.strip():
            return self._enter(State.IDLE, None)
        return self._enter(State.PASTING, None, Action.PASTE_TEXT)

    def transcription_failed(self, now, error, generation):
        if generation != self.generation or self.state is not State.TRANSCRIBING:
            return []
        return self._enter(State.ERROR_SHOW, now, Action.SHOW_ERROR, text=error)

    def pasted(self, generation):
        if generation != self.generation or self.state is not State.PASTING:
            return []
        return self._enter(State.IDLE, None)

    def paste_failed(self, now, error, generation):
        if generation != self.generation or self.state is not State.PASTING:
            return []
        return self._enter(State.ERROR_SHOW, now, Action.SHOW_ERROR, text=error)

    def _enter(self, state, now, *actions, text=""):
        self.state = state
        if state is State.HOLD_PENDING:
            self.generation += 1
            self.pressed_at = now
        if state is State.ERROR_SHOW:
            self.error_at = now
            self.error_text = text
        return list(actions)
