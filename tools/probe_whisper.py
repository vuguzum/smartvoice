"""Опытный скрипт: распознавание WAV через библиотеку whisper.cpp.

Загружает libwhisper по заданному пути через ctypes, печатает версию, список
включённых бэкендов и тип модели, распознаёт WAV-файлы и печатает текст,
время загрузки модели и время распознавания каждого файла.

Примеры:
    python tools/probe_whisper.py --wav tests/fixtures/audio/ru-01.wav
    python tools/probe_whisper.py --library /usr/lib/x86_64-linux-gnu/libwhisper.so.1 --wav A.wav --repeat 3
    python tools/probe_whisper.py --wav A.wav --cpu --threads 16 --language ru

Ошибки (библиотека не загружена, модель не открыта, распознавание не удалось)
дают понятное сообщение и код завершения 1. Запускать интерпретатором окружения
Handy 2 (/home/alex/.venvs/handy2/bin/python): нужен numpy.
"""

import argparse
import ctypes
import os
import sys
import time
import wave
from pathlib import Path

try:
    import numpy as np
except ImportError:
    np = None  # проверяется в main: нужен интерпретатор окружения Handy 2

HANDY_MODEL = Path(
    "~/.cache/huggingface/hub/models--handy-computer--whisper-large-v3-gguf/blobs/"
    "2fa1a5f179f8a511a53e2108db270aa4af3ce08cd976af4180e2854666bb4ba3"
).expanduser()
RATE = 16000
LANGUAGE_CODES = ("auto", "ru", "en")

# Описания структур повторяют заголовок whisper.h версии 1.8.3. Порядок полей
# менять нельзя: библиотека читает их по смещениям. Порядок сверить по whisper.h
# при смене версии библиотеки.


class WhisperAhead(ctypes.Structure):
    _fields_ = [("n_text_layer", ctypes.c_int), ("n_head", ctypes.c_int)]


class WhisperContextParams(ctypes.Structure):
    _fields_ = [
        ("use_gpu", ctypes.c_bool),
        ("flash_attn", ctypes.c_bool),
        ("gpu_device", ctypes.c_int),
        ("dtw_token_timestamps", ctypes.c_bool),
        ("dtw_aheads_preset", ctypes.c_int),
        ("dtw_n_top", ctypes.c_int),
        ("n_heads", ctypes.c_size_t),
        ("heads", ctypes.POINTER(WhisperAhead)),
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


class WhisperError(Exception):
    """Библиотека или модель недоступны, распознавание не удалось."""


def load_library(path):
    """Загружает libwhisper и настраивает сигнатуры нужных функций."""
    if not Path(path).exists():
        raise WhisperError(f"библиотека не найдена: {path}")
    try:
        lib = ctypes.CDLL(str(path))
    except OSError as error:
        raise WhisperError(f"библиотека не загружена: {path}: {error}") from error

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
    try:
        functions = {}
        for name, (arguments, result) in signatures.items():
            function = getattr(lib, name)
            function.argtypes = arguments
            function.restype = result
            functions[name] = function
    except AttributeError as error:
        raise WhisperError(f"в библиотеке нет нужной функции: {error}") from error
    return functions


def read_wav(path):
    """Читает WAV и возвращает отсчёты float32; моно или один канал из многих."""
    try:
        with wave.open(str(path), "rb") as wav:
            rate, channels, width = wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
            frames = wav.readframes(wav.getnframes())
    except (OSError, wave.Error, EOFError) as error:
        raise WhisperError(f"файл {path} не прочитан: {error}") from error
    if rate != RATE:
        raise WhisperError(f"файл {path}: частота {rate} Гц, нужна {RATE}")
    if width not in (2, 4):
        raise WhisperError(f"файл {path}: разрядность {width * 8} бит, нужны 16 или 32")
    if len(frames) % width:
        raise WhisperError(f"файл {path}: запись обрывается посреди отсчёта")
    if width == 2:
        data = np.frombuffer(frames, "<i2").astype(np.float32) / 32768
    else:
        data = np.frombuffer(frames, "<i4").astype(np.float32) / 2147483648
    if channels > 1:
        if len(data) % channels:
            raise WhisperError(f"файл {path}: запись обрывается посреди кадра")
        data = data.reshape(-1, channels).mean(axis=1)
    return np.ascontiguousarray(data, dtype=np.float32)


def open_model(functions, path, use_gpu):
    """Загружает модель. Возвращает (контекст, тип модели, секунды загрузки)."""
    if not Path(path).is_file():
        raise WhisperError(f"файл модели не найден: {path}")
    box = functions["whisper_context_default_params_by_ref"]()
    if not box:
        raise WhisperError("библиотека не выделила параметры контекста")
    try:
        params = box.contents
        params.use_gpu = use_gpu
        started = time.perf_counter()
        context = functions["whisper_init_from_file_with_params"](os.fsencode(str(path)), params)
        elapsed = time.perf_counter() - started
    finally:
        functions["whisper_free_context_params"](box)
    if not context:
        raise WhisperError(f"модель не загружена: {path}")
    return context, (functions["whisper_model_type_readable"](context) or b"?").decode(), elapsed


def transcribe(functions, context, data, language, threads):
    """Распознаёт отсчёты. Возвращает (текст, код языка по ISO 639-1, секунды)."""
    box = functions["whisper_full_default_params_by_ref"](0)  # WHISPER_SAMPLING_GREEDY
    if not box:
        raise WhisperError("библиотека не выделила параметры распознавания")
    try:
        params = box.contents
        if threads:
            params.n_threads = threads
        params.language = language.encode()
        params.print_progress = False
        params.print_realtime = False
        params.print_timestamps = False
        params.no_timestamps = True
        samples = (ctypes.c_float * len(data)).from_buffer_copy(data)
        started = time.perf_counter()
        code = functions["whisper_full"](context, params, samples, len(data))
        elapsed = time.perf_counter() - started
    finally:
        functions["whisper_free_params"](box)
    if code != 0:
        raise WhisperError(f"распознавание не удалось, код {code}")
    count = functions["whisper_full_n_segments"](context)
    text = " ".join(
        (functions["whisper_full_get_segment_text"](context, index) or b"").decode("utf-8", "replace").strip()
        for index in range(count)
    )
    return text, functions["whisper_full_lang_id"](context), elapsed


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Распознавание WAV через libwhisper, опытный скрипт")
    parser.add_argument("--library", default="/usr/lib/x86_64-linux-gnu/libwhisper.so.1", help="путь к libwhisper")
    parser.add_argument("--model", default=str(HANDY_MODEL), help="файл модели gguf; по умолчанию файл модели Handy")
    parser.add_argument("--wav", nargs="+", required=True, help="файлы WAV 16 кГц")
    parser.add_argument("--language", choices=LANGUAGE_CODES, default="auto", help="язык речи или auto")
    parser.add_argument("--threads", type=int, default=0, help="нити процессора, 0 означает выбор библиотеки")
    parser.add_argument("--cpu", action="store_true", help="не использовать видеокарту")
    parser.add_argument("--repeat", type=int, default=1, help="сколько раз распознать каждый файл")
    args = parser.parse_args(argv)
    if args.threads < 0:
        parser.error("--threads не может быть отрицательным")
    if args.repeat < 1:
        parser.error("--repeat должно быть не меньше 1")
    return args


def main(argv=None):
    args = parse_args(argv)
    if np is None:
        print("Ошибка: нет numpy, нужен интерпретатор окружения Handy 2 (/home/alex/.venvs/handy2/bin/python)", file=sys.stderr)
        return 1
    try:
        functions = load_library(args.library)
        data = [(Path(path), read_wav(path)) for path in args.wav]
    except WhisperError as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1

    print(f"библиотека {args.library}")
    print(f"версия whisper.cpp {(functions['whisper_version']() or b'?').decode()}")
    print(f"бэкенды: {(functions['whisper_print_system_info']() or b'?').decode()}")
    try:
        context, model_type, load_seconds = open_model(functions, args.model, not args.cpu)
    except WhisperError as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1
    try:
        print(f"модель {Path(args.model).name}: {model_type}, загрузка {load_seconds:.2f} с, {'процессор' if args.cpu else 'видеокарта'}")
        for path, samples in data:
            for attempt in range(1, args.repeat + 1):
                try:
                    text, language_id, seconds = transcribe(functions, context, samples, args.language, args.threads)
                except WhisperError as error:
                    print(f"Ошибка: {error}", file=sys.stderr)
                    return 1
                note = f" (повтор {attempt})" if args.repeat > 1 else ""
                print(f"{path.name}: {len(samples) / RATE:.2f} с звука, распознавание {seconds:.2f} с, язык {language_id}{note}")
                print(f"  {text}")
    finally:
        functions["whisper_free"](context)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
