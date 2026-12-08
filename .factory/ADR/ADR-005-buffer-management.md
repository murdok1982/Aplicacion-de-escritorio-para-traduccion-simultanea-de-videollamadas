# ADR-005: Canonical PCM Format, Bounded Buffers & Anti-Overlap Voice Delivery

- **Status:** ACCEPTED
- **Date:** 2026-12-08
- **Owners:** `@architect`, `@audio-engineer`, `@performance-engineer`

## Context
Internal audio uses `pcm_s16le`, 16 kHz, mono, 20 ms (320 samples / 640 bytes). PipeWire runs at 48 kHz. Long-running calls require bounded O(1) memory, non-blocking queues, and anti-overlap TTS playback.

## Decision
1. Normalize all capture formats at the backend boundary into canonical 16 kHz / 20 ms via `soxr` (`StreamingResampler`).
2. Enforce `NonBlockingQueue(maxsize=50)` across capture, VAD, STT, MT, and TTS stages, dropping oldest items on overflow and emitting non-fatal `OVERRUN`.
3. Introduce `VoiceDeliveryEngine` (`client/audio/voice_delivery.py`) managing TTS clause queueing, sequential non-overlapping playback, newer-clause cancellation/preemption, ducking ramp synchronization, volume control, and soft peak limiting (`mix / peak`).
4. Clear and release all PCM buffers upon session termination.
