# PERFORMANCE REPORT — BABELPIPE

**Report Date:** 2026-12-08  
**Methodology Spec:** [.factory/PERFORMANCE_BENCHMARKS.md](file:///run/media/fsociety/Extension/Proyectos%20de%20github/Aplicacion-de-escritorio-para-traduccion-simultanea-de-videollamadas/.factory/PERFORMANCE_BENCHMARKS.md)  
**Target Budget (`SPEC.md` §6):** End-to-end clause latency `< 1500 ms` (`Capture <= 20 ms`, `VAD <= 300 ms`, `STT <= 400 ms`, `MT <= 350 ms`, `TTS <= 250 ms`, `Network <= 30 ms`, `Render <= 50 ms`).

---

## 1. Benchmark Profiles Defined

| Profile | Description | Execution Status on Build Host |
| :--- | :--- | :--- |
| **Profile A (`A_deterministic_in_process`)** | End-to-end `PipelineOrchestrator` + `ResilientTranslator` + `VoiceDeliveryEngine` with synthetic 16 kHz / 20 ms chunks (`EnergyVAD`, `DeterministicSTT`, `DeterministicTranslator`, `DeterministicTTS`). Measures orchestration, framing, queue, resampling, and `tracemalloc` overhead. | **VERIFIED** (`client.main benchmark --clauses 10` & `tests/performance/test_benchmarks.py`) |
| **Profile B (Real Neural Stack)** | `SileroVAD` + `faster-whisper`/`whisper.cpp` + `Opus-MT`/LLM + `Kokoro`/`Qwen3-TTS` + live PipeWire I/O. | **NOT MEASURED** (inference weights & active PipeWire daemon absent on build host). **Never extrapolated from Profile A.** |

---

## 2. Observed Results — Profile A (`clauses=10`, 2026-12-08)

Executed command:
```bash
PYTHONPATH=. /tmp/babelpipe-venv/bin/python -m client.main benchmark --clauses 10
```

| Metric | P50 (ms) | P90 (ms) | P95 (ms) | P99 (ms) |
| :--- | ---: | ---: | ---: | ---: |
| `capture_ms` | 0.032 | 0.041 | 0.046 | 0.046 |
| `vad_ms` | 3.824 | 5.319 | 5.763 | 5.763 |
| `stt_ms` | 17.627 | 22.492 | 22.699 | 22.699 |
| `translate_ms` | 0.372 | 0.418 | 0.489 | 0.489 |
| `tts_ms` | 0.895 | 1.153 | 2.316 | 2.316 |
| `network_ms` | 0.000 | 0.000 | 0.000 | 0.000 |
| `render_ms` | 0.018 | 0.023 | 0.025 | 0.025 |
| **`total_ms`** | **22.580** | **29.571** | **30.174** | **30.174** |

- **Time to First Subtitle (`first_subtitle_ms`):** `p50 = 8.794 ms` | `p95 = 12.842 ms`
- **Time to First TTS Audio (`first_tts_ms`):** `p50 = 21.044 ms` | `p95 = 27.310 ms`
- **Jitter (`jitter_ms`):** `2.989 ms`
- **Overruns (`overruns`):** `0`
- **Peak Traced Memory (`peak_traced_memory_kb`):** `643.0 KB`

*(Additionally, automated regression gate `tests/performance/test_benchmarks.py` runs `clauses=8`, simulated `network_rtt_ms=10.0`, asserting `p95 < 1500 ms`, `overruns == 0`, and `peak_traced_memory_kb < 25000.0`.)*

---

## 3. Interpretation & Next Benchmarking Gate

- **Deterministic infrastructure overhead** (`total_ms.p95 = 30.174 ms`, `peak_traced_memory_kb = 643.0 KB`, `0` overruns) consumes ~2% of the `1500 ms` latency budget, leaving ~1470 ms headroom for neural inference + LAN RTT.
- To benchmark real neural models on target hardware, run `babelpipe-client benchmark --clauses 20` or the server inference benchmark once `uv sync --extra inference` and local weights are installed.
