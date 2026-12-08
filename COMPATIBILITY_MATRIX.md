# COMPATIBILITY MATRIX — BABELPIPE

**Report Date:** 2026-12-08  
**Policy (`ADR-006`):** Platforms and optional backends are marked supported **only** when native implementation, packaging, and executable tests exist and pass. Unimplemented platforms raise `NotImplementedError` explicitly.

---

## 1. Operating Systems & Audio Backends (`client/audio/backend.py`)

| Platform / Audio System | Implementation Class | Contract Status | Validation State |
| :--- | :--- | :--- | :--- |
| **Linux (PipeWire + WirePlumber)** | `PipeWireBackend` | Implemented (all 12 `AudioBackend` operations) | `VERIFIED_MOCK` (graph/subprocess/unit/integration tests pass; live host daemon `PENDING_HARDWARE` because `pactl` & PipeWire user daemon inactive on build host) |
| **Windows (WASAPI)** | `WindowsAudioBackend` | Explicit stub (`NotImplementedError`) | `NOT_SUPPORTED` (planned Phase 2 roadmap in `ADR-006`) |
| **macOS (CoreAudio)** | `MacOSAudioBackend` | Explicit stub (`NotImplementedError`) | `NOT_SUPPORTED` (planned Phase 2 roadmap in `ADR-006`) |

---

## 2. Python Runtime & Package Environment

| Component | Supported Constraint | Tested Here | Notes |
| :--- | :--- | :--- | :--- |
| **Python** | `>=3.12,<3.14` | `3.12.16` (Linux x86_64) | Verified in `/tmp/babelpipe-venv` |
| **Package Manager** | `uv` (`uv.lock` frozen) | `uv` frozen sync | On `exfat` filesystems where symlinks fail, use `UV_PROJECT_ENVIRONMENT=/tmp/babelpipe-venv` |
| **Desktop UI (GTK4)** | `PyGObject>=3.50,<4` + system `Gtk 4.0` GI | Mocked UI widget tests pass; host GI typelib `false` | Verified headless widget logic; live desktop rendering `PENDING_HARDWARE` |

---

## 3. Speech / Translation / TTS Adapters (`server/pipeline/factory.py`)

| Stage | Adapter Identifier | Category | Validation State | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **VAD** | `energy`, `mock-vad` | Deterministic / Test | `VERIFIED_MOCK` | Synthetic WAV & E2E tests |
| **VAD** | `silero-vad` | Neural (MIT) | `PENDING_HARDWARE` | Explicit `MODEL_MISSING` if `silero-vad` / model absent |
| **STT** | `deterministic`, `mock-stt` | Deterministic / Test | `VERIFIED_MOCK` | Deterministic fixtures |
| **STT** | `faster-whisper` | Neural (`ctranslate2`, MIT) | `PENDING_HARDWARE` | Explicit `MODEL_MISSING` without deps/model |
| **STT** | `whispercpp` (`WhisperCppSTT`) | Neural (`pywhispercpp`, MIT) | `PENDING_HARDWARE` | Manual install (`uv pip install pywhispercpp`) + explicit model path |
| **MT** | `deterministic`, `mock-translator` | Deterministic / Test | `VERIFIED_MOCK` | `ResilientTranslator` timeout & circuit breaker verified |
| **MT** | `opus-mt` | Neural (`ctranslate2` + Opus-MT, CC-BY-4.0) | `PENDING_HARDWARE` | Requires local CTranslate2-converted Opus-MT directory |
| **MT** | `llm` | OpenAI-compatible HTTP API | `VERIFIED_MOCK` (SSRF guard) / `PENDING_HARDWARE` (live LLM) | Strict SSRF allowlist (`_validate_base_url`) |
| **TTS** | `deterministic`, `mock-tts` | Deterministic / Test | `VERIFIED_MOCK` | Verified in `test_ws_pipeline_e2e.py` |
| **TTS** | `kokoro`, `qwen3-tts` | Neural (Apache-2.0) | `PENDING_HARDWARE` | `Misaki` pure G2P (MIT); `espeak`/`phonemizer` excluded |

---

## 4. Network & Protocol Compatibility (`shared/protocol.py`, `shared/models.py`)

| Mechanism | Supported | Default | Notes |
| :--- | :--- | :--- | :--- |
| WebSocket Binary Frame `BP` v1 (`pcm_s16le`, 16 kHz, mono, 20 ms) | Yes | Active | `MAX_FRAME_BYTES=8192`, `STREAM_RX=1`, `STREAM_TX=2` |
| `Authorization: Bearer <token>` | Yes | **Default** | Verified with `hmac.compare_digest` |
| Legacy `?token=` query parameter | Opt-in only | **Disabled (`False`)** | Disabled on both client & server by default |
| TLS (`wss://` + `SSLContext`) | Yes | **Required for remote hosts** | Loopback `ws://` allowed only for local hosts (`127.0.0.1` / `::1` / `localhost`) |
