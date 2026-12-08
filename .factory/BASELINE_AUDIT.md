# BASELINE AUDIT — BABELPIPE

- **Audit Date:** 2026-12-08
- **Auditor:** `@repository-auditor` + `@architect` (Autonomous SDD Software Factory)
- **Repository Commit:** `5d646c7` (`feat: BabelPipe — traducción simultánea bidireccional sobre PipeWire`)
- **Methodology:** Direct source inspection + deterministic execution in isolated `uv` environment (`/tmp/babelpipe-venv`, Python 3.12.16)

---

## 1. EXECUTIVE SUMMARY OF REALITY VS. DOCUMENTATION

The repository contains well-crafted individual building blocks (`shared/protocol.py`, `shared/models.py`, `client/audio/*`, `client/net/*`, `server/pipeline/*`, `client/overlay/*`, `client/ui/*`), **but it is NOT an integrated, working end-to-end product**. Critical runtime bridges are missing or disconnected, configuration contracts diverge across client/server/docs, and `.factory/` contracts contain severe contradictions.

Specifically:
1. **`server/main.py` does NOT run the AI/audio pipeline.** Binary WebSocket frames are decoded, sequence-checked, counted (`session.frames_received += 1`), and discarded. `PipelineOrchestrator`, `VAD`, `STT`, `Translator`, and `TTS` are never imported or invoked by `server/main.py`.
2. **All E2E and Rx/Tx tests run only against `MockInferenceServer`** (`server/pipeline/mock.py`), never against the production server (`server/main.py`).
3. **Configuration is fragmented across 3 incompatible implementations** (`client/config.py`, `client/main.py::_settings_from_env()`, and `server/config.py`). `client/main.py` ignores `client/config.py` completely and reads different environment variable names (`BABELPIPE_HOST` instead of `BABELPIPE_SERVER_HOST`, etc.), defaulting all pipeline adapters to `mock-*`.
4. **Production CLI (`client/main.py`) lacks `call`, `video`, `diagnostics`, and `benchmark` modes**, never imports `client/call_mode.py`, and never wires `SubtitleOverlay` or `ControlPanel`.
5. **Clean-checkout test execution fails on first run** (`24 failed, 340 passed`) because `tests/fixtures/*.wav` are excluded by `.gitignore` and only generated inside `tests/unit/test_fixtures.py` and `tests/integration/test_pipeline_latency.py` (which run alphabetically *after* `tests/e2e/` and `tests/integration/test_ducking.py`).
6. **SDD documentation is inconsistent**: `.factory/TASKS.md` claims `24/24 (100%) COMPLETED`, `.factory/HANDOFF.md` reports `16/24 (67%)`, and `.factory/SPEC.md` remains `DRAFT` with `0/13` acceptance criteria checked.

---

## 2. REAL IMPLEMENTATIONS VS. MOCKS / STUBS INVENTORY

| Module | Real Implementation | Mock / Deterministic / Stub | Reality Assessment |
| :--- | :--- | :--- | :--- |
| `shared/constants.py` | Canonical 16 kHz / 20 ms / `!2sBBHIIH` constants | None | **Real & solid** |
| `shared/protocol.py` | `encode_frame`, `decode_frame`, `AudioFrame`, `iter_pcm_chunks` | None | **Real & solid** |
| `shared/models.py` | Strict Pydantic v2 discriminated union (`ControlMessage`) | None | **Real & solid** |
| `server/main.py` | WS auth, `/healthz`, rate limit, frame decode | **No pipeline!** Counts frames only (`frames_received += 1`) | **P0 DISCONNECTED** |
| `server/config.py` | `ServerSettings.from_env()` | Reads `BABELPIPE_HOST/PORT/TOKEN`, ignores `BABELPIPE_SERVER_*` & `config.toml` | **P0 DIVERGENT** |
| `server/pipeline/orchestrator.py` | `PipelineOrchestrator` + `NonBlockingQueue` | Tested only with deterministic adapters; unused by `server/main.py` | **Real, orphaned from server** |
| `server/pipeline/vad.py` | `SileroVAD` (lazy import) | `EnergyVAD` (reference/test fallback) | **Real code; Silero not installed in base env** |
| `server/pipeline/stt.py` | `FasterWhisperSTT`, `WhisperCppSTT` (lazy imports) | `DeterministicSTT` (hash+RMS phrase picker) | **Real code; inference extras not installed** |
| `server/pipeline/translator.py` | `OpusMTTranslator`, `LLMTranslator` (with SSRF guard) | `DeterministicTranslator` | **Real code; inference extras not installed** |
| `server/pipeline/tts.py` | `KokoroTTS` (Misaki G2P), `Qwen3TTS` (lazy imports) | `DeterministicTTS` | **Real code; `qwen-tts` not in `pyproject.toml` extras** |
| `server/pipeline/mock.py` | — | `MockInferenceServer`, `MockVAD/STT/Translator/TTS` | **Test-only mock server** |
| `client/main.py` | `VideoModeOrchestrator`, `PipeWireRxMonitor`, CLI `--setup/--run/--teardown` | Ignores `client/config.py`; defaults to `mock-*`; no `call_mode` / UI | **P0 DISCONNECTED** |
| `client/call_mode.py` | `run_call_mode` (Rx+Tx+AEC fanout) | Uses `suppress_echo` in `TxStream` alongside `EchoCancelManager` | **Orphaned from CLI** |
| `client/config.py` | `ClientSettings`, `load_settings()` | None | **Real, unused by `client/main.py`** |
| `client/state.py` | `AppState` atomic persistence (`0o600`/`0o700`) | None | **Real, unused by `client/main.py`** |
| `client/audio/pipewire_graph.py` | `PipeWireGraph` (`pw-dump`, `pactl`) | `CommandRunner` injectable | **Real; requires `pactl` (absent on host)** |
| `client/audio/transport.py` | `PipeWireAudioTransport` (`pw-record`/`pw-play`) | `MockAudioTransport` (fixture playback) | **Real; lacks `AudioBackend` full contract** |
| `client/audio/resampler.py` | `soxr` 48↔16 kHz + `StreamingResampler` | None | **Real & solid** |
| `client/audio/ducking.py` | `DuckingMixer` with linear ramp & peak limiting | None | **Real & solid** |
| `client/audio/echo_cancel.py` | `EchoCancelManager` (`libpipewire-module-echo-cancel`) | `suppress_echo()` deterministic subtractor | **Real manager; deterministic model for mock** |
| `client/audio/ptt.py` | `PushToTalk`, `CallbackHotkeyBinder` | None | **Real & solid** |
| `client/net/ws_client.py` | Async WS client, reconnect, replay | `_seen_set` bug forces monkey-patching `_handle_text` in callers | **P0 WORKAROUND BUG** |
| `client/net/stream.py` | `RxStream`, `TxStream` | Monkey-patches `ws_client._handle_text` in `TxStream` | **P0 WORKAROUND BUG** |
| `client/overlay/subtitle_window.py` | `SubtitleOverlay` (GTK4 lazy + headless log) | `_HeadlessBackend` | **Real GTK code; orphaned from `client/main.py`** |
| `client/ui/control_panel.py` | `ControlPanel` (GTK4 lazy + headless log) | `_HeadlessBackend` | **Real GTK code; orphaned from `client/main.py`** |

---

## 3. PRODUCTION ENTRY POINTS & ENVIRONMENT VERIFICATION

Declared in `pyproject.toml`:
- `babelpipe-client = "client.main:main"`
- `babelpipe-server = "server.main:main"`

Observed environment facts (2026-12-08):
- Workspace filesystem is `exfat` (`/dev/sda1`): creating `.venv` inside the workspace fails (`Operation not permitted` on Python symlink). Running with `UV_PROJECT_ENVIRONMENT=/tmp/babelpipe-venv` succeeds cleanly.
- Host OS has `pw-cli`, `pw-dump`, `pipewire`, `wireplumber`, Python 3.12, `uv`.
- Host OS does **NOT** have `pactl` (`pactl: orden no encontrada`), does **NOT** have a running PipeWire user session daemon in this container/shell (`pw-cli info 0` -> `"failed to connect: El 'host' no está operativo"`), and does **NOT** have GTK4 typelib (`Namespace Gtk not available for version 4.0`).
- Optional `inference` extra (`silero-vad`, `faster-whisper`, `ctranslate2`, `openai`, `kokoro`, `misaki`) is not installed in the offline sandbox.

---

## 4. COMMAND & TOOL EXECUTION EVIDENCE

| Command | First Clean Run | After Fixture Gen | Notes |
| :--- | :--- | :--- | :--- |
| `pytest tests/ -q` | **FAIL** (`24 failed, 340 passed`, exit 1) | **PASS** (`364 passed in 13.04s`, exit 0) | Clean checkout fails without pre-generated `tests/fixtures/*.wav` |
| `ruff check .` | **PASS** (`All checks passed!`, exit 0) | **PASS** (exit 0) | Clean |
| `mypy client server shared` | **PASS** (`35 source files`, exit 0) | **PASS** (exit 0) | Clean |
| `pip-audit` | **FAIL** (exit 1, network DNS error) | **FAIL** (exit 1, offline sandbox) | Sandbox blocks network to `pypi.org` |
| `bash scripts/check-pipewire.sh --dry-run` | **PASS** (exit 0) | — | Dry-run fixture works |
| `bash scripts/package.sh --check` | **PASS** (exit 0) | — | Lockfile & README section check passes |

---

## 5. CI/CD WORKFLOWS AUDIT

- `.github/workflows/` does **not exist** (0 workflows). No automated CI checks run on push or PR.

---

## 6. SDD ACCEPTANCE CRITERIA REALITY CHECK (`SPEC.md` vs. Tests)

| AC | Claimed Status in `TASKS.md` | Verified Reality |
| :--- | :--- | :--- |
| AC-01 / AC-02 | `TASK-004 [x]` | Tested ONLY with `--mock` (`FakeRunner`); real PipeWire not verified (`pactl` absent on host). |
| AC-03 | `TASK-005 [x]` | Verified by `tests/unit/test_resampler.py` (real `soxr` DSP). |
| AC-04 | `TASK-008/009 [x]` | Verified against `server/main.py` for frame decode/control validation only (not pipeline). |
| AC-05 | `TASK-010/016 [x]` | Verified against `MockInferenceServer` and `_DropServer`, NOT `server/main.py`. |
| AC-06 | `TASK-011 [x]` | Verified with `EnergyVAD`; `SileroVAD` tested via fake module injection only. |
| AC-07 | `TASK-015 [x]` | Verified with `Deterministic*` adapters; `server/main.py` does NOT wire `PipelineOrchestrator`. |
| AC-08 / AC-09 | `TASK-017 [x]` | Verified against `MockInferenceServer` + `VideoMockTransport`, NOT `server/main.py` or real PipeWire. |
| AC-10 / AC-11 | `TASK-019/020 [x]` | Verified against `MockInferenceServer` + `MockAudioTransport`; `call_mode` not in CLI; AEC tested with `suppress_echo`, not WebRTC hardware. |
| AC-12 | `TASK-022 [x]` | `client/config.py` passes unit tests, **but `client/main.py` and `server/config.py` do not use it!** |
| AC-13 | `TASK-023 [x]` | `package.sh --check` passes; `--appimage` / `--flatpak` builds not executed (tools absent, `.venv` path assumption fragile). |
