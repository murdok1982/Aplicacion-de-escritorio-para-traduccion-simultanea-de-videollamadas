# ADR-008: Inference Scheduling & Non-Blocking Event Loop

- **Status:** ACCEPTED
- **Date:** 2026-12-08
- **Owners:** `@architect`, `@performance-engineer`, `@ai-engineer`

## Context
Running VAD, STT, MT, and TTS directly on the `asyncio` event loop stalls WebSocket heartbeats, audio capture, and concurrent RX/TX streams.

## Decision
1. Keep `asyncio` exclusively for coordination, WebSocket I/O, and non-blocking bounded queues.
2. Execute all CPU/GPU inference (`SileroVAD`, `FasterWhisperSTT`, `WhisperCppSTT`, `OpusMTTranslator`, `KokoroTTS`, `Qwen3TTS`) and `soxr` resampling in worker threads (`asyncio.to_thread` / bounded `ThreadPoolExecutor` via `InferenceScheduler`).
3. Reuse loaded model instances across clauses/sessions via a shared model registry (`ModelRegistry`) while keeping per-session state (`VAD` states, queues, glossaries, language pairs) strictly isolated.
4. Support clause cancellation tokens so obsolete TTS synthesis is aborted promptly when newer translations arrive or sessions close.
