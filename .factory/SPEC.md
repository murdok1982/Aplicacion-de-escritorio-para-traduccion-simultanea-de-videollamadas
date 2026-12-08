# PROJECT SPECIFICATION (SINGLE SOURCE OF TRUTH)

- **Project Name:** BabelPipe — Universal Real-Time Speech Translation Platform
- **Status:** `REMEDIATED_MOCK_VERIFIED (Hardware & real-model inference pending target host validation)`
- **Target Stack:** Python 3.12 (`uv`) + PipeWire/WirePlumber + WebSocket (`Authorization: Bearer` + TLS) + Silero VAD + faster-whisper/CTranslate2 + Opus-MT/LLM + Kokoro/Qwen3-TTS + GTK4
- **Last Updated By:** `@orchestrator` (2026-12-08)

---

## 1. SCOPE & BOUNDARIES

### 1.1 In-Scope
1. **Linux PipeWire Audio Routing (`AudioBackend` + `PipeWireBackend`):** Idempotent creation/cleanup of `Translator_Rx_Sink` and `Translator_Tx_Mic`, device enumeration, loopback, health checks, signal cleanup (`SIGINT`/`SIGTERM`).
2. **Canonical DSP & Intelligence:** 48 kHz ↔ 16 kHz `soxr` resampling (`pcm_s16le`, 16 kHz, mono, 20 ms = 320 samples = 640 bytes), `DuckingMixer` (10–15%, default 12%), WebRTC AEC (`libpipewire-module-echo-cancel`), Push-to-Talk, `VoiceDeliveryEngine` (anti-overlap, cancellation, clipping protection).
3. **Production Streaming Gateway & Session Orchestrator:** Real `server/main.py` wired to `SessionManager` and `PipelineOrchestrator` (`VAD -> STT -> LanguageIntel -> Translator -> TTS -> WS`), strict Pydantic v2 validation, Bearer auth, mandatory TLS for remote hosts, bounded queues, sequence dedup per stream, reconnection.
4. **CLI & Desktop UX:** Explicit modes `setup`, `teardown`, `video`, `call`, `diagnostics`, `benchmark` in `babelpipe-client`; unified configuration (`CLI > env > config.toml > defaults`); GTK4 `ControlPanel` & `SubtitleOverlay` with privacy indicator.
5. **Security, Privacy, Licenses, CI & Packaging:** Zero persistence of audio/transcripts, SSRF guard, automated license gate, secret scan, CI workflows, AppImage/Flatpak checks.

### 1.2 Out-of-Scope
- Mobile iOS/Android or web-app versions.
- Proprietary VoIP API integrations (works strictly at the audio graph layer).
- Excluded non-commercial/GPL models in core (`NLLB-200`, `XTTS v2`, `F5-TTS`, `Piper`, `espeak-ng`/`phonemizer`).
- Claiming Windows/macOS support prior to native implementation and validation.

---

## 2. VERIFICATION STATES
- `PENDING` | `IN_PROGRESS` | `IMPLEMENTED` | `VERIFIED_MOCK` | `VERIFIED_HARDWARE` | `VERIFIED_PRODUCTION` | `BLOCKED`

---

## 3. FUNCTIONAL & NON-FUNCTIONAL REQUIREMENTS

| ID | Description | Priority | Deps | Acceptance Criteria | Verification Tests | State |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **REQ-01** | Idempotent PipeWire nodes (`Translator_Rx_Sink`, `Translator_Tx_Mic`) & cleanup on `SIGINT/SIGTERM` | P0 | — | AC-01, AC-02: exact nodes created without duplicates, zero orphans on teardown/signal | `tests/integration/test_pipewire_graph.py` | `VERIFIED_MOCK` |
| **REQ-02** | Explicit 48 kHz ↔ 16 kHz canonical `pcm_s16le` 20 ms (320 samples / 640 B) conversion | P0 | — | AC-03: 1 kHz roundtrip SNR > 40 dB, freq dev < 1%, exact 320 samples | `tests/unit/test_resampler.py` | `VERIFIED_MOCK` |
| **REQ-03** | Binary/JSON WS protocol, `(stream_id, sequence)` dedup, reconnect resume without monkey-patching | P0 | REQ-02 | AC-04, AC-05: byte-identical roundtrip, `SCHEMA` error without close, <=1 chunk loss on reconnect | `tests/unit/test_protocol.py`, `tests/integration/test_client_rx.py` | `VERIFIED_MOCK` |
| **REQ-04** | Modular AI pipeline (`VAD`, `STT`, `LanguageIntel`, `Translator`, `TTS`) wired end-to-end in `server/main.py` | P0 | REQ-03 | AC-06, AC-07: real WS -> `SessionManager` -> `PipelineOrchestrator` -> WS events + audio, < 1500 ms mock | `tests/unit/test_vad.py`, `tests/integration/test_pipeline_latency.py`, `tests/integration/test_ws_pipeline_e2e.py` | `VERIFIED_MOCK` |
| **REQ-05** | Video mode (`video`): RX dubbing + ducking (10–15%) + subtitles + zero false trigger on non-voice | P0 | REQ-04 | AC-08, AC-09: dubbing in < 1500 ms, original ducked to 12% and restored, 0 triggers on noise | `tests/e2e/test_video_mode.py`, `tests/integration/test_ws_pipeline_e2e.py` | `VERIFIED_MOCK` |
| **REQ-06** | Bidirectional call mode (`call`): concurrent RX+TX, AEC >= 20 dB, PTT gating, CLI entry point | P0 | REQ-04 | AC-10, AC-11: launched from `client.main`, RX & TX simultaneous, echo attenuation >= 20 dB, PTT idle = silence | `tests/e2e/test_call_mode.py`, `tests/e2e/test_bidirectional.py`, `tests/unit/test_ptt.py`, `tests/integration/test_ws_pipeline_e2e.py`, `tests/unit/test_cli_modes.py` | `VERIFIED_MOCK` |
| **REQ-07** | Unified configuration (`CLI > env > config.toml > defaults`) across client & server + legacy aliases | P0 | — | AC-12: canonical `BABELPIPE_SERVER_*` / `BABELPIPE_AUDIO_*` / `BABELPIPE_PIPELINE_*` / `BABELPIPE_MODEL_*`, zero secrets leaked | `tests/unit/test_config_persistence.py`, `tests/unit/test_cli_modes.py` | `VERIFIED_MOCK` |
| **REQ-08** | Explicit CLI modes: `setup`, `teardown`, `video`, `call`, `diagnostics`, `benchmark` | P0 | REQ-06, REQ-07 | All 6 modes selectable & executable from `babelpipe-client` | `tests/unit/test_cli_modes.py`, `tests/packaging/test_packaging.py` | `VERIFIED_MOCK` |
| **REQ-09** | `AudioBackend` abstraction + `PipeWireBackend` + explicit unimplemented WASAPI/CoreAudio stubs | P1 | REQ-01 | All 12 `AudioBackend` methods implemented on `PipeWireBackend`; Windows/macOS raise `NotImplementedError` | `tests/unit/test_audio_backend.py` | `VERIFIED_MOCK` |
| **REQ-10** | `SessionManager` isolation, concurrent multi-session & RX/TX separation, buffer clearing on close | P1 | REQ-04 | 2 simultaneous sessions share zero PCM/transcripts; teardown cancels all tasks & clears buffers | `tests/integration_mock/test_session_and_resilience.py`, `tests/integration/test_ws_pipeline_e2e.py` | `VERIFIED_MOCK` |
| **REQ-11** | Language Intelligence (`LanguageIntel`) & Translation Engine resilience (timeout, cancel, circuit breaker) | P1 | REQ-04 | Glossary substitution, normalization, untrusted text isolation, circuit breaker opens on repeated provider errors | `tests/unit/test_language_intel.py`, `tests/integration_mock/test_session_and_resilience.py` | `VERIFIED_MOCK` |
| **REQ-12** | Neural TTS cancellation + `VoiceDeliveryEngine` anti-overlap, clipping protection & device recovery | P1 | REQ-04 | Newer clause/interrupt cancels active TTS; sequential non-overlapping playback; peak <= 1.0 | `tests/unit/test_voice_delivery.py`, `tests/integration_mock/test_session_and_resilience.py` | `VERIFIED_MOCK` |
| **REQ-13** | Security & Privacy by Design: Bearer auth (no query token default), mandatory remote TLS, privacy indicator | P1 | REQ-03, REQ-07 | Auth Bearer verified, remote non-TLS rejected, zero conversational text in logs, privacy indicator exposed | `tests/security/test_security_hardening.py` | `VERIFIED_MOCK` |
| **REQ-14** | Desktop UI (`ControlPanel` + `SubtitleOverlay`), CI/CD, license gate, benchmarks & packaging | P2 | REQ-08, REQ-13 | Telemetry fields, overlay controls, CI workflow, license check, P50/P90/P95/P99 benchmark report | `tests/unit/test_control_panel.py`, `tests/unit/test_overlay.py`, `tests/performance/test_benchmarks.py`, `tests/packaging/test_packaging.py` | `VERIFIED_MOCK` |

---

## 4. UI/UX & AESTHETIC CONTRACT
- Dark studio HUD (`#0B0F14` canvas, `#151B23` surface, `#22D3EE` cyan accent, `#34D399`/`#FBBF24`/`#F87171` semantic states, `Inter` & `JetBrains Mono`).
- `ControlPanel`: server status, PipeWire status, input/output devices, source/target languages, video/call mode, STT/MT/TTS models, latency, CPU/RAM/GPU, connection quality, AEC state, PTT state, privacy indicator.
- `SubtitleOverlay`: original & translated subtitles, language badge, latency badge, configurable opacity, position, font size, compact mode, plain-text only (`set_label()`, zero `set_markup`).

---

## 5. LICENSE MATRIX (STRICT)
- Allowed: Silero VAD (MIT), faster-whisper/CTranslate2 (MIT), whisper.cpp (MIT), Kokoro-82M (Apache-2.0), Qwen3-TTS (Apache-2.0), Misaki G2P (MIT), Opus-MT (CC-BY-4.0 with `NOTICE`), llama.cpp/Ollama/vLLM (MIT/Apache-2.0).
- Prohibited (`LICENSE_VIOLATION`): NLLB-200 (CC-BY-NC-4.0), XTTS v2 (CPML), F5-TTS (CC-BY-NC), Piper (GPL-3.0), espeak-ng/phonemizer (GPL-3.0).

---

## 6. LATENCY BUDGET
Capture+Resample `<= 20 ms` | VAD `<= 300 ms` | STT `<= 400 ms` | MT `<= 350 ms` | TTS `<= 250 ms` | Network `<= 30 ms` | Render/Ducking `<= 50 ms` | Total `< 1500 ms`.
