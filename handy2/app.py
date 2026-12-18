"""Сборка диктовки: автомат и сервисы (раздел D9).

`DictationApp` получает события клавиатуры и таймера, передаёт их автомату
и выполняет возвращённые команды сервисами. Сами сервисы (звук,
распознавание, вставка, окно записи) сюда не входят: они передаются снаружи,
поэтому сборка проверяется с заглушками.

Сервисы:
    audio.start(), audio.discard(), audio.stop() -> отсчёты
    transcriber.transcribe(samples, generation, on_done, on_error), transcriber.cancel()
    paster.paste(text, generation, on_done, on_error), paster.cancel()
    overlay.show(kind, text)    kind: None, «recording», «transcribing», «error»
    log(text)

Результаты распознавания и вставки приходят в on_done(text) или on_done() и
on_error(error, now=None) на главном цикле (рабочий поток кладёт их в очередь
событий). Аргумент now необязательный: время ошибки, без него берётся текущее.
On_done вызывает приложение:
`transcribed(text, generation)` или `transcription_failed(error, generation)`,
`pasted(generation)` или `paste_failed(error, generation)`. Время ошибки
передаётся необязательным аргументом now; без него берётся текущее.
"""

import time

from handy2 import state
from handy2.i18n import t
from handy2.state import Action


class DictationApp:
    """Связывает автомат DictationMachine с сервисами."""

    def __init__(self, audio, transcriber, paster, overlay, log, machine=None):
        self.audio = audio
        self.transcriber = transcriber
        self.paster = paster
        self.overlay = overlay
        self.log = log
        self.machine = machine if machine is not None else state.DictationMachine()
        self.text = ""  # текст последнего принятого результата распознавания
        self.trailing_space = False  # добавлять пробел после текста, чтобы следующая запись не приклеилась
        self._shown = (None, "")  # что уже показано в окне записи
        self.errors = []  # тексты ошибок текущей сессии, для журнала

    # События клавиатуры и таймера.

    def key_down(self, now=None):
        self._handle(self.machine.key_down(self._now(now)))

    def key_up(self, now=None):
        self._handle(self.machine.key_up(self._now(now)))

    def tick(self, now=None):
        self._handle(self.machine.tick(self._now(now)))

    # Результаты фоновой работы (вызываются на главном цикле).

    def transcribed(self, text, generation):
        actions = self.machine.transcribed(text, generation)
        if Action.PASTE_TEXT in actions:
            self.text = text  # текст берётся только у принятого автоматом результата
        self._handle(actions)

    def transcription_failed(self, error, generation, now=None):
        self._handle(self.machine.transcription_failed(self._now(now), error, generation))

    def pasted(self, generation):
        self._handle(self.machine.pasted(generation))

    def paste_failed(self, error, generation, now=None):
        self._handle(self.machine.paste_failed(self._now(now), error, generation))

    def record_failed(self, error, now=None):
        # Сервис звука уже записал ошибку в журнал; здесь она только показывается.
        self._handle(self.machine.record_failed(self._now(now), error), log_errors=False)

    # Внутреннее.

    @staticmethod
    def _now(now):
        return time.monotonic() if now is None else now

    def _handle(self, actions, log_errors=True):
        for action in actions:
            self._execute(action, log_errors)
        self._refresh_overlay()

    def _execute(self, action, log_errors=True):
        machine = self.machine
        if action is Action.START_CAPTURE:
            self.audio.start()
            self.log(t("горячая клавиша нажата"))  # результат захвата напишет сервис звука
        elif action is Action.DISCARD_CAPTURE:
            self.audio.discard()
            self.log(t("короткое нажатие отброшено, захват звука отменён"))
        elif action is Action.TRANSCRIBE:
            started = time.monotonic()
            samples = self.audio.stop()
            generation = machine.generation
            self.log(t("горячая клавиша отпущена, захват звука закончен{}: {:.2f} с, {:.3f} с на остановку", self._device(), len(samples) / 16000, time.monotonic() - started))
            if self.audio.is_empty(samples):
                self.log(t("диктовка {}: пустая запись, распознавание не запускается", generation))
                self._handle(machine.transcribed("", generation))
                return
            self.log(t("диктовка {}: распознавание запущено", generation))
            self.transcriber.transcribe(
                samples,
                generation,
                lambda text: self.transcribed(text, generation),
                lambda error, now=None: self.transcription_failed(error, generation, now),
            )
        elif action is Action.CANCEL_WORK:
            self.log(t("новое нажатие отменило незавершённую работу"))
            self.transcriber.cancel()
            self.paster.cancel()
        elif action is Action.PASTE_TEXT:
            generation = machine.generation
            text = self.text + " " if self.trailing_space else self.text
            self.log(t("диктовка {}: текст принят, символов {}, вставка запущена", generation, len(self.text)))
            self.paster.paste(
                text,
                generation,
                lambda: self.pasted(generation),
                lambda error, now=None: self.paste_failed(error, generation, now),
            )
        elif action is Action.SHOW_ERROR:
            self.errors.append(machine.error_text)
            if log_errors:
                self.log(t("ошибка: {}", machine.error_text))

    def _device(self):
        name = getattr(self.audio, "device_name", "")
        return t(", устройство {}", name) if name else ""

    def _refresh_overlay(self):
        shown = (self.machine.overlay, self.machine.error_text if self.machine.overlay == "error" else "")
        if shown != self._shown:
            self._shown = shown
            self.overlay.show(*shown)
            if self.machine.overlay is not None:
                self.log(t("окно записи: {}", self.machine.overlay))
