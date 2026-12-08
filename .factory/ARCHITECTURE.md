# SYSTEM ARCHITECTURE & DESIGN BLUEPRINT

- **Project Name:** BabelPipe — Universal Real-Time Speech Translation Platform
- **Architecture Status:** `ACTIVE_EVOLUTION` (updated 2026-12-08)
- **Primary Runtime & Stack:** Python 3.12 (`uv`) + PipeWire/WirePlumber + WebSocket (`websockets.asyncio`, TLS + Bearer) + Silero VAD + faster-whisper/whisper.cpp + Opus-MT/LLM + Kokoro/Qwen3-TTS + GTK4
- **Last Updated By:** `@architect`

---

## 1. HIGH-LEVEL ARCHITECTURE (MODULAR MONOLITH, TWO PROCESSES)

1. **Client Process (`babelpipe-client` / `client/main.py`):**
   - **Desktop Runtime:** CLI parser (`setup`, `teardown`, `video`, `call`, `diagnostics`, `benchmark`), unified config loader (`client/config.py`), `AppState` (`client/state.py`), structured logging, GTK4 `ControlPanel` & `SubtitleOverlay`.
   - **Audio Backend (`client/audio/backend.py`):** `AudioBackend` ABC with `PipeWireBackend` (wrapping `PipeWireGraph`, `PipeWireAudioTransport`, `pw-dump` device enumeration, loopback, health check) and explicit unimplemented `WindowsAudioBackend` / `MacOSAudioBackend` stubs.
   - **Audio Intelligence & Delivery:** `StreamingResampler` (`soxr` 48↔16 kHz), `DuckingMixer` (10–15%), `EchoCancelManager` + `suppress_echo`, `PushToTalk`, `VoiceDeliveryEngine` (anti-overlap TTS queue, clause cancellation, clipping guard, volume, device recovery).
   - **Network Client (`client/net/`):** `WSClient` (Bearer auth, TLS enforcement for remote hosts, `(stream_id, sequence)` binary dedup, exponential backoff + jitter, session/last_seq resume), `RxStream`, `TxStream`.
2. **Inference Server Process (`babelpipe-server` / `server/main.py`):**
   - **Streaming Gateway:** `websockets.asyncio.server` with optional TLS (`ssl.SSLContext`), `Authorization: Bearer` validation (with configurable legacy query-token fallback off by default), strict Pydantic v2 JSON parsing, binary frame validation, rate limiting, `/healthz` HTTP probe.
   - **Session Manager (`server/session.py`):** Isolates every `session_id` with its own `PipelineOrchestrator`, bounded queues, language pair, mode (`rx`/`tx`), `PttMessage` state, sequence deduplication, metrics, cancellation, and buffer clearing on teardown.
   - **AI Pipeline (`server/pipeline/`):**
     - `AdapterRegistry` / factory (`server/pipeline/factory.py`) mapping `vad`, `stt`, `translator`, `tts` config names to real adapters (`SileroVAD`, `FasterWhisperSTT`, `WhisperCppSTT`, `OpusMTTranslator`, `LLMTranslator`, `KokoroTTS`, `Qwen3TTS`) or explicit `mock`/`deterministic` test adapters — never falling back silently when a real model fails.
     - `LanguageIntelEngine` (`server/pipeline/language_intel.py`): linguistic normalization, per-profile glossaries, ASR cleanup, untrusted data boundaries.
     - `PipelineOrchestrator` (`server/pipeline/orchestrator.py`): bounded `NonBlockingQueue` stages, clause cancellation, `asyncio.to_thread` / `InferenceScheduler` offloading, per-clause `StageMetrics`.

---

## 2. UNIFIED CONFIGURATION CONTRACT (`CLI > ENV > config.toml > Defaults`)

| Canonical Env Var | TOML Path | Legacy Alias (Deprecated) | Default | Owner |
| :--- | :--- | :--- | :--- | :--- |
| `BABELPIPE_SERVER_HOST` | `[server].host` | `BABELPIPE_HOST` | `127.0.0.1` | Client & Server |
| `BABELPIPE_SERVER_PORT` | `[server].port` | `BABELPIPE_PORT` | `8765` | Client & Server |
| `BABELPIPE_SERVER_TOKEN` | *(env only / SecretStr)* | `BABELPIPE_TOKEN` | `None` | Client & Server |
| `BABELPIPE_SERVER_TLS_CERT` | `[server].tls_cert` | — | `""` | Server |
| `BABELPIPE_SERVER_TLS_KEY` | `[server].tls_key` | — | `""` | Server |
| `BABELPIPE_SERVER_ALLOW_QUERY_TOKEN` | `[server].allow_query_token` | — | `false` | Server |
| `BABELPIPE_AUDIO_RX_SINK` | `[audio].rx_sink` | `BABELPIPE_RX_SINK` | `Translator_Rx_Sink` | Client |
| `BABELPIPE_AUDIO_TX_SOURCE` | `[audio].tx_source` | — | `Translator_Tx_Mic` | Client |
| `BABELPIPE_AUDIO_PHYSICAL_SINK` | `[audio].physical_sink` | `BABELPIPE_PHYSICAL_SINK` | `@DEFAULT_SINK@` | Client |
| `BABELPIPE_AUDIO_MIC_SOURCE` | `[audio].mic_source` | — | `@DEFAULT_SOURCE@` | Client |
| `BABELPIPE_AUDIO_DUCK_LEVEL` | `[audio].duck_level` | `BABELPIPE_DUCK_LEVEL` | `0.12` | Client |
| `BABELPIPE_AUDIO_ECHO_CANCEL` | `[audio].echo_cancel` | — | `true` | Client |
| `BABELPIPE_AUDIO_PTT_ENABLED` | `[audio].ptt_enabled` | — | `false` | Client |
| `BABELPIPE_PIPELINE_SOURCE_LANG` | `[pipeline].source_lang` | `BABELPIPE_SOURCE_LANG` | `en` | Client & Server |
| `BABELPIPE_PIPELINE_TARGET_LANG` | `[pipeline].target_lang` | `BABELPIPE_TARGET_LANG` | `es` | Client & Server |
| `BABELPIPE_PIPELINE_VAD` | `[pipeline].vad` | `BABELPIPE_VAD` | `silero-vad` | Client & Server |
| `BABELPIPE_PIPELINE_STT` | `[pipeline].stt` | `BABELPIPE_STT` | `faster-whisper` | Client & Server |
| `BABELPIPE_PIPELINE_TRANSLATOR` | `[pipeline].translator` | `BABELPIPE_TRANSLATOR` | `opus-mt` | Client & Server |
| `BABELPIPE_PIPELINE_TTS` | `[pipeline].tts` | `BABELPIPE_TTS` | `kokoro` | Client & Server |
| `BABELPIPE_MODEL_STT_PATH` | `[model].stt_path` | — | `""` | Server |
| `BABELPIPE_MODEL_TRANSLATOR_PATH` | `[model].translator_path` | — | `""` | Server |
| `BABELPIPE_MODEL_TTS_PATH` | `[model].tts_path` | — | `""` | Server |

---

## 3. TARGET DIRECTORY TOPOLOGY

```text
.
├── .factory/                       # SDD contracts, ADRs, audits, logs
├── .github/workflows/              # Automated CI gates
├── shared/
│   ├── constants.py
│   ├── protocol.py                 # 16-byte !2sBBHIIH binary framing
│   └── models.py                   # Pydantic v2 ControlMessage union
├── client/
│   ├── main.py                     # CLI modes: setup, teardown, video, call, diagnostics, benchmark
│   ├── call_mode.py                # Bidirectional RX+TX orchestrator
│   ├── config.py                   # Layered config + legacy alias migration
│   ├── state.py                    # AppState + profiles
│   ├── audio/
│   │   ├── backend.py              # AudioBackend ABC, PipeWireBackend, Windows/macOS stubs
│   │   ├── voice_delivery.py       # Anti-overlap TTS queue, cancel, ducking, recovery
│   │   ├── pipewire_graph.py
│   │   ├── transport.py
│   │   ├── resampler.py
│   │   ├── ducking.py
│   │   ├── echo_cancel.py
│   │   └── ptt.py
│   ├── net/
│   │   ├── ws_client.py            # Fixed (stream_id, seq) dedup, Bearer auth, TLS enforcement
│   │   └── stream.py
│   ├── overlay/subtitle_window.py  # Enhanced overlay (opacity, position, font, compact, privacy)
│   └── ui/control_panel.py         # Enhanced HUD panel (telemetry, devices, privacy indicator)
├── server/
│   ├── main.py                     # Real WS gateway wired to SessionManager + TLS
│   ├── session.py                  # SessionManager + isolated session pipelines
│   ├── config.py                   # Unified ServerSettings (TOML + BABELPIPE_SERVER_* + aliases)
│   ├── health.py
│   └── pipeline/
│       ├── base.py
│       ├── factory.py              # Explicit adapter factory (no silent fallback)
│       ├── language_intel.py       # Normalization, glossaries, untrusted data boundary
│       ├── orchestrator.py         # NonBlockingQueue + cancellation + StageMetrics
│       ├── vad.py / stt.py / translator.py / tts.py / mock.py
├── scripts/
│   ├── check-pipewire.sh / setup-nodes.sh / generate-fixtures.py / package.sh / check-licenses.py
└── tests/
    ├── conftest.py                 # Auto-generates WAV fixtures cleanly
    ├── unit/ integration/ integration_mock/ integration_hardware/ e2e/ performance/ security/ packaging/
```

---

## 4. ARCHITECTURAL DECISION RECORDS
See `.factory/ADR/ADR-001` through `.factory/ADR/ADR-008`.
