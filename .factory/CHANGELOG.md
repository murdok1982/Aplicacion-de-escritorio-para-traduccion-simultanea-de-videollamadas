# CHANGELOG — BABELPIPE SDD REMEDIATION

## [0.2.0-remediated] - 2026-12-08

### Added
- Full end-to-end WebSocket pipeline integration (`server/main.py` + `server/session.py` + `server/pipeline/factory.py`) wiring binary frames and JSON control events through `SessionManager` and `PipelineOrchestrator` (`VAD -> STT -> LanguageIntel -> Translator -> TTS -> WS`).
- `AudioBackend` abstraction (`client/audio/backend.py`) with `PipeWireBackend` and explicit unimplemented `WindowsAudioBackend`/`MacOSAudioBackend` stubs.
- `LanguageIntelEngine` (`server/pipeline/language_intel.py`) with whitespace normalization, per-profile glossaries, ASR artifact cleanup, and prompt-injection neutralization.
- `ResilientTranslator` (`server/pipeline/translator.py`) with timeout, cancellation, bounded retry, and circuit breaker (`CircuitBreakerOpenError`).
- `VoiceDeliveryEngine` (`client/audio/voice_delivery.py`) with clause preemption, sequential anti-overlap delivery, ducking hooks, clipping prevention, and device recovery.
- Explicit CLI modes (`setup`, `teardown`, `video`, `call`, `diagnostics`, `benchmark`) plus unified config precedence (`CLI > env > config.toml > defaults`).
- Automated license gate (`scripts/check-licenses.py`), hardened CI workflow (`.github/workflows/ci.yml`), and expanded test suites (`tests/performance/`, `tests/security/`, `tests/integration_mock/`, `tests/integration_hardware/`, `tests/packaging/`, `tests/integration/test_ws_pipeline_e2e.py`).
- Architectural Decision Records (`ADR-001` through `ADR-008`) and SDD governance documents in `.factory/`.

### Changed
- Fixed `WSClient` binary `(stream_id, sequence)` deduplication and `TtsChunkMessage` correlation, removing monkey-patches across `stream.py`, `call_mode.py`, and `main.py`.
- Replaced legacy `?token=` query default with `Authorization: Bearer` headers (`send_query_token=False`, `allow_query_token=False`) and enforced TLS for remote hosts.
- Fixed clean-checkout WAV fixture auto-generation in `tests/conftest.py`.
- Upgraded `ControlPanel` and `SubtitleOverlay` with operational telemetry and privacy status controls.

### Security
- Fixed `SEC-001` where `websockets` child loggers could log raw `Authorization: Bearer` headers at `DEBUG` level.
- Kept strict zero-persistence defaults for PCM audio and conversation transcripts.
