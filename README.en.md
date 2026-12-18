# Smart Voice

[По-русски](README.md)

Push-to-talk voice dictation for Ubuntu with GNOME on Wayland. Press and hold a hotkey, say a phrase, release: the text appears in the field where the cursor was. The "SV" icon in the tray opens a menu with the settings and a switch for dictation.

Speech is recognised by the Whisper large v3 model on the graphics card, and the text is pasted through the clipboard with `Ctrl+V`. The application does not use the remote desktop portal and does not change desktop settings.

## Features

- Dictation while a hotkey is held. The hotkey is set in the settings and changes without a restart.
- An orange recording window that appears at the bottom centre or in the top right corner of the screen. It closes before the text is pasted.
- Settings window: hotkey, model, language, recording device, position of the recording window, trailing space.
- Tray icon: switch dictation on and off, settings, quit.
- The previous clipboard content is restored after the paste.
- Event log with timestamps.
- The recognition model is downloaded by the application at the first start.
- Interface in Russian or in English: Russian when Russian is installed in the system, otherwise English.

## Requirements

- Ubuntu with GNOME on Wayland (tested on GNOME 50) and a graphics card with Vulkan (tested on NVIDIA). Dictation does not work without acceleration: on a processor a phrase takes tens of seconds.
- The `.deb` package is installed with `apt`, which also installs Python 3.14, the GTK 3 binding, the tray icon library, `ydotool`, Vulkan and the Python modules.
- The `ydotool` user service running (installed with the package) and the GNOME AppIndicator extension (`ubuntu-appindicators@ubuntu.com`) for the tray icon.

## Installation

1. Build or download the package `smart-voice_1.0.0_amd64.deb`.
2. Install it:

   ```
   sudo apt install ./smart-voice_1.0.0_amd64.deb
   ```

3. Check that the `ydotool` service is running:

   ```
   systemctl --user status ydotool
   ```

   If it is not, enable it:

   ```
   systemctl --user enable --now ydotool
   ```

The package is built from the sources with `tools/build_deb.sh`; the file appears in `dist/`. The build needs the whisper.cpp 1.8.3 library with Vulkan in `~/.local/lib/smart-voice/lib`.

At the first start the application downloads the large v3 Q8_0 model (1.66 GB) from Hugging Face and shows the progress in the recording window; when the download is finished, dictation works without a restart, and while it goes on, recording does not start. Without a network connection the application says so and tries again at the next start. The model file is stored in `~/.local/share/smart-voice/models/`; your own model in the legacy whisper.cpp format (`lmgg`) can be put there beforehand.

Data of earlier versions (models, log and settings in the `handy2` directories) is moved to the `smart-voice` directories automatically at the first start; the model path in the settings file is updated with it.

The model list of the settings always contains large v3 Q8_0 and large v3 Q5_0. A model without a file is marked "will be downloaded": it is downloaded after the settings are saved.

## Running from the sources

For development the application runs from the project directory, without the package:

1. Create the environment and install the packages:

   ```
   python3.14 -m venv ~/.venvs/handy2
   ~/.venvs/handy2/bin/pip install numpy sounddevice evdev pytest
   ```

2. Put the whisper.cpp library with Vulkan into `~/.local/lib/smart-voice/lib`.
3. Create the launcher script `~/.local/bin/handy2`, where `<project>` is the path to the project directory:

   ```
   #!/bin/sh
   exec env PYTHONPATH=<project> ~/.venvs/handy2/bin/python -m handy2 "$@"
   ```

   ```
   chmod +x ~/.local/bin/handy2
   ```

Some system packages are the same as the dependencies of the `.deb`: `python3`, `python3-gi`, `gir1.2-gtk-3.0`, `gir1.2-ayatanaappindicator3-0.1`, `ydotool`, `libvulkan1`, `libgomp1`; the Python modules go into the environment, as in step 1.

## Running

The command `smart-voice` comes with the package; when running from the sources it is called `handy2`.

| Command | Action |
|---|---|
| `smart-voice` | start with no window open: tray icon, hotkey, recording window |
| `smart-voice --settings` | start and open the settings window at once |
| `smart-voice --version` | show the version |
| `kill <pid>` | quit the application (the `SIGTERM` signal) |

Start in the background and stop:

```
smart-voice >/dev/null 2>&1 &
pkill -TERM -f "python3 -m handy2"
```

The tray icon menu: "Disable" (or "Enable"), "Settings", "Quit".

## Dictation

1. Put the cursor into a text field.
2. Press and hold the hotkey (`Ctrl+Space` by default). An orange bar with a blinking dot appears on the screen.
3. Say the phrase and release the key. The bar shows "Transcribing", closes, and the text is placed at the cursor.

A press shorter than 0.3 s is discarded. An empty recording (silence) is neither recognised nor pasted; the log says "empty recording". The previous clipboard content is restored after the paste.

## Settings

The settings window (tray menu or `smart-voice --settings`): hotkey, model, language, recording device, position of the recording window, the check box "Add a space after the text". The "Save" button writes the file and applies the changes from the next dictation on, without a restart.

The file is `~/.config/smart-voice/config.json`. Parameters that change only by editing the file and take effect after a restart:

| Parameter | Default | Meaning |
|---|---|---|
| `paste_delay_ms` | 700 | pause between putting the text into the clipboard and pressing paste |
| `restore_delay_ms` | 300 | pause before the previous clipboard content is restored |
| `silence_threshold_db` | −30 | threshold of an empty recording, dB relative to full scale |
| `model_paths` | `[]` | extra paths to model files (a file or a directory) |

A file with a formatting error is not read: the defaults are used, the damaged file is saved next to it as `config.json.broken`, and the reason goes to the log.

## Interface language

The language is chosen at startup and does not change until the application quits. Russian is chosen when at least one condition holds:

- Russian is the first language in one of the variables `LANGUAGE`, `LANG`, `LC_ALL`, `LC_MESSAGES`;
- the list of system locales (`locale -a`) contains a locale with the language code `ru`;
- a Russian keyboard layout is among the GNOME input sources.

Otherwise the texts are English. The rule covers all texts of the application: settings window, tray menu, recording window, error messages, log and console. There is no separate language setting.

## Directories

| Path | Content |
|---|---|
| `/usr/lib/smart-voice/` | application and whisper.cpp library from the package |
| `~/.venvs/handy2/` | Python environment (only for running from the sources) |
| `~/.local/lib/smart-voice/lib/` | whisper.cpp library with Vulkan |
| `~/.local/share/smart-voice/models/` | model files |
| `~/.local/share/smart-voice/logs/` | the log `app-YYYYMMDD.log`, one file per day |
| `~/.config/smart-voice/` | settings |
| `/usr/bin/smart-voice` | launcher script from the package |

## Tests

```
python -m pytest -q
```

## Known limitations

- The text is pasted with `Ctrl+V`, so it is not pasted into a terminal (there `Ctrl+V` enters the next character literally). Dictating commands is not supported.
- Non-text clipboard content (images, files) is not restored after the paste.
- The settings window, the tray menu and the recording window work through XWayland: the tray icon library is built for GTK3 only.
- The first dictation after the computer is switched on can wait for the model for up to 40 seconds: the model file is read from the disk.
- Cancelling by a press does not interrupt a paste that has already started: the pasted text is simply not used.
- The model writes numbers with digits ("245", "3000", "$142.50"), not in words.
- The recording window is shown on the primary monitor; its position on a second monitor was not checked.

## Glossary

- **Hotkey**: the key combination that starts an application action; `Ctrl+Space` by default.
- **Dictation**: one speech recording from pressing the hotkey to releasing it, and the paste of its text.
- **Recording window**: the orange indicator shown above the windows during dictation.
- **Clipboard**: the place for temporary storage of data between copying and pasting.
- **Clipboard holder**: an application process that keeps the text in the clipboard while it runs.
- **ydotool**: a utility that imitates key presses through its own virtual device.
- **whisper.cpp**: the Whisper speech recognition library.
- **Vulkan**: a graphics and compute API; the model works on the graphics card through it.
- **Quantisation**: storing the model weights in reduced precision; Q8_0 and Q5_0 are its types.
- **evdev**: the interface of input device events in Linux; the application reads the keyboard through it.
- **XWayland**: the mechanism for running X11 applications inside a Wayland session.
- **Tray**: the area on the GNOME top panel where applications show icons.
- **Log**: the file with records of application events with timestamps.
