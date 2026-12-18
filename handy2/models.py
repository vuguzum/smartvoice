"""Каталог моделей: файлы в старом формате whisper.cpp (раздел D7).

Каталог `~/.local/share/smart-voice/models/` и дополнительные пути к файлам
моделей из настроек. Из каждого файла читается заголовок: по нему
определяются тип модели и тип квантования. Файлы другого формата, в том
числу gguf, в список не попадают: библиотека распознавания их не читает.

Заголовок старого формата: сигнатура и 11 чисел по 4 байта (малый порядок),
как их читает whisper.cpp (whisper_model_load):
сигнатура, n_vocab, n_audio_ctx, n_audio_state, n_audio_head, n_audio_layer,
n_text_ctx, n_text_state, n_text_head, n_text_layer, n_mels, ftype.
ftype равен версии квантования, умноженной на 1000, плюс тип ggml_ftype.
"""

import struct
from dataclasses import dataclass
from pathlib import Path

from handy2 import paths
from handy2.i18n import t

MODELS_DIR = paths.MODELS_DIR
MODEL_SUFFIX = ".bin"

HUGGING_FACE = "https://huggingface.co/{}/resolve/main/{}"


@dataclass(frozen=True)
class Source:
    """Откуда берётся известная модель: репозиторий Hugging Face, размер и SHA-256 файла."""

    name: str  # имя файла модели
    repository: str
    size: int
    sha256: str
    model: str  # тип модели для списка, например «large v3»
    quantization: str  # тип квантования для списка, например «q8_0»

    @property
    def url(self):
        return HUGGING_FACE.format(self.repository, self.name)

    def info(self, directory):
        """ModelInfo, каким модель будет в каталоге `directory` после скачивания."""
        return ModelInfo(
            path=str(Path(directory) / self.name),
            name=self.name,
            size=self.size,
            model=self.model,
            quantization=self.quantization,
        )


# Известные модели: приложение показывает их в списке настроек и скачивает, когда файла нет.
KNOWN = {
    "ggml-whisper-large-v3-q8_0.bin": Source(
        "ggml-whisper-large-v3-q8_0.bin",
        "terriblekiwi/whisper-large-v3-whispercpp-q8_0",
        1_656_538_283,
        "24bc434f372355688ab9a623077a63e5361a1c41f4d8d648977e39f9b060f09e",
        "large v3",
        "q8_0",
    ),
    "ggml-large-v3-q5_0.bin": Source(
        "ggml-large-v3-q5_0.bin",
        "Pomni/whisper-large-v3-ggml-allquants",
        1_081_140_203,
        "d75795ecff3f83b5faa89d1900604ad8c780abd5739fae406de19f23ecd98ad1",
        "large v3",
        "q5_0",
    ),
}
DEFAULT_MODEL = "ggml-whisper-large-v3-q8_0.bin"

MAGIC = 0x67676D6C  # «lmgg» в файле
HEADER = struct.Struct("<I11I")
QNT_VERSION_FACTOR = 1000

# Число звуковых слоёв → тип модели (whisper_model_load).
LAYERS_TO_TYPE = {4: "tiny", 6: "base", 12: "small", 24: "medium", 32: "large"}

# ggml_ftype → тип квантования (ggml.h). Тип 4 (Q4_1 с F16) пропущен:
# whisper.cpp такой файл не открывает.
FTYPES = {
    0: "f32",
    1: "f16",
    2: "q4_0",
    3: "q4_1",
    7: "q8_0",
    8: "q5_0",
    9: "q5_1",
    10: "q2_k",
    11: "q3_k",
    12: "q4_k",
    13: "q5_k",
    14: "q6_k",
    15: "iq2_xxs",
    16: "iq2_xs",
    17: "iq3_xxs",
    18: "iq1_s",
    19: "iq4_nl",
    20: "iq3_s",
    21: "iq2_s",
    22: "iq4_xs",
    23: "iq1_m",
    24: "bf16",
    25: "mxfp4",
}

WHISPER_V3_VOCAB = 51866  # у large v3 словарь шире, чем у large v2


@dataclass(frozen=True)
class ModelInfo:
    path: str  # полный путь
    name: str  # имя файла
    size: int  # размер в байтах
    model: str  # тип модели, например «large v3»
    quantization: str  # тип квантования, например «q8_0»


def read_header(path):
    """Словарь с полями заголовка модели. Бросает ValueError с причиной."""
    try:
        with open(path, "rb") as stream:
            raw = stream.read(HEADER.size)
    except OSError as error:
        raise ValueError(t("файл не прочитан: {}", error)) from error
    if len(raw) < HEADER.size:
        raise ValueError(t("файл короче заголовка"))
    magic, *values = HEADER.unpack(raw)
    if magic != MAGIC:
        raise ValueError(t("это не файл модели в старом формате whisper.cpp"))
    names = (
        "n_vocab", "n_audio_ctx", "n_audio_state", "n_audio_head", "n_audio_layer",
        "n_text_ctx", "n_text_state", "n_text_head", "n_text_layer", "n_mels", "ftype",
    )
    header = dict(zip(names, values))
    header["quantization_version"] = header["ftype"] // QNT_VERSION_FACTOR
    header["ftype"] %= QNT_VERSION_FACTOR
    return header


def describe(path):
    """ModelInfo по файлу модели. Бросает ValueError с причиной."""
    try:
        header = read_header(path)
        size = Path(path).stat().st_size
    except OSError as error:
        raise ValueError(t("размер файла не определён: {}", error)) from error
    layers = header["n_audio_layer"]
    if layers not in LAYERS_TO_TYPE:
        raise ValueError(t("неизвестный тип модели: звуковых слоёв {}", layers))
    model = LAYERS_TO_TYPE[layers]
    if model == "large":
        version = " v3" if header["n_vocab"] == WHISPER_V3_VOCAB else " v2"
        # turbo: у large v3 turbo звуковых слоёв 32, текстовых 4.
        if 0 < header["n_text_layer"] < layers:
            version += " turbo"
        model += version
    ftype = header["ftype"]
    if ftype not in FTYPES:
        raise ValueError(t("неизвестный тип квантования: ftype {}", ftype))
    return ModelInfo(
        path=str(Path(path).resolve()),
        name=Path(path).name,
        size=size,
        model=model,
        quantization=FTYPES[ftype],
    )


def _candidates(source):
    """Файлы моделей по одному источнику: каталогу или файлу. Бросает ValueError."""
    if source.is_dir():
        return sorted(item for item in source.iterdir() if item.suffix == MODEL_SUFFIX)
    if not source.exists():
        raise ValueError(t("путь к моделям не найден: {}", source))
    if source.suffix == MODEL_SUFFIX:
        return [source]
    raise ValueError(t("не файл модели ({}): {}", MODEL_SUFFIX, source))


def scan(directory, extra_paths=()):
    """Модели из каталога и дополнительных путей.

    Дополнительный путь может вести к файлу модели или к каталогу.
    Возвращает (models, problems): модели, отсортированные по полному пути,
    и список описаний источников и файлов, которые не удалось прочитать.
    """
    candidates = []
    problems = []
    for source in [Path(directory), *(Path(item) for item in extra_paths)]:
        try:
            candidates.extend(_candidates(source))
        except ValueError as error:
            problems.append(str(error))
        except OSError as error:  # каталог без права чтения и подобные
            problems.append(t("каталог моделей не прочитан: {}: {}", source, error))
    models, seen = [], set()
    for candidate in candidates:
        try:
            key = candidate.resolve()
            models.append(describe(candidate))
        except (ValueError, OSError, RuntimeError) as error:
            problems.append(t("{}: {}", candidate, error))
            continue
        if key in seen:
            models.pop()
        else:
            seen.add(key)
    return sorted(models, key=lambda item: (item.path, item.name)), problems


def not_installed(directory=None, extra_paths=()):
    """Известные модели, файла которых нет ни в каталоге, ни в дополнительных путях.

    Каждая описывается как ModelInfo с путём в каталоге моделей, куда она будет скачана.
    """
    directory = Path(directory) if directory else MODELS_DIR
    missing = []
    for name, source in KNOWN.items():
        extra = [Path(item) for item in extra_paths]  # как в scan: путь берётся как записан
        places = [directory / name, *(item / name for item in extra if item.is_dir())]
        places.extend(item for item in extra if item.is_file() and item.name == name)
        if not any(place.is_file() for place in places):
            missing.append(source.info(directory))
    return missing
