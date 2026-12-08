# ADR-003: Streaming Protocol Versioning, Correlation & Deduplication

- **Status:** ACCEPTED
- **Date:** 2026-12-08
- **Owners:** `@architect`, `@backend-engineer`

## Context
`WSClient._seen_set` mixed JSON `TtsChunkMessage.seq` with binary `AudioFrame.sequence` across streams, forcing `TxStream`, `VideoModeOrchestrator`, and `_CallController` to monkey-patch `ws_client._handle_text`. Also, `WSClient` placed tokens in `?token=...` query strings by default.

## Decision
1. Preserve the 16-byte `!2sBBHIIH` binary frame header (`VERSION=1`) and discriminated Pydantic `ControlMessage` union (`extra="forbid"`).
2. Fix `WSClient` deduplication to track binary frames by `(stream_id, sequence)` separately from `TtsChunkMessage.seq` (removing all monkey-patching of `_handle_text` and `_seen_set`).
3. Extend `TtsChunkMessage` and `TranslatedMessage` / `SubtitleMessage` / `DuckMessage` optionally or keep backward-compatible defaults (`clause_id: int | None = None`, `stream: StreamName | None = None`, `correlation_id: str | None = None`) ONLY where needed, ensuring existing tests and schemas remain 100% compatible.
4. Send tokens via `Authorization: Bearer` header by default (`send_query_token: bool = False` opt-in for legacy servers); server accepts Bearer header and warns/blocks query tokens when configured securely.
5. Enforce TLS (`wss://`) for non-local hosts.
