# PERFORMANCE BENCHMARKS — BABELPIPE

## 1. ENGINEERING TARGETS (SPEC §6)
- First subtitle result: `< 1500 ms`
- First TTS audio chunk: `< 1500 ms`
- Stage budgets: Capture/Resample `<= 20 ms`, VAD `<= 300 ms`, STT `<= 400 ms`, MT `<= 350 ms`, TTS `<= 250 ms`, Network RTT `<= 30 ms`, Render/Ducking `<= 50 ms`
- Zero unbounded memory growth over sustained streams
- Zero unbounded audio backlog accumulation (bounded `NonBlockingQueue`)

## 2. BENCHMARK PROFILES STATUS
| Profile | Environment | Status |
| :--- | :--- | :--- |
| **A. Deterministic In-Process** | `babelpipe-client benchmark --clauses 10` (`EnergyVAD` + `DeterministicSTT/Translator/TTS`, CPU) | **MEASURED** |
| **B. Local CPU (Real Models)** | `faster-whisper` int8 + `Opus-MT` CT2 + `Kokoro` CPU | **NOT RUN** (`inference` extra / weights not installed in offline sandbox) |
| **C. Local GPU (CUDA)** | CUDA inference server | **NOT RUN** (no CUDA inference environment) |
| **D. LAN Server (TLS WS)** | Client + GPU server over LAN (`wss://`) | **NOT RUN** (single-host sandbox) |
| **E. Real PipeWire Hardware** | Live `pw-record`/`pw-play` + `libpipewire-module-echo-cancel` | **NOT RUN** (`pactl` absent & no live PipeWire user daemon) |
| **F. Full Bidirectional Call (Mock)** | `tests/e2e/test_bidirectional.py` + `tests/integration/test_ws_pipeline_e2e.py` | **MEASURED (MOCK)** |

## 3. MEASURED RESULTS — PROFILE A (`babelpipe-client benchmark --clauses 10`, 2026-12-08)
- Host: `Linux-7.1.5+kali-amd64-x86_64-with-glibc2.43`, Python `3.12.16`
- Clauses: `10` | `network_rtt_ms`: `0.0` | `overruns`: `0` | `jitter_ms`: `20.035 ms` | `peak_traced_memory_kb`: `639.18 KB`
- `first_subtitle_ms`: `P50 = 11.893 ms`, `P95 = 17.582 ms`
- `first_tts_ms`: `P50 = 29.493 ms`, `P95 = 94.809 ms`
- Stage percentiles (ms):
  - `capture_ms`: P50 `0.046` | P90 `0.050` | P95 `0.054` | P99 `0.054`
  - `vad_ms`: P50 `5.123` | P90 `6.092` | P95 `6.434` | P99 `6.434`
  - `stt_ms`: P50 `24.542` | P90 `27.361` | P95 `29.602` | P99 `29.602`
  - `translate_ms`: P50 `0.458` | P90 `0.727` | P95 `1.717` | P99 `1.717`
  - `tts_ms`: P50 `1.322` | P90 `1.804` | P95 `61.508` | P99 `61.508`
  - `render_ms`: P50 `0.024` | P90 `0.040` | P95 `0.041` | P99 `0.041`
  - `total_ms`: P50 `32.039` | P90 `35.018` | P95 `98.299` | P99 `98.299`

> **Strict Note:** Profile A measures pipeline scheduling, async queuing, VAD framing, resampling/conversion overhead, and deterministic adapters. Real neural inference latency (Profiles B/C/D/E) requires running on target hardware with `uv sync --extra inference` and live PipeWire.
