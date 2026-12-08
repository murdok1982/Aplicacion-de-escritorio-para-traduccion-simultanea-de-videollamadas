# RELEASE NOTES — BABELPIPE

## `0.2.0-remediated` (Package Version `0.1.0` in `pyproject.toml`) — 2026-12-08

**Release Status:** `VERIFIED_MOCK` (Software Architecture, WebSocket->Pipeline E2E, Security Hardening, License Gate, Benchmarks, and Packaging verified on Linux x86_64; hardware PipeWire & neural model execution pending on target workstation).

---

### Highlights

1. **Full WebSocket -> AI Pipeline Execution (`server/main.py`, `server/session.py`, `server/pipeline/factory.py`):**
   - Replaced frame-echo server stub with real `SessionManager` + `PipelineOrchestrator` execution (`AudioChunk -> VAD -> STT -> LanguageIntel -> Translator -> TTS -> WS`).
   - Added strict session isolation (`UUID`), inbound/outbound queue bounds, cancellation, and buffer clearing on close.
   - Enforced zero silent fallbacks (`MODEL_MISSING` raised explicitly if production neural models/dependencies are requested but absent).

2. **Protocol, Reconnect & Streaming Stability (`shared/models.py`, `client/net/ws_client.py`):**
   - Fixed inbound binary deduplication keyed by `(stream_id, sequence)` independently of JSON `TtsChunkMessage.seq`, removing monkey-patches from `stream.py`, `call_mode.py`, and `main.py`.
   - Fixed `ReconnectMessage.last_seq` accuracy on dropped connections.

3. **Explicit CLI Modes & Unified Configuration (`client/main.py`, `client/config.py`, `server/config.py`):**
   - Added explicit modes: `setup`, `teardown`, `video`, `call`, `diagnostics`, `benchmark` alongside legacy flags (`--setup`, `--run`, `--teardown`).
   - Unified config precedence `CLI > env > config.toml > defaults` with canonical `BABELPIPE_SERVER_*` variables and `DeprecationWarning` migration support for legacy `BABELPIPE_HOST/PORT/TOKEN`.

4. **Audio Backend Abstraction & Voice Delivery (`client/audio/backend.py`, `client/audio/voice_delivery.py`):**
   - Implemented `AudioBackend` ABC + `PipeWireBackend`, and explicit `NotImplementedError` stubs for future WASAPI/CoreAudio backends.
   - Added `VoiceDeliveryEngine` with sequential anti-overlap delivery, newer-clause preemption, ducking sync, clipping prevention, and device recovery.

5. **Security & Privacy Hardening (`SEC-001` Resolved):**
   - Switched default WebSocket auth to `Authorization: Bearer` headers (`send_query_token=False`, `allow_query_token=False`).
   - Enforced mandatory `wss://` TLS on non-local hosts.
   - Fixed `websockets` child-logger DEBUG redaction leak (`_BearerRedactingFilter` on child loggers).
   - Preserved strict zero-persistence default for PCM audio and conversation transcripts.

6. **Language Intelligence & Translator Resilience (`server/pipeline/language_intel.py`, `server/pipeline/translator.py`):**
   - Added Unicode/unit normalization, per-profile glossaries, ASR artifact cleanup, and prompt-injection tag sanitization.
   - Added `ResilientTranslator` with bounded timeouts, cancellation, retries, and circuit breaker.

---

### Known Limitations / Target Host Verification Required

- Build host lacks `pactl`, active PipeWire user daemon, GTK4 GI typelib, `inference` dependencies, and PyPI network access (`pip-audit` offline).
- Hardware and neural-model validation must be executed on the target Linux desktop via `pytest tests/ --hardware -v` and `uv run pip-audit`.
