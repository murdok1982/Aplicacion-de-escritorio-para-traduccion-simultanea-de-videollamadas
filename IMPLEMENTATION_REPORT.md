# IMPLEMENTATION REPORT — BABELPIPE

**Scope:** Architecture, SDD contracts, and code changes implemented across `shared/`, `server/`, `client/`, `scripts/`, `.github/`, `.factory/`, and `tests/`.

---

## 1. SDD Contracts & Architecture Decisions Created

- Governance & Audits in `.factory/`:
  - `.factory/BASELINE_AUDIT.md`, `.factory/FINDINGS.md`, `.factory/REMEDIATION_PLAN.md`
  - `.factory/AGENTS.md`, `.factory/PRIVACY_POLICY.md`, `.factory/TEST_STRATEGY.md`, `.factory/PERFORMANCE_BENCHMARKS.md`, `.factory/ITERATION_LOG.md`, `.factory/STATE.md`, `.factory/CHANGELOG.md`
  - Updated `.factory/SPEC.md`, `.factory/ARCHITECTURE.md`, `.factory/TASKS.md`, `.factory/SECURITY_AUDIT.md`
- Architecture Decision Records (`.factory/ADR/`):
  - `ADR-001-audio-backend-abstraction.md`
  - `ADR-002-session-isolation.md`
  - `ADR-003-streaming-protocol.md`
  - `ADR-004-model-adapters.md`
  - `ADR-005-buffer-management.md`
  - `ADR-006-cross-platform-roadmap.md`
  - `ADR-007-privacy-by-design.md`
  - `ADR-008-inference-scheduling.md`

---

## 2. Core Technical Remediations Implemented

### 2.1 End-to-End WebSocket -> Pipeline Integration (`server/`)
- **`server/pipeline/factory.py`**: Implements `build_pipeline_adapters()` and `verify_file_sha256()`. Instantiates explicit deterministic adapters (`energy`, `deterministic`, `mock-*`) or production adapters (`silero-vad`, `faster-whisper`, `whispercpp`, `opus-mt`, `llm`, `kokoro`, `qwen3-tts`) with **zero silent fallbacks** (`PipelineError(code="MODEL_MISSING")` when dependencies/weights are absent).
- **`server/session.py`**: Implements `ManagedSession` and `SessionManager`. Each WebSocket connection receives an isolated UUID session with independent inbound/outbound bounded queues, language settings, `LanguageIntelEngine`, sequence tracking, and `PipelineOrchestrator`. Teardown cancels tasks, clears buffers, and resets sequence tables (`ADR-002`).
- **`server/main.py`**: Migrated to `websockets.asyncio.server`, added `SSLContext` TLS support, enforces `Authorization: Bearer` with `hmac.compare_digest` (`allow_query_token=False` by default), validates `AudioFrame` (`shared/protocol.py`) and Pydantic v2 control messages (`shared/models.py`), and drives live bidirectional RX/TX audio frames through `SessionManager` -> `PipelineOrchestrator` -> outbound `SubtitleMessage` / `TranslatedMessage` / `DuckMessage` / `TtsChunkMessage` / binary TTS frames.

### 2.2 Protocol & Resilient Client Streaming (`shared/`, `client/net/`)
- **`shared/models.py`**: Extended `SubtitleMessage`, `TranslatedMessage`, `DuckMessage`, and `TtsChunkMessage` with optional backward-compatible `clause_id` / `correlation_id` (plus `stream` on `TtsChunkMessage`) and added `MetricsMessage` to the `ControlMessage` discriminated union.
- **`client/net/ws_client.py`**:
  - Fixed inbound binary deduplication to key by `(stream_id, sequence)` separately from JSON `TtsChunkMessage.seq`, allowing removal of `_handle_text` / `_seen_set` monkey-patches from `client/net/stream.py`, `client/call_mode.py`, and `client/main.py`.
  - Switched default auth delivery to `Authorization: Bearer` headers (`send_query_token=False`).
  - Fixed `ReconnectMessage.last_seq` to compute from actually transmitted wire history (`self._sent_frames[-1][1]`) and handled `1008 AUTH_FAILED` cleanly in `_read_loop`.

### 2.3 Unified Configuration & Explicit CLI Modes (`client/`, `server/`)
- **`client/config.py` & `server/config.py`**: Standardized precedence `CLI > env > config.toml > defaults`, canonical variables (`BABELPIPE_SERVER_HOST/PORT/TOKEN/TLS/...`, `BABELPIPE_AUDIO_*`, `BABELPIPE_PIPELINE_*`, `BABELPIPE_MODEL_*`), documented legacy aliases (`BABELPIPE_HOST/PORT/TOKEN`, `BABELPIPE_AUDIO_BACKEND_HOST/PORT`) with `DeprecationWarning`, and remote TLS enforcement.
- **`client/main.py`**: Supports explicit subcommand modes `setup`, `teardown`, `video`, `call`, `diagnostics`, `benchmark`, plus legacy flags `--setup`, `--run`, `--teardown`. Wired `load_settings()`, `AppState`, `call_mode.run_call_mode()`, `SubtitleOverlay`, and `ControlPanel`.

### 2.4 Audio Backend, Language Intelligence, Translation Resilience & Voice Delivery
- **`client/audio/backend.py`**: Added `AudioBackend` ABC (12 abstract operations), `PipeWireBackend` implementation, and explicit unimplemented `WindowsAudioBackend` / `MacOSAudioBackend` stubs raising `NotImplementedError`.
- **`server/pipeline/language_intel.py`**: Added `LanguageIntelEngine`, `GlossaryProfile`, `sanitize_untrusted_text`, `normalize_text`, and `detect_language_hint` (NFC normalization, unit standardization, glossary replacement, ASR cleanup, prompt/control tag stripping, zero persistence).
- **`server/pipeline/translator.py` & `orchestrator.py` & `base.py`**: Added `AudioChunk.is_final`, `stream_mode` propagation, `ResilientTranslator` (timeout, cancellation, bounded retry, `CircuitBreakerOpenError`), and TTS clause cancellation when newer clauses preempt active synthesis.
- **`client/audio/voice_delivery.py`**: Added `VoiceDeliveryEngine` with sequential anti-overlap delivery, clause preemption, ducking sync, volume control, clipping prevention, and device recovery.
- **`client/overlay/subtitle_window.py` & `client/ui/control_panel.py`**: Added `show_bilingual`, `set_privacy_status`, `configure_display` (opacity, position, font_size, compact_mode) and `PanelTelemetry` / `update_telemetry` while keeping plain-text `set_label()` rendering.

### 2.5 Clean-Checkout Fixtures, License Gate & CI
- **`tests/conftest.py`**: Added `ensure_wav_fixtures()` autouse session fixture generating missing synthetic WAVs and added `--hardware` CLI option so hardware tests skip safely unless explicitly requested.
- **`scripts/check-licenses.py`**: Programmatic license/exclusion gate checking `pyproject.toml`, `uv.lock`, and `NOTICE`.
- **`scripts/package.sh` & `.github/workflows/ci.yml`**: Hardened `UV_PROJECT_ENVIRONMENT` support, integrated `check-licenses.py`, and defined CI pipeline stages.
