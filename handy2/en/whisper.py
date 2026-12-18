"""Английские переводы текстов `handy2/whisper.py`."""

MESSAGES = {
    "библиотека не найдена: {}": "library not found: {}",
    "библиотека не загружена: {}: {}": "library failed to load: {}: {}",
    "в библиотеке нет нужной функции: {}": "required function missing from the library: {}",
    "файл модели не найден: {}": "model file not found: {}",
    "библиотека не выделила параметры контекста": "the library did not allocate context parameters",
    "модель не загружена: {}": "model failed to load: {}",
    "модель не выгружена: {}": "model failed to unload: {}",
    "язык не поддерживается: {}": "unsupported language: {}",
    "пустая запись": "empty recording",
    "библиотека не выделила параметры распознавания": "the library did not allocate transcription parameters",
    "распознавание не удалось, код {}": "transcription failed, code {}",
    "файл {} не прочитан: {}": "could not read file {}: {}",
    "файл {}: частота {} Гц, нужна {}": "file {}: sample rate is {} Hz, expected {}",
    "файл {}: разрядность {} бит, нужны 16 или 32": "file {}: bit depth is {}, expected 16 or 32",
    "файл {}: запись обрывается посреди отсчёта": "file {}: recording ends in the middle of a sample",
    "файл {}: запись обрывается посреди кадра": "file {}: recording ends in the middle of a frame",
}
