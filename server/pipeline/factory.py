"""Fábrica explícita de adaptadores del pipeline BabelPipe (ADR-004 / REQ-04).

Construye ``VAD``, ``STT``, ``Translator`` y ``TTS`` a partir de la
configuración negociada por sesión sin ocultar jamás fallos de modelos reales:
si se solicita un adaptador de producción (``silero-vad``, ``faster-whisper``,
``opus-mt``, ``kokoro``, ``qwen3-tts``) y sus dependencias o modelos faltan,
se lanza ``PipelineError(code="MODEL_MISSING" | "SCHEMA")`` explícitamente.

Los adaptadores deterministas/mock (``mock-*``, ``deterministic``, ``energy``)
solo se instancian cuando se seleccionan de forma explícita.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from pydantic import SecretStr

from .base import STT, TTS, VAD, PipelineError, Translator
from .mock import MockSTT, MockTranslator, MockTTS, MockVAD
from .stt import DeterministicSTT, FasterWhisperSTT, WhisperCppSTT
from .translator import (
    DEFAULT_LLM_BASE_URL,
    DEFAULT_LLM_MODEL,
    DeterministicTranslator,
    LLMTranslator,
    OpusMTTranslator,
    ResilientTranslator,
    validate_model_name,
)
from .tts import DeterministicTTS, KokoroTTS, Qwen3TTS, validate_voice
from .vad import EnergyVAD, SileroVAD

__all__ = [
    "PipelineAdapters",
    "build_pipeline_adapters",
    "verify_file_sha256",
]

_CODE_SCHEMA = "SCHEMA"


def verify_file_sha256(path: Path, expected_hex: str) -> None:
    """Verifica el digest SHA-256 de un archivo de modelo antes de cargarlo."""
    normalized = expected_hex.strip().lower()
    if len(normalized) != 64 or any(ch not in "0123456789abcdef" for ch in normalized):
        raise PipelineError(_CODE_SCHEMA, "digest SHA-256 esperado inválido")
    if not path.is_file():
        raise PipelineError("MODEL_MISSING", f"archivo de modelo no encontrado: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    if digest.hexdigest() != normalized:
        raise PipelineError(
            "MODEL_ERROR", f"verificación SHA-256 fallida para {path.name}"
        )


@dataclass(frozen=True, slots=True)
class PipelineAdapters:
    """Conjunto de adaptadores instanciados y nombres de modelos activos."""

    vad: VAD
    stt: STT
    translator: Translator
    tts: TTS
    models: tuple[str, ...]


def build_pipeline_adapters(
    *,
    vad_name: str,
    stt_name: str,
    translator_name: str,
    tts_name: str,
    source_lang: str,
    target_lang: str,
    stt_path: str = "",
    translator_path: str = "",
    tts_path: str = "",
    llm_base_url: str = DEFAULT_LLM_BASE_URL,
    llm_model: str = DEFAULT_LLM_MODEL,
    llm_api_key: str | SecretStr = "ollama",
    llm_allowed_hosts: tuple[str, ...] = (),
    expected_hashes: Mapping[str, str] | None = None,
) -> PipelineAdapters:
    """Instancia los cuatro adaptadores sin fallbacks silenciosos."""
    validate_model_name(vad_name)
    validate_model_name(stt_name)
    validate_model_name(translator_name)
    validate_voice(tts_name)

    if expected_hashes:
        for label, path_str in (
            ("stt", stt_path),
            ("translator", translator_path),
            ("tts", tts_path),
        ):
            if label in expected_hashes and path_str:
                target = Path(path_str)
                if target.is_file():
                    verify_file_sha256(target, expected_hashes[label])

    vad = _build_vad(vad_name.strip().lower())
    stt = _build_stt(stt_name.strip().lower(), source_lang=source_lang, model_path=stt_path)
    translator = _build_translator(
        translator_name.strip().lower(),
        source_lang=source_lang,
        target_lang=target_lang,
        model_path=translator_path,
        llm_base_url=llm_base_url,
        llm_model=llm_model,
        llm_api_key=llm_api_key,
        llm_allowed_hosts=llm_allowed_hosts,
    )
    tts = _build_tts(tts_name.strip().lower(), model_path=tts_path)

    return PipelineAdapters(
        vad=vad,
        stt=stt,
        translator=translator,
        tts=tts,
        models=(vad_name, stt_name, translator_name, tts_name),
    )


def _build_vad(name: str) -> VAD:
    if name in {"silero-vad", "silero"}:
        return SileroVAD()
    if name in {"energy", "deterministic"}:
        return EnergyVAD()
    if name in {"mock-vad", "mock"}:
        return MockVAD()
    raise PipelineError(_CODE_SCHEMA, f"adaptador VAD desconocido: {name!r}")


def _build_stt(name: str, *, source_lang: str, model_path: str) -> STT:
    lang = None if source_lang.lower() == "auto" else source_lang.lower()
    if name in {"faster-whisper", "faster_whisper"}:
        return FasterWhisperSTT(language=lang)
    if name in {"whisper.cpp", "whispercpp", "whisper-cpp"}:
        return WhisperCppSTT(language=lang)
    if name in {"deterministic"}:
        return DeterministicSTT(language=lang)
    if name in {"mock-stt", "mock"}:
        return MockSTT()
    raise PipelineError(_CODE_SCHEMA, f"adaptador STT desconocido: {name!r}")


def _build_translator(
    name: str,
    *,
    source_lang: str,
    target_lang: str,
    model_path: str,
    llm_base_url: str,
    llm_model: str,
    llm_api_key: str | SecretStr,
    llm_allowed_hosts: tuple[str, ...],
) -> Translator:
    if name in {"opus-mt", "opus_mt", "ctranslate2"}:
        if not model_path:
            raise PipelineError(
                "MODEL_MISSING",
                "Opus-MT requiere BABELPIPE_MODEL_TRANSLATOR_PATH con el directorio CT2",
            )
        inner: Translator = OpusMTTranslator(
            model_path,
            source_lang=source_lang,
            target_lang=target_lang,
        )
        return ResilientTranslator(inner)
    if name in {"llm", "openai", "ollama"}:
        inner_llm: Translator = LLMTranslator(
            base_url=llm_base_url,
            model=llm_model,
            api_key=llm_api_key,
            allowed_hosts=llm_allowed_hosts,
            source_lang=source_lang,
            target_lang=target_lang,
        )
        return ResilientTranslator(inner_llm)
    if name in {"deterministic"}:
        return DeterministicTranslator(source_lang=source_lang, target_lang=target_lang)
    if name in {"mock-translator", "mock"}:
        return MockTranslator()
    raise PipelineError(_CODE_SCHEMA, f"adaptador Translator desconocido: {name!r}")


def _build_tts(name: str, *, model_path: str) -> TTS:
    if name in {"kokoro", "kokoro-82m"}:
        return KokoroTTS()
    if name in {"qwen3-tts", "qwen3", "qwen-tts"}:
        return Qwen3TTS(model_path=model_path or None)
    if name in {"deterministic"}:
        return DeterministicTTS()
    if name in {"mock-tts", "mock"}:
        return MockTTS()
    raise PipelineError(_CODE_SCHEMA, f"adaptador TTS desconocido: {name!r}")
