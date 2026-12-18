# Протокол 00: окружение (гейт 0)

Дата: 13.12.2026. Машина: Ubuntu, GNOME Shell 50.1, сеанс Wayland, ядро 7.0.0.

## Результаты

| Проверка | Результат |
|---|---|
| 1.1 Handy 0.10.2 закрыт | закрыт пользователем командой `pkill -TERM -f '^/usr/bin/handy'`; автозапуск `~/.config/autostart/Handy.desktop` не менялся; `pgrep -fa -i handy` показывает только процессы `handy-paste.py` |
| 1.2 Системные пакеты | все семь пакетов в состоянии `ii`, версии в таблице ниже |
| 1.3 Пакеты Python | `evdev`, `pytest`, `numpy`, `sounddevice`, `gi` импортируются без ошибок |
| 1.4 Звук | `sounddevice.query_devices()` возвращает 34 устройства, 19 из них с входным каналом; запись 16 кГц моно идёт, запасной вариант из D5 не нужен |
| 1.5 Скелет проекта | `python -m pytest`: 2 теста проходят, CRLF не найден |
| 1.6 Каталоги времени выполнения | созданы, доступны на запись |
| 1.7 Скрипт запуска | `handy2 --version` печатает `0.1.0` из `/tmp` |
| 1.8 Значок в трее | признаки поддержки есть, показ значка приложением не проверялся, см. ниже; пакеты `gir1.2-ayatanaappindicator3-0.1` и `libgtk4-layer-shell0` в задачу 1.2 не входят |
| 1.9 Настройки git | `core.filemode=false`, `core.symlinks=false`, `core.autocrlf=input`, `core.eol=lf`; после `chmod +x` отслеживаемого файла `git status --short` не показывает изменений |

## Версии

| Компонент | Версия |
|---|---|
| Python (`/home/alex/.venvs/handy2`) | 3.14.4 |
| `uv` | 0.13.13 |
| `pytest` | 9.2.0 |
| `evdev` | 2.0.0 |
| `numpy` | 2.5.5 |
| `sounddevice` | 0.5.6 |
| `gi` | 3.56.2, GTK 4.22 |
| `libportaudio2` | 19.7.0, PortAudio V19.7.0-devel, revision e1b70d33 |
| `python3.14-dev` | 3.14.4 |
| `gir1.2-gtk4layershell-1.0` | 1.3.0 |
| `libwhisper1`, `libwhisper-dev`, `whisper.cpp` | 1.8.3 |
| `evtest` | 1.36 |
| `ydotool` | 1.0.4, пользовательский сервис активен |
| PipeWire, WirePlumber | 1.6.2 |

Пользователь состоит в группе `input`.

## 1.4. Звук

Устройство записи по умолчанию в PipeWire: `USB2.0 Microphone Analog Stereo` (источник 66, `alsa_input.usb-Generic_USB2.0_Microphone_201701110001-00.analog-stereo`). В PortAudio устройство по умолчанию имеет индекс 17.

Вывод `sounddevice.query_devices()`:

```
   0 in/out      in=2 out=2 44100 Hz  hostapi=ALSA  USB2.0 Microphone: Audio (hw:0,0)
   1 in/out      in=1 out=2 44100 Hz  hostapi=ALSA  USB Audio Device: - (hw:1,0)
   2 in/out      in=2 out=6 44100 Hz  hostapi=ALSA  HDA Intel PCH: ALC897 Analog (hw:2,0)
   3 --/out      in=0 out=2 44100 Hz  hostapi=ALSA  HDA Intel PCH: ALC897 Digital (hw:2,1)
   4 in/--       in=2 out=0 44100 Hz  hostapi=ALSA  HDA Intel PCH: ALC897 Alt Analog (hw:2,2)
   5 --/out      in=0 out=2 44100 Hz  hostapi=ALSA  HDA NVidia: SUN-M24BG110 (hw:3,3)
   6 --/out      in=0 out=2 44100 Hz  hostapi=ALSA  HDA NVidia: SUN-M27BG130 (hw:3,7)
   7 --/out      in=0 out=8 44100 Hz  hostapi=ALSA  HDA NVidia: HDMI 2 (hw:3,8)
   8 --/out      in=0 out=8 44100 Hz  hostapi=ALSA  HDA NVidia: HDMI 3 (hw:3,9)
   9 in/--       in=2 out=0 32000 Hz  hostapi=ALSA  C922 Pro Stream Webcam: USB Audio (hw:4,0)
  10 in/out      in=128 out=128 48000 Hz  hostapi=ALSA  sysdefault
  11 --/out      in=0 out=2 44100 Hz  hostapi=ALSA  front
  12 --/out      in=0 out=2 44100 Hz  hostapi=ALSA  surround40
  13 --/out      in=0 out=2 44100 Hz  hostapi=ALSA  iec958
  14 in/out      in=2 out=2 44100 Hz  hostapi=ALSA  spdif
  15 in/out      in=128 out=128 44100 Hz  hostapi=ALSA  pipewire
  16 --/out      in=0 out=2 48000 Hz  hostapi=ALSA  dmix
* 17 in/out      in=128 out=128 44100 Hz  hostapi=ALSA  default
  18 --/out      in=0 out=32 48000 Hz  hostapi=PulseAudio  Default Sink
  19 in/--       in=32 out=0 48000 Hz  hostapi=PulseAudio  Default Source
  20 --/out      in=0 out=2 48000 Hz  hostapi=PulseAudio  alsa_output.pci-0000_01_00.1.hdmi-27
  21 --/out      in=0 out=2 48000 Hz  hostapi=PulseAudio  alsa_output.pci-0000_01_00.1.hdmi-stereo
  22 --/out      in=0 out=2 48000 Hz  hostapi=PulseAudio  alsa_output.usb-GeneralPlus_USB_Audio_Device-00.analog-stereo
  23 --/out      in=0 out=2 48000 Hz  hostapi=PulseAudio  alsa_output.usb-Generic_USB2.0_Microphone_201701110001-00.analog-stereo
  24 --/out      in=0 out=2 48000 Hz  hostapi=PulseAudio  alsa_output.pci-0000_00_1f.3.iec958-stereo
  25 in/--       in=2 out=0 48000 Hz  hostapi=PulseAudio  alsa_output.pci-0000_01_00.1.hdmi-27.monitor
  26 in/--       in=2 out=0 48000 Hz  hostapi=PulseAudio  alsa_output.pci-0000_01_00.1.hdmi-stereo.monitor
  27 in/--       in=2 out=0 32000 Hz  hostapi=PulseAudio  alsa_input.usb-046d_C922_Pro_Stream_Webcam_677FBC2F-02.analog-stereo
  28 in/--       in=2 out=0 48000 Hz  hostapi=PulseAudio  alsa_output.usb-GeneralPlus_USB_Audio_Device-00.analog-stereo.monitor
  29 in/--       in=1 out=0 48000 Hz  hostapi=PulseAudio  alsa_input.usb-GeneralPlus_USB_Audio_Device-00.mono-fallback
  30 in/--       in=2 out=0 48000 Hz  hostapi=PulseAudio  alsa_output.usb-Generic_USB2.0_Microphone_201701110001-00.analog-stereo.monitor
  31 in/--       in=2 out=0 48000 Hz  hostapi=PulseAudio  alsa_input.usb-Generic_USB2.0_Microphone_201701110001-00.analog-stereo
  32 in/--       in=2 out=0 48000 Hz  hostapi=PulseAudio  alsa_output.pci-0000_00_1f.3.iec958-stereo.monitor
  33 in/--       in=2 out=0 48000 Hz  hostapi=PulseAudio  alsa_input.pci-0000_00_1f.3.analog-stereo
default [17, 17]
```

Проба записи: по одной секунде в 16 кГц моно, файлы не сохранялись.

| Устройство | Результат |
|---|---|
| 17, ALSA `default` | 16000 фреймов, размах около 0,009 |
| 19, PulseAudio `Default Source` | 15360 фреймов за 1 секунду, размах около 0,010 |
| 31, PulseAudio `alsa_input.usb-Generic_USB2.0_Microphone_...` | 15360 фреймов за 1 секунду, размах около 0,008 |
| 15, ALSA `pipewire` | 16124 фрейма за секунду ожидания, размах около 0,008 |
| 0, ALSA `USB2.0 Microphone (hw:0,0)` | ошибка `PaErrorCode -9998`: устройство не принимает один канал |

Наблюдения для групп 4 и 7:

- Самое первое открытие потока после установки пакетов зависло больше чем на 120 секунд: поток был активен в PipeWire, данные не приходили. В семи следующих запусках (пять с callback, два через `sd.rec`) сбой не повторился, причина не найдена. Модулю записи нужен контроль зависания потока.
- Имя устройства по умолчанию в PortAudio: `default` (индекс 17) или `Default Source` (индекс 19), а не имя микрофона. Для требования журнала об имени устройства из `wpctl status` имя придётся определять отдельно.
- Число фреймов за «секунду» у устройств различается, потому что фактическая длительность потока складывается из секунды ожидания и задержки остановки.
- Устройства ALSA `(hw:N,M)` не преобразуют каналы: запись в один канал с двухканального устройства заканчивается ошибкой. Годятся устройства через `default`, `pipewire` и PulseAudio.

## 1.8. Значок в трее

- Расширение `ubuntu-appindicators@ubuntu.com` установлено в системе, включено, состояние `ACTIVE`.
- Библиотека `libayatana-appindicator3-1` 0.5.94 установлена, файл `/usr/lib/x86_64-linux-gnu/libayatana-appindicator3.so.1` есть.
- Пакет `gir1.2-ayatanaappindicator3-0.1` 0.5.94 установлен по разрешению пользователя: `gi.repository.AyatanaAppIndicator3` импортируется.

Вывод: расширение AppIndicator включено и активно, библиотека Ayatana установлена, её привязка импортируется. Вероятно, GNOME 50 покажет значок через это расширение; показ значка приложением здесь не проверялся, он проверяется в задаче 8.2. Пакет GIR в задачу 1.2 не входил. Рабочее название приложения Handy2, окончательное название и значок предложены пользователю перед задачей 8.2.

## Открытые вопросы окружения

Выяснены при проверке импорта компонентов после гейта 0. На группу 2 не влияют.

- **Layer-shell на этом рабочем столе недоступен.** Пакет `gir1.2-gtk4layershell-1.0` содержит только описание для introspection, сама библиотека лежит в пакете `libgtk4-layer-shell0` 1.3.0. Оба установлены (`libgtk4-layer-shell0` в задачу 1.2 не входил, установлен по разрешению пользователя). После установки `Gtk4LayerShell.is_supported()` возвращает `False`. Причина подтверждена напрямую: композитор объявляет клиентам 43 протокола, среди них нет ни `zwlr_layer_shell_v1`, ни `ext_session_lock_manager_v1`. В журнале системы Handy 0.10.2 пишет то же: «Your Wayland compositor does not support the Layer Shell protocol». Основной вариант окна записи из D4 на GNOME 50 невозможен. По решению пользователя от 13.12.2026 тест Б сравнивает два варианта по порядку: окно GTK4 без декораций, показываемое без запроса фокуса, затем окно override-redirect через XWayland (правка D4).
- **AppIndicator и GTK4 не работают в одном процессе.** `AyatanaAppIndicator3` собран для GTK3. Если загрузить его первым, импорт `Gtk` 4.0 падает с ошибкой `Requiring namespace 'Gtk' version '4.0', but '3.0' is already loaded`. Значит, со вариантом окна записи на GTK4 значок в трее выносится в отдельный процесс; с вариантом через XWayland на GTK3 значок и окно записи могут жить в одном процессе. Решение зависит от результата теста Б.
- В системе установлена библиотека layer-shell для GTK3 (`libgtk-layer-shell.so.0`). Окнам записи из D4 она не нужна: вариант 1 её не использует, вариант 2 показывается как окно override-redirect.
