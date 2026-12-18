"""Английские переводы текстов сборки диктовки."""

MESSAGES = {
    "горячая клавиша нажата": "hotkey pressed",
    "короткое нажатие отброшено, захват звука отменён": "short press discarded, audio capture cancelled",
    "горячая клавиша отпущена, захват звука закончен{}: {:.2f} с, {:.3f} с на остановку": (
        "hotkey released, audio capture finished{}: {:.2f} s, {:.3f} s to stop"
    ),
    ", устройство {}": ", device {}",
    "диктовка {}: пустая запись, распознавание не запускается": "dictation {}: empty recording, transcription not started",
    "диктовка {}: распознавание запущено": "dictation {}: transcription started",
    "новое нажатие отменило незавершённую работу": "new press cancelled unfinished work",
    "диктовка {}: текст принят, символов {}, вставка запущена": "dictation {}: text accepted, {} characters, pasting started",
    "окно записи: {}": "recording overlay: {}",
}
