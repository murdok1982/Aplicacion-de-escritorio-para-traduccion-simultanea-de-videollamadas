# ADR-002: Session Isolation & Bidirectional RX/TX Pipelines

- **Status:** ACCEPTED
- **Date:** 2026-12-08
- **Owners:** `@architect`, `@backend-engineer`

## Context
`server/main.py` had a minimal `SessionState` disconnected from `PipelineOrchestrator` and lacked lifecycle isolation across concurrent sessions or reconnects.

## Decision
Introduce `SessionManager` (`server/session.py`) where each `session_id` (UUID4) owns:
- Isolated `PipelineOrchestrator` instance, bounded `asyncio.Queue`s, sequence dedup state per `stream_id`, language pair, mode (`rx` / `tx`), metrics, and cancellation event.
- Strict prohibition of sharing PCM buffers or conversation context across sessions.
- For bidirectional calls, client opens two logically independent sessions (`mode="rx"` with `rx_source_lang -> rx_target_lang`, `mode="tx"` with `tx_source_lang -> tx_target_lang`).
- On disconnect/close/cancel, all tasks are cancelled and awaited, queues are drained, and buffers are cleared.
