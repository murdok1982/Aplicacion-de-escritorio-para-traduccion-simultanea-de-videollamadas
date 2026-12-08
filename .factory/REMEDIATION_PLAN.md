# REMEDIATION PLAN — BABELPIPE

## 1. STRATEGY
Follow the strict P0 → P1 → P2 → P3 execution order without breaking valid existing tests (`364` baseline tests), preserving backward compatibility where safe and versioning any protocol additions cleanly.

---

## 2. PHASED EXECUTION PLAN

### P0 — MAKE IT WORK END-TO-END
1. **REMED-001 (P0-5):** Generate WAV fixtures reliably in `tests/conftest.py` so clean-checkout `pytest` passes 100% deterministically. Align SDD contracts in `.factory/`.
2. **REMED-002 (P0-2):** Unify Configuration Contract (`shared/config.py` or synchronized `client/config.py` + `server/config.py`):
   - Canonical env vars: `BABELPIPE_SERVER_HOST`, `BABELPIPE_SERVER_PORT`, `BABELPIPE_SERVER_TOKEN`, `BABELPIPE_SERVER_TLS_*`, `BABELPIPE_AUDIO_*`, `BABELPIPE_PIPELINE_*`, `BABELPIPE_MODEL_*`.
   - Documented legacy alias migration (`BABELPIPE_HOST` -> `BABELPIPE_SERVER_HOST`, `BABELPIPE_PORT` -> `BABELPIPE_SERVER_PORT`, `BABELPIPE_TOKEN` -> `BABELPIPE_SERVER_TOKEN`) with deprecation warnings (no secret values logged!).
   - Strict precedence: `CLI > env > config.toml > defaults`.
3. **REMED-003 (P0-4):** Fix `WSClient` deduplication & correlation semantics:
   - Separate text `TtsChunkMessage` correlation from binary `AudioFrame` deduplication, key binary dedup by `(stream_id, sequence)`, support optional `clause_id` / `stream` correlation without monkey-patching `_handle_text` or mutating `_seen_set`.
4. **REMED-004 (P0-1):** Build `server/session.py` (`SessionManager`) and wire `server/main.py` -> `PipelineOrchestrator` -> `VAD -> LanguageIntel -> STT -> Translator -> TTS -> WebSocket`:
   - Support deterministic/mock adapter selection (`mock` / `deterministic`) AND real production adapters (`silero-vad`, `faster-whisper`, `whisper.cpp`, `opus-mt`, `llm`, `kokoro`, `qwen3-tts`) via factory with clear `MODEL_MISSING` errors (no silent fake fallbacks in production!).
   - Handle `ConfigMessage`, `AudioConfigMessage`, `PttMessage`, `ResetMessage`, `ReconnectMessage`, `PingMessage`, and binary `AudioFrame` (`STREAM_RX` / `STREAM_TX`) end-to-end.
   - Emit `ready`, `subtitle`, `translated`, `duck`, `tts_chunk`, binary TTS `AudioFrame`, `metrics`, `pong`, `reconnect`, `error`.
5. **REMED-005 (P0-3):** Upgrade `client/main.py` to support explicit production modes:
   - `setup`, `teardown`, `video`, `call`, `diagnostics`, `benchmark` (keeping `--setup`, `--run`, `--teardown` compatible).
   - Load config via `client/config.py::load_settings()` + `client/state.py::AppState` + CLI overrides.
   - Wire `client/call_mode.py`, `SubtitleOverlay`, and `ControlPanel` (optional headless/no-ui flag for daemon mode).
   - Write full integration tests exercising `client -> real server/main.py -> PipelineOrchestrator -> client` (both `video` and `call` modes).

### P1 — MAKE IT ROBUST, SECURE & ARCHITECTURALLY SOUND
6. **REMED-006 (P1-1):** Security & Privacy Hardening:
   - `WSClient` sends `Authorization: Bearer <token>` header by default and stops putting tokens in query strings (`allow_query_token` disabled by default; server warns/rejects query tokens unless explicitly enabled for legacy migration).
   - Mandatory TLS (`wss://`) enforcement when `host` is non-local (`ServerSettings` TLS cert/key support + `WSClientSettings` TLS validation).
   - `PRIVACY_POLICY.md`, zero-persistence guarantees, explicit buffer clearing on session close.
7. **REMED-007 (P1-3):** `AudioBackend` abstraction (`client/audio/backend.py`):
   - `AudioBackend` ABC with all 12 contract methods.
   - `PipeWireBackend` wrapping `PipeWireGraph`, `PipeWireAudioTransport`, device enumeration via `pw-dump`/`pactl`, and `health_check()`.
   - Explicit `WindowsAudioBackend` and `MacOSAudioBackend` stubs raising `NotImplementedError` with clear platform-support notices (no fake compatibility).
8. **REMED-008 (P1-4):** Language Intelligence Engine (`server/pipeline/language_intel.py`):
   - Linguistic normalization, per-profile glossary substitution, acronym/number/date/unit formatting, ASR error correction, untrusted-data isolation wrapper.
   - Translation Engine resilience: timeout, cancellation, bounded retries, circuit breaker, explicit error propagation (no silent fallbacks).
9. **REMED-009 (P1-5):** Neural TTS Cancellation & `VoiceDeliveryEngine` (`client/audio/voice_delivery.py`):
   - Clause ID & cancellation token so newer clauses/interrupts cancel stale TTS synthesis and playback queue.
   - Anti-overlap playback policy, ducking sync, volume control, clipping protection, device recovery.
10. **REMED-010 (P1-6):** Migrate `server/main.py` and `server/pipeline/mock.py` off deprecated `websockets.legacy.server` to `websockets.asyncio.server`; add `whispercpp` optional extra to `pyproject.toml` if clean or document exact installation boundary.

### P2 — MAKE IT PROFESSIONAL
11. **REMED-011 (P2-3):** Upgrade `ControlPanel` and `SubtitleOverlay` with operational telemetry (server status, PipeWire status, devices, languages, mode, models, latency, CPU/RAM/GPU, connection quality, AEC, PTT, privacy indicator, overlay opacity/position/font-size/compact mode).
12. **REMED-012 (P2-1, P2-2, P2-4):**
    - Create `.github/workflows/ci.yml` (`uv`, `ruff`, `mypy`, `pytest`, `pip-audit`, secret scan, license gate, doc check, `package.sh --check`).
    - Implement `diagnostics` and `benchmark` CLI modes + `tests/performance/`, `tests/security/`, `tests/packaging/`.
    - Harden `scripts/package.sh` (`UV_PROJECT_ENVIRONMENT` support + automated license gate script `scripts/check-licenses.py`).
    - Write all 9 mandatory final reports (`EXECUTIVE_SUMMARY.md`, `IMPLEMENTATION_REPORT.md`, `SECURITY_REPORT.md`, `PERFORMANCE_REPORT.md`, `TEST_RESULTS.md`, `COMPATIBILITY_MATRIX.md`, `DEPENDENCY_LICENSE_REPORT.md`, `RELEASE_NOTES.md`, `USER_GUIDE.md`).
