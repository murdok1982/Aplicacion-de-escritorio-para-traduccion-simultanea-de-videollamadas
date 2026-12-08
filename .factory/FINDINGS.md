# FINDINGS REGISTER — BABELPIPE

Classified by severity:
- **P0**: Blocker — prevents core functionality, breaks contract, or causes false verification.
- **P1**: High Priority — security, privacy, robustness, architectural integrity, hardware/backend readiness.
- **P2**: Functional Enhancement — UX, packaging, CI/CD, diagnostics, benchmarks, test organization.
- **P3**: Future Optimization — adaptive inference, GPU tuning, multi-platform native backends.

---

## P0 — BLOCKERS

### FINDING-P0-001: WebSocket Server Disconnected from `PipelineOrchestrator`
- **Location:** `server/main.py` (`_handle_binary`, `_handle_text`, `_register_session`, `connection_handler`)
- **Evidence:** `_handle_binary` decodes `AudioFrame`, checks `sequence`, increments `session.frames_received += 1`, and returns without invoking `PipelineOrchestrator`, `VAD`, `STT`, `Translator`, or `TTS`. `_register_session` sets `health.set_models([])` and returns `ReadyMessage(models=[])`. `PttMessage`, `ReconnectMessage`, and `AudioConfigMessage` are rejected with `SCHEMA`.
- **Impact:** Running `babelpipe-server` in production produces zero transcriptions, zero translations, zero subtitles, and zero TTS audio.

### FINDING-P0-002: Configuration Fragmentation Across Client, Server, and Docs
- **Location:** `client/config.py`, `client/main.py::_settings_from_env()`, `server/config.py`, `.env.example`, `config.toml.example`
- **Evidence:**
  - `.env.example` & `client/config.py` use `BABELPIPE_SERVER_HOST`, `BABELPIPE_SERVER_PORT`, `BABELPIPE_SERVER_TOKEN`, `BABELPIPE_AUDIO_*`, `BABELPIPE_PIPELINE_*`, `BABELPIPE_MODEL_*`.
  - `server/config.py` reads `BABELPIPE_HOST`, `BABELPIPE_PORT`, `BABELPIPE_TOKEN` and does not read `config.toml` or pipeline/model settings.
  - `client/main.py::_settings_from_env()` ignores `client/config.py` and reads `BABELPIPE_HOST`, `BABELPIPE_PORT`, `BABELPIPE_TOKEN`, `BABELPIPE_DUCK_LEVEL`, `BABELPIPE_RX_SINK`, `BABELPIPE_SOURCE_LANG`, `BABELPIPE_TARGET_LANG`, `BABELPIPE_VAD`, `BABELPIPE_STT`, `BABELPIPE_TRANSLATOR`, `BABELPIPE_TTS` (defaulting to `mock-*`).
- **Impact:** Users following `README.md` / `.env.example` / `config.toml` cannot configure `babelpipe-server` or `babelpipe-client`; precedence `CLI > env > config.toml > defaults` is violated.

### FINDING-P0-003: `call_mode.py`, UI Overlay, Control Panel, and Modes Missing from Production CLI
- **Location:** `client/main.py`, `client/call_mode.py`, `client/overlay/subtitle_window.py`, `client/ui/control_panel.py`
- **Evidence:** `client/main.py` only accepts `--setup`, `--run`, `--teardown`. `call_mode.py`, `SubtitleOverlay`, `ControlPanel`, `client/config.py`, and `client/state.py` are completely unreferenced by `client/main.py`. Required modes (`setup`, `teardown`, `video`, `call`, `diagnostics`, `benchmark`) do not exist.
- **Impact:** Bidirectional call mode, desktop UI, diagnostics, and benchmarks cannot be launched from `babelpipe-client`.

### FINDING-P0-004: Shared Sequence Deduplication Bug & Private Attribute Monkey-Patching
- **Location:** `client/net/ws_client.py` (`_seen_set`, `_handle_audio`, `_handle_text`), `client/net/stream.py` (`TxStream.run`), `client/main.py` (`VideoModeOrchestrator.run`), `client/call_mode.py` (`_CallController._install_tts_dedup`)
- **Evidence:** `WSClient._seen_set` is a single flat `set[int]` shared across `TtsChunkMessage.seq` (JSON) and `AudioFrame.sequence` (binary), and not keyed by `stream_id`. Receiving `TtsChunkMessage(seq=N)` causes the subsequent binary TTS `AudioFrame(sequence=N)` to be silently dropped as duplicate unless callers monkey-patch `ws_client._handle_text` and mutate `ws_client._seen_set`.
- **Impact:** Fragile monkey-patching across 3 modules, risk of dropped TTS audio frames or cross-stream sequence collisions (`STREAM_RX` vs `STREAM_TX`).

### FINDING-P0-005: Clean-Checkout Test Suite Failure & SDD Contradictions
- **Location:** `tests/conftest.py`, `tests/unit/test_fixtures.py`, `.factory/TASKS.md`, `.factory/HANDOFF.md`, `.factory/SPEC.md`, `.factory/SECURITY_AUDIT.md`
- **Evidence:** Running `pytest tests/ -q` on a fresh checkout fails 24 tests because WAV fixtures are not generated in `tests/conftest.py`. `.factory/TASKS.md` reports `24/24 COMPLETED`, `HANDOFF.md` reports `16/24`, `SPEC.md` is `DRAFT` with `0/13` checked, and `SECURITY_AUDIT.md` reports `APPROVED` despite disconnected server pipeline and query-string tokens.
- **Impact:** Unreliable CI/QA baseline and misleading project status.

---

## P1 — HIGH PRIORITY

### FINDING-P1-001: WebSocket Token in Query String & Missing TLS Enforcement
- **Location:** `client/net/ws_client.py::_build_uri`, `server/main.py::_authorized`, `server/config.py`, `client/config.py`
- **Evidence:** `WSClient` appends `?token=...` to the WS URL by default; `server/main.py` lacks TLS (`ssl_certfile`/`ssl_keyfile`) configuration; `client/config.py` does not enforce TLS (`wss://`) when `server.host` is non-local.
- **Impact:** Tokens in query strings risk leakage in proxy/server access logs and intermediate tooling; remote LAN traffic lacks mandatory TLS enforcement.

### FINDING-P1-002: Missing `SessionManager` & Multi-Session / Reconnect Pipeline Isolation
- **Location:** `server/main.py`, `server/pipeline/orchestrator.py`
- **Evidence:** `server/main.py` stores minimal `SessionState` per socket without a dedicated `SessionManager` managing isolated pipeline instances, bounded per-session queues, RX/TX separation, reconnect state preservation, or full buffer zeroing/cleanup on close.

### FINDING-P1-003: Missing `AudioBackend` Abstraction & Multi-Platform Interfaces
- **Location:** `client/audio/transport.py`, `client/audio/pipewire_graph.py`
- **Evidence:** `AudioTransport` lacks `enumerate_devices()`, `get_default_input()`, `get_default_output()`, `create_virtual_input()`, `create_virtual_output()`, `capture()`, `playback()`, `set_volume()`, `configure_loopback()`, `health_check()`. No `PipeWireBackend`, `WindowsAudioBackend`, or `MacOSAudioBackend` interfaces exist. Additionally, `PipeWireGraph` requires `pactl` without diagnosing missing `pactl` vs `pw-cli` gracefully.

### FINDING-P1-004: Missing Language Intelligence Engine & Prompt-Injection Boundary Layer
- **Location:** `server/pipeline/translator.py`, missing `server/pipeline/language_intel.py`
- **Evidence:** No standalone Language Intelligence module for language normalization, per-profile glossaries, technical terms/acronyms/numbers/dates/currencies/units, ASR post-correction, or unified untrusted-text sanitization before MT/LLM.

### FINDING-P1-005: Missing Voice Delivery Engine & TTS Clause Cancellation Policy
- **Location:** `client/main.py`, `client/call_mode.py`, `server/pipeline/tts.py`
- **Evidence:** TTS lacks a clause-cancellation mechanism when newer translations arrive or the user interrupts, and client lacks a unified `VoiceDeliveryEngine` managing TTS queue, anti-overlap policy, ducking sync, clipping protection, volume control, and device recovery.

### FINDING-P1-006: Deprecated `websockets.legacy.server` Usage & Missing `pywhispercpp` Extra
- **Location:** `server/main.py`, `server/pipeline/mock.py`, `pyproject.toml`
- **Evidence:** `websockets>=13` deprecates `websockets.legacy.server`; `pyproject.toml` omits a `whispercpp` optional extra for `pywhispercpp` despite `WhisperCppSTT` existing in `server/pipeline/stt.py`.

### FINDING-P1-007: Missing Privacy Policy, Privacy Indicator, and Buffer Clearing
- **Location:** `.factory/PRIVACY_POLICY.md`, `client/ui/`, `client/overlay/`, `server/session.py`
- **Evidence:** Zero-persistence is stated in docs, but there is no formal `PRIVACY_POLICY.md`, no visible capture/remote-transmission privacy indicator in UI/overlay, and no explicit buffer clearing on session teardown.

---

## P2 — FUNCTIONAL ENHANCEMENTS

### FINDING-P2-001: Zero GitHub Actions CI/CD Workflows
- **Location:** `.github/workflows/` (missing)
- **Impact:** No automated enforcement of `ruff`, `mypy`, `pytest`, `pip-audit`, secret scan, license gate, or packaging verification.

### FINDING-P2-002: Missing Benchmarks, Performance Harness, and Real Metrics Matrix
- **Location:** `tests/performance/` (missing), CLI `benchmark` mode (missing)
- **Impact:** No automated P50/P90/P95/P99 latency, jitter, overrun, or memory-growth benchmark runner.

### FINDING-P2-003: Desktop Panel & Overlay Missing Operational Telemetry Controls
- **Location:** `client/ui/control_panel.py`, `client/overlay/subtitle_window.py`
- **Evidence:** Panel lacks server/PipeWire/model/mode/CPU/RAM/GPU/latency/connection/AEC/PTT/privacy indicators; Overlay lacks configurable opacity, position, font size, compact mode, language & latency badges.

### FINDING-P2-004: Packaging Script `.venv` Assumption & Client/Server Separation
- **Location:** `scripts/package.sh`
- **Evidence:** `write_appdir_files` hardcodes `cp -a -- "${PROJECT_ROOT}/.venv"`; fails when `UV_PROJECT_ENVIRONMENT` is set externally (e.g., on exFAT filesystems). Also client/inference extras and license gate script should be cleanly separated and automated.

### FINDING-P2-005: Missing SDD Permanent Contracts & Final Operational Documentation
- **Location:** `.factory/` (`AGENTS.md`, `ADR/`, `TEST_STRATEGY.md`, `PERFORMANCE_BENCHMARKS.md`, `PRIVACY_POLICY.md`, `ITERATION_LOG.md`) and root final reports.
