"""Английские переводы текстов настроек."""

MESSAGES = {
    "настройки должны быть объектом JSON": "settings must be a JSON object",
    "hotkey должно быть строкой": "hotkey must be a string",
    "{} должно быть одним из: {}": "{} must be one of: {}",
    "model должно быть непустой строкой": "model must be a non-empty string",
    "device должно быть строкой": "device must be a string",
    "{} должно быть целым числом миллисекунд не меньше нуля": "{} must be a non-negative integer (milliseconds)",
    "silence_threshold_db должно быть числом децибел": "silence_threshold_db must be a number in dB",
    "silence_threshold_db должно быть больше минус 200 и не больше нуля": "silence_threshold_db must be above -200 and not above zero",
    "model_paths должно быть списком непустых строк": "model_paths must be a list of non-empty strings",
    "trailing_space должно быть true или false": "trailing_space must be true or false",
    "файл настроек {} сохранён не в кодировке UTF-8": "settings file {} is not UTF-8 encoded",
    "файл настроек не прочитан: {}": "could not read settings file: {}",
    "файл настроек {} не разобран: {}": "could not parse settings file {}: {}",
    "файл настроек {} повреждён: {}": "settings file {} is corrupt: {}",
    "в файле настроек пропущены неизвестные параметры: {}": "unknown parameters skipped in settings file: {}",
    "{}. Взять настройки по умолчанию, повреждённый файл сохранён как {}{}": (
        "{}. Using default settings, the corrupt file is saved as {}{}"
    ),
    "{}. Взять настройки по умолчанию, повреждённый файл не перемещён: {}": (
        "{}. Using default settings, the corrupt file is not moved: {}"
    ),
}
