"""Tests de integración mock: aislamiento de sesiones, cancelación TTS y resiliencia."""

from __future__ import annotations

import asyncio
import wave
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest

from client.net.ws_client import WSClientSettings
from server.config import ServerSettings
from server.pipeline.base import AudioChunk, PipelineError, Segment, Translator
from server.pipeline.orchestrator import PipelineOrchestrator
from server.pipeline.stt import DeterministicSTT
from server.pipeline.translator import CircuitBreakerOpenError, ResilientTranslator
from server.pipeline.tts import DeterministicTTS
from server.pipeline.vad import EnergyVAD
from shared.constants import CHUNK_SAMPLES


class _FlakyTranslator(Translator):
    def __init__(self, fail_times: int = 1) -> None:
        self.calls = 0
        self.fail_times = fail_times

    async def translate(self, segment: Segment, target_lang: str) -> Segment:
        self.calls += 1
        if self.calls <= self.fail_times:
            raise PipelineError("MODEL_ERROR", "transient failure")
        return Segment(
            id=segment.id,
            text=f"[{target_lang}] {segment.text}",
            is_final=segment.is_final,
        )


@pytest.mark.asyncio
async def test_resilient_translator_retries_and_circuit_breaker() -> None:
    flaky = _FlakyTranslator(fail_times=1)
    resilient = ResilientTranslator(flaky, timeout_s=2.0, max_retries=1, failure_threshold=2)
    seg = await resilient.translate(Segment(id=0, text="Hola", is_final=True), "en")
    assert seg.text == "[en] Hola"
    assert flaky.calls == 2

    always_failing = _FlakyTranslator(fail_times=100)
    breaker = ResilientTranslator(
        always_failing, timeout_s=1.0, max_retries=0, failure_threshold=2, recovery_timeout_s=30.0
    )
    for _ in range(2):
        with pytest.raises(PipelineError):
            await breaker.translate(Segment(id=0, text="Hola", is_final=True), "en")
    assert breaker.is_open is True
    with pytest.raises(CircuitBreakerOpenError):
        await breaker.translate(Segment(id=0, text="Hola", is_final=True), "en")


@pytest.mark.asyncio
async def test_orchestrator_tts_cancellation_on_cancel_active_tts() -> None:
    class _SlowTTS(DeterministicTTS):
        async def synthesize_stream(self, text: object, lang: str = "es") -> AsyncIterator[bytes]:
            for _ in range(10):
                await asyncio.sleep(0.02)
                yield b"\x01\x00" * 320

    orch = PipelineOrchestrator(
        vad=EnergyVAD(),
        stt=DeterministicSTT(),
        translator=ResilientTranslator(_FlakyTranslator(fail_times=0)),
        tts=_SlowTTS(),
        network_rtt_ms=0.0,
    )
    wav_path = Path(__file__).resolve().parents[1] / "fixtures" / "voice_es_16k.wav"
    with wave.open(str(wav_path), "rb") as w:
        pcm = w.readframes(w.getnframes())

    async def chunks() -> AsyncIterator[AudioChunk]:
        stride = CHUNK_SAMPLES * 2
        for i, off in enumerate(range(0, len(pcm) - stride + 1, stride)):
            yield AudioChunk(
                pcm=pcm[off : off + stride],
                sequence=i,
                timestamp_ms=i * 20,
                is_final=(off + stride >= len(pcm) - stride),
            )

    tts_chunks_seen = 0
    async for ev in orch.process_session(uuid4(), "en", "es", chunks()):
        if ev.kind == "tts_audio":
            tts_chunks_seen += 1
            if tts_chunks_seen == 2:
                orch.cancel_active_tts()

    assert tts_chunks_seen < 10


def test_remote_hosts_enforce_tls_and_token() -> None:
    with pytest.raises(ValueError, match="secure=True"):
        WSClientSettings(host="192.168.1.50", token="secret", secure=False)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="TLS"):
        ServerSettings(host="192.168.1.50", token="secret")  # type: ignore[arg-type]
