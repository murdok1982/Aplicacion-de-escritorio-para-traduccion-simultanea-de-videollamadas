"""Motor de inteligencia lingüística para BabelPipe (Fase 2 §4.7 / REQ-11).

Responsabilidades:
* Detección ligera de idioma (sin red ni dependencias externas).
* Normalización lingüística (Unicode NFC, espacios, puntuación, números/unidades).
* Glosarios por perfil (nombres propios, terminología técnica, siglas).
* Corrección determinista de errores comunes de reconocimiento (ASR).
* Frontera estricta de datos no confiables: limpia etiquetas o secuencias de
  control para que el texto reconocido jamás se convierta en instrucciones
  para modelos de traducción LLM.

Política de privacidad: todo estado vive en memoria por perfil/sesión; nunca
persiste transcripciones ni conversaciones en disco.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field

__all__ = [
    "GlossaryProfile",
    "LanguageIntelEngine",
    "detect_language_hint",
    "normalize_text",
    "sanitize_untrusted_text",
]

_MULTISPACE_RE = re.compile(r"[ \t\r\n]+")
_PUNCT_SPACE_RE = re.compile(r"\s+([,.;:!?])")
_INJECTION_TAG_RE = re.compile(
    r"</?(?:source|system|assistant|user|instruction|prompt)[^>]*>|<\|[^|]{1,64}\|>",
    re.IGNORECASE,
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_HIRAGANA_KATAKANA_RE = re.compile(r"[\u3040-\u30ff]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")

_SPANISH_MARKERS = frozenset(
    {"el", "la", "los", "las", "de", "que", "y", "en", "para", "con", "cómo", "estás", "mañana"}
)
_ENGLISH_MARKERS = frozenset(
    {"the", "is", "are", "you", "hello", "how", "and", "for", "with", "tomorrow", "this", "that"}
)
_FRENCH_MARKERS = frozenset(
    {"le", "la", "les", "et", "est", "bonjour", "comment", "avec", "pour", "dans", "ça"}
)
_GERMAN_MARKERS = frozenset(
    {"der", "die", "das", "und", "ist", "hallo", "wie", "mit", "für", "nicht", "sie"}
)

_UNIT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(\d+)\s+milisegundos\b", re.IGNORECASE), r"\1 ms"),
    (re.compile(r"\b(\d+)\s+milliseconds\b", re.IGNORECASE), r"\1 ms"),
    (re.compile(r"\b(\d+)\s+kilohertz\b", re.IGNORECASE), r"\1 kHz"),
    (re.compile(r"\b(\d+)\s+hertz\b", re.IGNORECASE), r"\1 Hz"),
    (re.compile(r"\b(\d+)\s+por\s+ciento\b", re.IGNORECASE), r"\1%"),
    (re.compile(r"\b(\d+)\s+percent\b", re.IGNORECASE), r"\1%"),
)


def sanitize_untrusted_text(text: str) -> str:
    """Neutraliza etiquetas de control/prompt-injection en texto reconocido."""
    cleaned = unicodedata.normalize("NFC", text)
    cleaned = "".join(ch for ch in cleaned if ch == "\n" or ord(ch) >= 32)
    cleaned = _INJECTION_TAG_RE.sub(" ", cleaned)
    return _MULTISPACE_RE.sub(" ", cleaned).strip()


def normalize_text(text: str, *, normalize_units: bool = True) -> str:
    """Normaliza espacios, comillas tipográficas, puntuación y unidades."""
    cleaned = sanitize_untrusted_text(text)
    if not cleaned:
        return ""
    cleaned = (
        cleaned.replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2018", "'")
        .replace("\u2019", "'")
    )
    if normalize_units:
        for pattern, replacement in _UNIT_PATTERNS:
            cleaned = pattern.sub(replacement, cleaned)
    cleaned = _PUNCT_SPACE_RE.sub(r"\1", cleaned)
    return _MULTISPACE_RE.sub(" ", cleaned).strip()


def detect_language_hint(text: str, default: str = "en") -> str:
    """Heurística determinista de idioma sin red (para selección ``auto``)."""
    stripped = text.strip()
    if not stripped:
        return default
    if _HIRAGANA_KATAKANA_RE.search(stripped):
        return "ja"
    if _HANGUL_RE.search(stripped):
        return "ko"
    if _CJK_RE.search(stripped):
        return "zh"
    if _CYRILLIC_RE.search(stripped):
        return "ru"
    if any(ch in stripped for ch in ("¿", "¡", "ñ", "Ñ")):
        return "es"

    tokens = {tok.strip(".,!?;:\"'()[]{}").lower() for tok in stripped.split()}
    scores = {
        "es": len(tokens & _SPANISH_MARKERS),
        "en": len(tokens & _ENGLISH_MARKERS),
        "fr": len(tokens & _FRENCH_MARKERS),
        "de": len(tokens & _GERMAN_MARKERS),
    }
    best_lang, best_score = max(scores.items(), key=lambda item: item[1])
    if best_score > 0:
        return best_lang
    return default


@dataclass(frozen=True, slots=True)
class GlossaryProfile:
    """Glosario y reglas deterministas de un perfil (sin historial)."""

    name: str = "default"
    terms: Mapping[str, str] = field(default_factory=dict)
    asr_corrections: Mapping[str, str] = field(default_factory=dict)
    normalize_units: bool = True


class LanguageIntelEngine:
    """Aplica normalización, corrección ASR, glosario y aislamiento de datos."""

    def __init__(
        self,
        profile: GlossaryProfile | None = None,
        *,
        context_window_clauses: int = 0,
    ) -> None:
        self.profile = profile if profile is not None else GlossaryProfile()
        self.context_window_clauses = max(0, int(context_window_clauses))
        self._recent_clauses: list[str] = []
        self._asr_patterns = self._compile_patterns(self.profile.asr_corrections)
        self._term_patterns = self._compile_patterns(self.profile.terms)

    @staticmethod
    def _compile_patterns(mapping: Mapping[str, str]) -> list[tuple[re.Pattern[str], str]]:
        # Ordenar por longitud descendente para evitar reemplazos parciales.
        items = sorted(mapping.items(), key=lambda pair: len(pair[0]), reverse=True)
        compiled: list[tuple[re.Pattern[str], str]] = []
        for src, dst in items:
            if not src.strip():
                continue
            pattern = re.compile(rf"(?<!\w){re.escape(src)}(?!\w)", re.IGNORECASE)
            compiled.append((pattern, dst))
        return compiled

    def process_transcript(self, text: str, *, source_lang: str = "auto") -> tuple[str, str]:
        """Normaliza una transcripción ASR y resuelve el idioma detectado."""
        cleaned = normalize_text(text, normalize_units=self.profile.normalize_units)
        for pattern, replacement in self._asr_patterns:
            cleaned = pattern.sub(replacement, cleaned)
        for pattern, replacement in self._term_patterns:
            cleaned = pattern.sub(replacement, cleaned)
        cleaned = normalize_text(cleaned, normalize_units=False)
        detected = (
            detect_language_hint(cleaned)
            if source_lang.lower() == "auto"
            else source_lang.lower()
        )
        if cleaned and self.context_window_clauses > 0:
            self._recent_clauses.append(cleaned)
            if len(self._recent_clauses) > self.context_window_clauses:
                self._recent_clauses.pop(0)
        return cleaned, detected

    def prepare_for_translation(self, text: str) -> str:
        """Garantiza que el texto es dato puro antes de entrar al traductor."""
        return sanitize_untrusted_text(text)

    def reset(self) -> None:
        """Limpia el contexto efímero en memoria al cerrar o reiniciar sesión."""
        self._recent_clauses.clear()
