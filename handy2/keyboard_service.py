"""Сервис клавиатуры: события evdev в автомат диктовки.

Открывает физические клавиатуры (без виртуальных устройств ydotool), читает
их события и передаёт автомату нажатие и отпускание горячей клавиши.
Устройства читаются без блокировки: `poll()` вызывается из главного цикла.

При ошибке чтения (клавиатура отключилась или пропали права) список устройств
обновляется, но не чаще одного раза в секунду: иначе отключённое устройство
заставило бы приложение непрерывно пересматривать каталог устройств. Если
ошибка случилась раньше секунды после прошлого поиска, неисправное
устройство закрывается, а поиск повторяется, как только секунда пройдёт.

Состояние клавиш относится к открытым устройствам. Когда перечень
устройств меняется, нажатые клавиши считаются отпущенными: если горячая
клавиша удерживалась, автомат получает событие «отпущена», и нажатие не
может остаться висеть.

Автоповтор клавиатуры отсеивается в `keys.KeyState`: удержание даёт одно
событие «нажата».

Если клавиатур нет, часть не открылась или какое-то устройство отказывало,
поиск повторяется каждую секунду, пока все клавиатуры не откроются.
Коллбэки on_down и on_up вызываются внутри poll(): они не должны вызывать
refresh() и poll() самого сервиса.
"""

import select
import time

from evdev import ecodes

from handy2 import keys
from handy2.i18n import t

RESCAN_INTERVAL_SECONDS = 1.0
DEFAULT_HOTKEY = "ctrl+space"


class KeyboardService:
    """Читает клавиатуры и выдаёт события горячей клавиши."""

    def __init__(self, on_down, on_up, hotkey=DEFAULT_HOTKEY, finder=None, report=None, clock=None, selector=None):
        self.on_down = on_down  # on_down(now)
        self.on_up = on_up  # on_up(now)
        self.report = report if report is not None else (lambda text: None)
        self.finder = finder if finder is not None else keys.find_keyboards
        self.clock = clock if clock is not None else time.monotonic
        self._select = selector if selector is not None else select.select
        self.watcher = keys.HotkeyWatcher(hotkey)
        self.devices = []
        self.errors = []  # (путь, текст) устройств, которые не открылись при последнем поиске
        self._last_refresh = None  # время последнего поиска
        self._rescan_needed = False  # устройств не хватает: поиск нужен, как только пройдёт интервал
        self._went_missing = False  # устройство отказывало и ещё не вернулось: клавиатуры ищутся каждую секунду
        self._generation = 0  # растёт при каждом обновлении перечня устройств
        self.refresh()

    @property
    def hotkey(self):
        return self.watcher.hotkey

    @hotkey.setter
    def hotkey(self, value):
        self.watcher.hotkey = value

    def refresh(self):
        """Закрывает открытые клавиатуры и ищет их заново. Нажатые клавиши считаются отпущенными."""
        self._release()
        self.close()
        self.errors = []
        try:
            self.devices, self.errors = self.finder()
        except Exception as error:  # noqa: BLE001  ошибка каталога устройств не должна ломать главный цикл
            self.devices = []
            self.errors = [(t("<поиск клавиатур>"), str(error))]
        self._last_refresh = self.clock()
        self._generation += 1
        # Клавиатур нет или часть не открылась: поиск повторяется каждую секунду.
        if self.devices and not self.errors:
            self._went_missing = False  # все клавиатуры на месте, периодический поиск не нужен
        self._rescan_needed = not self.devices or bool(self.errors) or self._went_missing
        for path, error in self.errors:
            self.report(t("клавиатура {} не открыта: {}", path, error))
        for device in self.devices:
            self.report(t("читается {} [{}]", device.path, device.name))

    def close(self):
        for device in self.devices:
            device.close()
        self.devices = []

    def poll(self, timeout=0.0):
        """Читает готовые устройства.

        Возвращает True, если было прочитано хотя бы одно событие клавиши.
        """
        if self._rescan_needed and self.clock() - self._last_refresh >= RESCAN_INTERVAL_SECONDS:
            self.refresh()
        read = False
        generation = self._generation
        try:
            by_fd = {device.fileno(): device for device in self.devices}
            ready, _, _ = self._select(list(by_fd), [], [], timeout)
            for fd in ready:
                if self._generation != generation:
                    break  # перечень устройств обновлён во время чтения: остальные закрыты
                read = self._read(by_fd[fd]) or read
        except (OSError, ValueError):
            # Дескриптор закрылся между вызовами: перечень устройств устарел.
            self._rescan(t("ошибка опроса клавиатур"), None)
        return read

    def handle(self, code, down):
        """Одно событие клавиши. Вызывает on_down или on_up, если оно относится к горячей клавише."""
        event = self.watcher.handle(code, down)
        if event == keys.HOTKEY_DOWN:
            self.on_down(self.clock())
        elif event == keys.HOTKEY_UP:
            self.on_up(self.clock())

    def _read(self, device):
        """Читает устройство до опустошения. Возвращает True, если прочитано событие клавиши."""
        read = False
        while True:
            try:
                event = device.read_one()
            except (OSError, ValueError) as error:
                self._rescan(t("ошибка чтения {}: {}", device.path, error), device)
                return read
            if event is None:
                return read
            if event.type != ecodes.EV_KEY:
                continue
            read = True
            self.handle(event.code, event.value != keys.KEY_UP)

    def _rescan(self, reason, failed):
        """Реакция на ошибку устройства: поиск заново либо отказ только от него."""
        if self.clock() - self._last_refresh >= RESCAN_INTERVAL_SECONDS:
            self.report(t("{}, список клавиатур обновлён", reason))
            self.refresh()
        elif failed is not None:
            self.report(t("{}, устройство {} закрыто до следующего поиска", reason, failed.path))
            self._drop(failed)
        else:
            # Неизвестно, какое устройство неисправно, а опрос без него невозможен:
            # все клавиатуры закрываются, поиск повторится через секунду.
            self.report(t("{}, все клавиатуры закрыты до следующего поиска", reason))
            self._drop_all()

    def _drop(self, device):
        self._release()
        device.close()
        self.devices = [item for item in self.devices if item is not device]
        self._went_missing = True
        self._rescan_needed = True

    def _drop_all(self):
        self._release()
        self.close()
        self._went_missing = True
        self._rescan_needed = True

    def _release(self):
        """Считает все клавиши отпущенными; удерживаемая горячая клавиша даёт событие «отпущена»."""
        if self.watcher.active:
            self.on_up(self.clock())
        self.watcher = keys.HotkeyWatcher(self.watcher.hotkey)
