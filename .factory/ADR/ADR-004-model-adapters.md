# ADR-004: Model Adapters, License Exclusions & No Silent Fallbacks

- **Status:** ACCEPTED
- **Date:** 2026-12-08
- **Owners:** `@architect`, `@ai-engineer`, `@security-auditor`

## Context
Real adapters (`SileroVAD`, `FasterWhisperSTT`, `WhisperCppSTT`, `OpusMTTranslator`, `LLMTranslator`, `KokoroTTS`, `Qwen3TTS`) exist alongside `Deterministic*` / `EnergyVAD` test adapters, plus strict license exclusions (`NLLB-200`, `XTTS v2`, `F5-TTS`, `Piper`, `espeak-ng`/`phonemizer`).

## Decision
1. Preserve all license exclusions (`LICENSE_VIOLATION` gate + `uv` `exclude-dependencies`).
2. Never silently fall back to `Deterministic*` when a production adapter (`silero-vad`, `faster-whisper`, `whisper.cpp`, `opus-mt`, `llm`, `kokoro`, `qwen3-tts`) is requested: fail explicitly with `MODEL_MISSING` or `MODEL_ERROR`.
3. `Deterministic*` / `mock-*` adapters are selected explicitly by name for tests, benchmarks, and mock mode.
4. No implicit model downloads in code; local paths (`BABELPIPE_MODEL_*_PATH`) or pre-cached models are validated explicitly, with optional SHA-256 verification.
5. `pywhispercpp` is declared as an optional extra (`whispercpp`) in `pyproject.toml`; `Qwen3TTS` remains optional/unbundled unless `qwen-tts` is installed.
6. Translation prefers local NMT (`OpusMTTranslator`) over LLM when configured for supported pairs, and `LLMTranslator` wraps untrusted ASR text in `<source>...</source>` delimiters.
