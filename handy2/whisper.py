"""Привязка к whisper.cpp через ctypes.

Единственная точка, где приложение знает о библиотеке whisper.cpp. Модуль
распознавания работает только с функциями этого файла; замена сборки меняет
пути к библиотекам, а не код приложения.

Библиотеки загружаются из одного каталога явно и по порядку. Без этого
`libwhisper` по пути из каталога приложения сцепляется с системной `libggml`
другой версии: у библиотеки из apt версии 1.8.3 и 0.9.11, у сборки
приложения 1.8.3 и 0.9.5, и вместе они не работают.

Описания структур повторяют заголовок whisper.h 1.8.3. Порядок полей менять
нельзя: библиотека читает их по смещениям. Раскладка сверена программой на C
(`docs/check-05-whisper.md`). При смене версии библиотеки сверить заново.
"""

import ctypes
import math
import os
import re
import time
import wave
from pathlib import Path

import numpy as np

from handy2 import paths
from handy2.i18n import t

# Каталог библиотеки: свой для разработки, в пакете Debian его задаёт сценарий запуска.
LIBRARY_DIR = Path(os.environ["HANDY2_LIB_DIR"]).expanduser() if os.environ.get("HANDY2_LIB_DIR") else paths.LIBRARY_DIR
# Порядок важен: каждая следующая зависит от предыдущих.
LIBRARIES = ("libggml-base.so.0", "libggml-cpu.so.0", "libggml-vulkan.so.0", "libggml.so.0", "libwhisper.so.1")
WHISPER_LIBRARY = LIBRARY_DIR / "libwhisper.so.1"

SAMPLE_RATE, CHANNELS = 16000, 1
SAMPLING_GREEDY = 0  # WHISPER_SAMPLING_GREEDY
GGML_DEVICE_GPU = 1  # GGML_BACKEND_DEVICE_TYPE_GPU
LANGUAGE_CODES = {"auto": b"auto", "ru": b"ru", "en": b"en"}

# Числа словами для сверки распознанного текста с эталоном: модель пишет числа
# цифрами, эталон содержит слова. Значение числа при этом одинаково.
HUNDRED, THOUSAND = 100, 1000
DOLLAR_WORDS = {"dollars", "dollar"}
_UNITS = (
    "ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать "
    "четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать"
).split()
_RU_TENS = "двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто".split()
_RU_HUNDREDS = "сто двести триста четыреста пятьсот шестьсот семьсот восемьсот девятьсот".split()
_EN_UNITS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_EN_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_RU_ORDINALS = {  # порядковые в мужском и среднем роде: «на седьмое число»
    "первый": 1, "первое": 1, "второй": 2, "второе": 2, "третий": 3, "третье": 3,
    "четвёртый": 4, "четвёртое": 4, "четвертое": 4, "пятое": 5, "шестое": 6, "седьмой": 7, "седьмое": 7,
    "восьмой": 8, "восьмое": 8, "девятое": 9, "десятое": 10,
}
NUMBER_WORDS = {word: number for number, word in enumerate(_UNITS)}
NUMBER_WORDS.update({word: number for number, word in enumerate(_EN_UNITS)})
NUMBER_WORDS.update({"одна": 1, "две": 2})
NUMBER_WORDS.update({word: number for word, number in zip(_RU_TENS, range(20, 100, 10), strict=True)})
NUMBER_WORDS.update({word: number for word, number in zip(_EN_TENS, range(20, 100, 10), strict=True)})
NUMBER_WORDS.update({word: number for word, number in zip(_RU_HUNDREDS, range(100, 1000, 100), strict=True)})
NUMBER_WORDS.update(_RU_ORDINALS)
NUMBER_WORDS.update(тысяча=THOUSAND, тысячи=THOUSAND, тысяч=THOUSAND, hundred=HUNDRED, thousand=THOUSAND)


class WhisperError(Exception):
    """Библиотека или модель недоступны, распознавание не удалось."""


class Aheads(ctypes.Structure):
    """Структура whisper_aheads заголовка: число элементов и указатель на них."""

    _fields_ = [("n_heads", ctypes.c_size_t), ("heads", ctypes.c_void_p)]


class WhisperContextParams(ctypes.Structure):
    _fields_ = [
        ("use_gpu", ctypes.c_bool),
        ("flash_attn", ctypes.c_bool),
        ("gpu_device", ctypes.c_int),
        ("dtw_token_timestamps", ctypes.c_bool),
        ("dtw_aheads_preset", ctypes.c_int),
        ("dtw_n_top", ctypes.c_int),
        ("dtw_aheads", Aheads),
        ("dtw_mem_size", ctypes.c_size_t),
    ]


class GreedyParams(ctypes.Structure):
    _fields_ = [("best_of", ctypes.c_int)]


class BeamSearchParams(ctypes.Structure):
    _fields_ = [("beam_size", ctypes.c_int), ("patience", ctypes.c_float)]


class VadParams(ctypes.Structure):
    _fields_ = [
        ("threshold", ctypes.c_float),
        ("min_speech_duration_ms", ctypes.c_int),
        ("min_silence_duration_ms", ctypes.c_int),
        ("max_speech_duration_s", ctypes.c_float),
        ("speech_pad_ms", ctypes.c_int),
        ("samples_overlap", ctypes.c_float),
    ]


class WhisperFullParams(ctypes.Structure):
    _fields_ = [
        ("strategy", ctypes.c_int),
        ("n_threads", ctypes.c_int),
        ("n_max_text_ctx", ctypes.c_int),
        ("offset_ms", ctypes.c_int),
        ("duration_ms", ctypes.c_int),
        ("translate", ctypes.c_bool),
        ("no_context", ctypes.c_bool),
        ("no_timestamps", ctypes.c_bool),
        ("single_segment", ctypes.c_bool),
        ("print_special", ctypes.c_bool),
        ("print_progress", ctypes.c_bool),
        ("print_realtime", ctypes.c_bool),
        ("print_timestamps", ctypes.c_bool),
        ("token_timestamps", ctypes.c_bool),
        ("thold_pt", ctypes.c_float),
        ("thold_ptsum", ctypes.c_float),
        ("max_len", ctypes.c_int),
        ("split_on_word", ctypes.c_bool),
        ("max_tokens", ctypes.c_int),
        ("debug_mode", ctypes.c_bool),
        ("audio_ctx", ctypes.c_int),
        ("tdrz_enable", ctypes.c_bool),
        ("suppress_regex", ctypes.c_char_p),
        ("initial_prompt", ctypes.c_char_p),
        ("carry_initial_prompt", ctypes.c_bool),
        ("prompt_tokens", ctypes.c_void_p),
        ("prompt_n_tokens", ctypes.c_int),
        ("language", ctypes.c_char_p),
        ("detect_language", ctypes.c_bool),
        ("suppress_blank", ctypes.c_bool),
        ("suppress_nst", ctypes.c_bool),
        ("temperature", ctypes.c_float),
        ("max_initial_ts", ctypes.c_float),
        ("length_penalty", ctypes.c_float),
        ("temperature_inc", ctypes.c_float),
        ("entropy_thold", ctypes.c_float),
        ("logprob_thold", ctypes.c_float),
        ("no_speech_thold", ctypes.c_float),
        ("greedy", GreedyParams),
        ("beam_search", BeamSearchParams),
        ("new_segment_callback", ctypes.c_void_p),
        ("new_segment_callback_user_data", ctypes.c_void_p),
        ("progress_callback", ctypes.c_void_p),
        ("progress_callback_user_data", ctypes.c_void_p),
        ("encoder_begin_callback", ctypes.c_void_p),
        ("encoder_begin_callback_user_data", ctypes.c_void_p),
        ("abort_callback", ctypes.c_void_p),
        ("abort_callback_user_data", ctypes.c_void_p),
        ("logits_filter_callback", ctypes.c_void_p),
        ("logits_filter_callback_user_data", ctypes.c_void_p),
        ("grammar_rules", ctypes.c_void_p),
        ("n_grammar_rules", ctypes.c_size_t),
        ("i_start_rule", ctypes.c_size_t),
        ("grammar_penalty", ctypes.c_float),
        ("vad", ctypes.c_bool),
        ("vad_model_path", ctypes.c_char_p),
        ("vad_params", VadParams),
    ]


def load_library(directory=None):
    """Загружает библиотеки whisper.cpp из каталога и настраивает сигнатуры функций.

    Возвращает словарь функций. Бросает WhisperError с понятной причиной.
    """
    directory = Path(directory) if directory else LIBRARY_DIR
    ggml = None
    lib = None
    for name in LIBRARIES:
        path = directory / name
        if not path.exists():
            raise WhisperError(t("библиотека не найдена: {}", path))
        try:
            loaded = ctypes.CDLL(str(path))
        except OSError as error:
            raise WhisperError(t("библиотека не загружена: {}: {}", path, error)) from error
        if name == "libggml.so.0":
            ggml = loaded
        if name == "libwhisper.so.1":
            lib = loaded

    void_p, char_p, int32 = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int
    signatures = {
        "whisper_version": ([], char_p),
        "whisper_print_system_info": ([], char_p),
        "whisper_context_default_params_by_ref": ([], ctypes.POINTER(WhisperContextParams)),
        "whisper_free_context_params": ([ctypes.POINTER(WhisperContextParams)], None),
        "whisper_init_from_file_with_params": ([char_p, WhisperContextParams], void_p),
        "whisper_free": ([void_p], None),
        "whisper_full_default_params_by_ref": ([int32], ctypes.POINTER(WhisperFullParams)),
        "whisper_free_params": ([ctypes.POINTER(WhisperFullParams)], None),
        "whisper_full": ([void_p, WhisperFullParams, ctypes.POINTER(ctypes.c_float), int32], int32),
        "whisper_full_n_segments": ([void_p], int32),
        "whisper_full_get_segment_text": ([void_p, int32], char_p),
        "whisper_full_lang_id": ([void_p], int32),
        "whisper_model_type_readable": ([void_p], char_p),
    }
    functions = {}
    try:
        for name, (arguments, result) in signatures.items():
            function = getattr(lib, name)
            function.argtypes = arguments
            function.restype = result
            functions[name] = function
        device = getattr(ggml, "ggml_backend_dev_by_type")
        device.argtypes = [int32]
        device.restype = void_p
        functions["ggml_backend_dev_by_type"] = device
    except AttributeError as error:
        raise WhisperError(t("в библиотеке нет нужной функции: {}", error)) from error
    return functions


def gpu_available(functions):
    """Есть ли в загруженной библиотеке устройство с ускорением (Vulkan)."""
    return bool(functions["ggml_backend_dev_by_type"](GGML_DEVICE_GPU))


def system_info(functions):
    return (functions["whisper_version"]() or b"?").decode(), (functions["whisper_print_system_info"]() or b"?").decode()


def open_model(functions, path):
    """Загружает модель в видеокарту. Возвращает (контекст, тип модели, секунды загрузки)."""
    if not Path(path).is_file():
        raise WhisperError(t("файл модели не найден: {}", path))
    box = functions["whisper_context_default_params_by_ref"]()
    if not box:
        raise WhisperError(t("библиотека не выделила параметры контекста"))
    try:
        params = box.contents
        params.use_gpu = True
        started = time.perf_counter()
        context = functions["whisper_init_from_file_with_params"](str(path).encode(), params)
        elapsed = time.perf_counter() - started
    finally:
        functions["whisper_free_context_params"](box)
    if not context:
        raise WhisperError(t("модель не загружена: {}", path))
    return context, (functions["whisper_model_type_readable"](context) or b"?").decode(), elapsed


def close_model(functions, context):
    """Выгружает модель. Ошибку библиотеки выдаёт как WhisperError."""
    try:
        functions["whisper_free"](ctypes.c_void_p(context))
    except Exception as error:  # noqa: BLE001
        raise WhisperError(t("модель не выгружена: {}", error)) from error


def transcribe(functions, context, samples, language="auto", threads=20):
    """Распознаёт отсчёты float32 16 кГц. Возвращает (текст, номер языка по таблице библиотеки, секунды).

    samples живёт до конца вызова: библиотека читает его во время работы.
    """
    code = LANGUAGE_CODES.get(language)
    if code is None:
        raise WhisperError(t("язык не поддерживается: {}", language))
    data = np.ascontiguousarray(samples, dtype=np.float32)
    if not len(data):
        raise WhisperError(t("пустая запись"))
    box = functions["whisper_full_default_params_by_ref"](SAMPLING_GREEDY)
    if not box:
        raise WhisperError(t("библиотека не выделила параметры распознавания"))
    try:
        params = box.contents
        params.n_threads = threads
        params.language = code
        params.print_progress = False
        params.print_realtime = False
        params.print_timestamps = False
        params.no_timestamps = True
        buffer = (ctypes.c_float * len(data)).from_buffer_copy(data)
        started = time.perf_counter()
        result = functions["whisper_full"](context, params, buffer, len(data))
        elapsed = time.perf_counter() - started
    finally:
        functions["whisper_free_params"](box)
    if result != 0:
        raise WhisperError(t("распознавание не удалось, код {}", result))
    count = functions["whisper_full_n_segments"](context)
    text = " ".join(
        (functions["whisper_full_get_segment_text"](context, index) or b"").decode("utf-8", "replace").strip()
        for index in range(count)
    )
    return text, functions["whisper_full_lang_id"](context), elapsed


def read_wav(path):
    """Читает WAV 16 кГц в float32; несколько каналов усредняются."""
    try:
        with wave.open(str(path), "rb") as wav:
            rate, channels, width = wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
            frames = wav.readframes(wav.getnframes())
    except (OSError, wave.Error, EOFError) as error:
        raise WhisperError(t("файл {} не прочитан: {}", path, error)) from error
    if rate != SAMPLE_RATE:
        raise WhisperError(t("файл {}: частота {} Гц, нужна {}", path, rate, SAMPLE_RATE))
    if width not in (2, 4):
        raise WhisperError(t("файл {}: разрядность {} бит, нужны 16 или 32", path, width * 8))
    if len(frames) % width:
        raise WhisperError(t("файл {}: запись обрывается посреди отсчёта", path))
    if width == 2:
        data = np.frombuffer(frames, "<i2").astype(np.float32) / 32768
    else:
        data = np.frombuffer(frames, "<i4").astype(np.float32) / 2147483648
    if channels > 1:
        if len(data) % channels:
            raise WhisperError(t("файл {}: запись обрывается посреди кадра", path))
        data = data.reshape(-1, channels).mean(axis=1)
    return np.ascontiguousarray(data, dtype=np.float32)


def words(text):
    """Слова текста для подсчёта отличий.

    Числа, записанные словами, приводятся к цифрам; суммы в долларах, записанные
    знаком ($) и словами (dollars, cents), приводятся к виду «usd доллары центы».
    """
    lowered = DOLLAR_SIGN.sub(_spelled_dollars, text.lower())
    tokens = [item for item in "".join(char if char.isalnum() else " " for char in lowered).split() if item]
    result = []
    number = 0
    for position, token in enumerate(tokens):
        value = NUMBER_WORDS.get(token)
        if value is None and token.isdigit():
            value = int(token)
        if value is None:
            after = tokens[position + 1] if position + 1 < len(tokens) else ""
            if token == "and" and number and NUMBER_WORDS.get(after) is not None:  # one hundred and five
                continue
            if number:
                result.append(str(number))
                number = 0
            result.append(token)
        elif value == HUNDRED:
            number = (number or 1) * value
        elif value == THOUSAND:
            number = (number or 1) * value
        else:
            number += value
    if number:
        result.append(str(number))
    return _money(result)


def _money(tokens):
    """Суммы в долларах одним видом: usd, доллары, центы (центы только если они есть)."""
    result = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in DOLLAR_WORDS and result and result[-1].isdigit():
            dollars = result.pop()
            cents = []
            if tokens[index + 1 : index + 2] == ["and"] and tokens[index + 3 : index + 4] == ["cents"]:
                cents = [tokens[index + 2]]
                index += 3
            elif tokens[index + 2 : index + 3] == ["cents"] and tokens[index + 1].isdigit():
                cents = [tokens[index + 1]]
                index += 2
            result += ["usd", dollars] + cents
        else:
            if token != "usd":  # заглушка знака доллара: сумма уже приведена к одному виду
                result.append(token)
        index += 1
    return result


DOLLAR_SIGN = re.compile(r"\$\s*(\d+)(?:[.,](\d{1,2}))?")


def _spelled_dollars(match):
    """$142.50 -> «usd 142 dollars 50 cents», теми же словами, что и в эталоне."""
    dollars, cents = match.group(1), match.group(2)
    return f" usd {dollars} dollars " + (f"{cents} cents " if cents else "")


def difference(reference, hypothesis):
    """Число отличий (замена, пропуск, лишнее слово) по расстоянию Левенштейна над словами."""
    left, right = words(reference), words(hypothesis)
    row = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        following = [i]
        for j, b in enumerate(right, 1):
            following.append(min(following[-1] + 1, row[j] + 1, row[j - 1] + (a != b)))
        row = following
    return row[-1]


def seconds(samples):
    return len(samples) / SAMPLE_RATE


def finite(samples):
    """Отсчёты NaN и Inf заменяются нулём: библиотека их не переносит."""
    data = np.asarray(samples, dtype=np.float32)
    return np.ascontiguousarray(np.nan_to_num(data, nan=0.0, posinf=0.0, neginf=0.0), dtype=np.float32)


def dbfs(value):
    return 20 * math.log10(value) if value > 0 else -math.inf
