# AUTONOMOUS EXECUTION BACKLOG — BABELPIPE REMEDIATION & EVOLUTION

- **Project Name:** BabelPipe — Universal Real-Time Speech Translation Platform
- **Current Phase:** `FASE 6 — EMPAQUETADO Y ENTREGA (P0/P1/P2 VERIFIED_MOCK)`
- **Last Audited:** 2026-12-08 (Full test/lint/mypy/license/packaging verification completed)
- **State Legend:** `[ ]` PENDING | `[~]` IN_PROGRESS | `[x]` VERIFIED_MOCK / VERIFIED_HARDWARE / VERIFIED_PRODUCTION | `[!]` BLOCKED

---

## BASELINE TASKS (RE-EVALUATED AGAINST EVIDENCE)
- [x] **TASK-001..003:** Tooling, PipeWire dry-run script, WAV fixture generator (`VERIFIED_MOCK`).
- [x] **TASK-004..007:** PipeWire graph mock, soxr resampler, ducking mixer, AEC/PTT (`VERIFIED_MOCK`).
- [x] **TASK-008..015:** Protocol, mock server, VAD/STT/Translator/TTS adapters, orchestrator (`VERIFIED_MOCK` — **not wired to `server/main.py`**).
- [x] **TASK-016..021:** WS client, Rx/Tx streams, video/call orchestrators, GTK4 overlay/panel (`VERIFIED_MOCK` — **`call_mode`/UI not wired to CLI; `ws_client` dedup workaround**).
- [x] **TASK-022..024:** `client/config.py`, `state.py`, `package.sh --check` (`VERIFIED_MOCK` — **config bypassed by `client/main.py` and `server/config.py`**).

---

## REMEDIATION & EVOLUTION BACKLOG

### P0 — MAKE IT WORK END-TO-END
- [x] **REMED-000:** Forensic Audit (`BASELINE_AUDIT.md`, `FINDINGS.md`, `REMEDIATION_PLAN.md`, ADRs 001–008, `SPEC.md`, `ARCHITECTURE.md`).
- [x] **REMED-001:** Fix clean-checkout WAV fixture generation in `tests/conftest.py` so `pytest tests/ -q` passes from a fresh clone without manual ordering. (`REQ-02`, `REQ-07`) — *Verified: `rm -f tests/fixtures/*.wav` + `pytest` auto-generated all 7 WAVs.*
- [x] **REMED-002:** Unify `client/config.py` and `server/config.py` with `CLI > env > config.toml > defaults`, canonical `BABELPIPE_SERVER_*` vars, and documented legacy alias migration (`BABELPIPE_HOST/PORT/TOKEN`). (`REQ-07`) — *Verified: `test_config_persistence.py`, `test_cli_modes.py`.*
- [x] **REMED-003:** Fix `WSClient` binary `(stream_id, sequence)` deduplication & `TtsChunkMessage` correlation cleanly; remove all `_handle_text`/`_seen_set` monkey-patches from `stream.py`, `main.py`, `call_mode.py`. (`REQ-03`) — *Verified: `test_client_rx.py` (7 passed).*
- [x] **REMED-004:** Implement `server/pipeline/factory.py`, `server/session.py` (`SessionManager`), and wire `server/main.py` (`websockets.asyncio.server`) to `PipelineOrchestrator` end-to-end (`WS -> AudioChunk -> VAD -> LanguageIntel -> STT -> Translator -> TTS -> WS`), handling `ConfigMessage`, `PttMessage`, `ResetMessage`, `ReconnectMessage`, `AudioConfigMessage`, `PingMessage`, and binary `STREAM_RX`/`STREAM_TX`. (`REQ-04`, `REQ-10`) — *Verified: `test_ws_server.py`, `test_ws_pipeline_e2e.py`.*
- [x] **REMED-005:** Upgrade `client/main.py` to support explicit modes (`setup`, `teardown`, `video`, `call`, `diagnostics`, `benchmark`) + legacy `--setup/--run/--teardown`, using `load_settings()`, `AppState`, `call_mode.py`, `SubtitleOverlay`, and `ControlPanel`. (`REQ-06`, `REQ-08`) — *Verified: `test_cli_modes.py`, live `diagnostics --json`, live `benchmark --clauses 10`.*
- [x] **REMED-006:** Add E2E integration tests proving real `WSClient -> server/main.py -> SessionManager -> PipelineOrchestrator -> WSClient` for video mode, bidirectional call mode, 2 simultaneous sessions, and reconnect mid-clause. (`REQ-04`, `REQ-05`, `REQ-06`) — *Verified: `tests/integration/test_ws_pipeline_e2e.py`.*

### P1 — MAKE IT ROBUST & SECURE
- [x] **REMED-007:** Security & Privacy hardening: default `Authorization: Bearer` header (disable query-token sending in `WSClient` by default), mandatory TLS (`wss://`) enforcement for non-local hosts + TLS cert/key support in `server/main.py`, session buffer clearing on close, zero conversational text/Bearer secrets in logs (including `websockets` child loggers). (`REQ-13`) — *Verified: `tests/security/test_security_hardening.py` (4 passed).*
- [x] **REMED-008:** Implement `AudioBackend` ABC, `PipeWireBackend` (device enum, default input/output, virtual nodes, capture/playback, volume, loopback, health check), and explicit unimplemented `WindowsAudioBackend` / `MacOSAudioBackend` stubs in `client/audio/backend.py`. (`REQ-09`) — *Verified: `tests/unit/test_audio_backend.py`.*
- [x] **REMED-009:** Implement `LanguageIntelEngine` (`server/pipeline/language_intel.py`) with normalization, per-profile glossaries, ASR error cleanup, untrusted-data isolation, plus Translation Engine timeout/cancellation/retry/circuit breaker. (`REQ-11`) — *Verified: `tests/unit/test_language_intel.py`, `tests/integration_mock/test_session_and_resilience.py`.*
- [x] **REMED-010:** Implement TTS clause cancellation and `VoiceDeliveryEngine` (`client/audio/voice_delivery.py`) with anti-overlap queue, ducking sync, volume, clipping protection, and device recovery; keep `pywhispercpp` as documented manual install option for offline `uv.lock` consistency. (`REQ-12`) — *Verified: `tests/unit/test_voice_delivery.py`, `tests/integration_mock/test_session_and_resilience.py`.*

### P2 — MAKE IT PROFESSIONAL
- [x] **REMED-011:** Enhance `ControlPanel` and `SubtitleOverlay` with full operational telemetry (server, PipeWire, devices, languages, mode, models, latency, CPU/RAM/GPU, connection quality, AEC, PTT, privacy indicator) and overlay settings (opacity, position, font size, compact mode). (`REQ-14`) — *Verified: `tests/unit/test_control_panel.py`, `tests/unit/test_overlay.py`.*
- [x] **REMED-012:** Implement `diagnostics` and `benchmark` CLI modes, `tests/performance/`, `tests/security/`, `tests/integration_mock/`, `tests/integration_hardware/`, `tests/packaging/`, `.github/workflows/ci.yml`, `scripts/check-licenses.py`, and harden `scripts/package.sh`. (`REQ-08`, `REQ-14`) — *Verified: `pytest` (`394 passed, 2 skipped`), `check-licenses.py`, `package.sh --check`.*
- [x] **REMED-013:** Run full verification gates (`pytest`, `ruff`, `mypy`, secret scan, license gate, `package.sh --check`) and author all 9 mandatory final reports (`EXECUTIVE_SUMMARY.md`, `IMPLEMENTATION_REPORT.md`, `SECURITY_REPORT.md`, `PERFORMANCE_REPORT.md`, `TEST_RESULTS.md`, `COMPATIBILITY_MATRIX.md`, `DEPENDENCY_LICENSE_REPORT.md`, `RELEASE_NOTES.md`, `USER_GUIDE.md`).
